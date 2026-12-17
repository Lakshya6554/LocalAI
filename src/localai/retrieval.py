"""Find semantic matches and resolve them against the current SQLite index."""

import json
from dataclasses import dataclass, replace
from pathlib import Path

from qdrant_client.models import FieldCondition, Filter, MatchValue

from localai import references
from localai.embeddings import Embedder, settings_for
from localai.extractors import PROCESSORS
from localai.indexing import open_vectors
from localai.workspace import WorkspaceError, connect


@dataclass(frozen=True)
class SearchHit:
    path: Path
    text: str
    location: dict
    score: float
    reference: str | None = None


def search_scope(connection, folder: Path | None, folders: tuple[Path, ...], file_type: str | None):
    selected = (folder,) if folder is not None else folders
    roots = {path.expanduser().resolve() for path in selected}
    if roots:
        registered = {Path(row["path"]) for row in connection.execute("SELECT path FROM folders")}
        missing = min(roots - registered, default=None)
        if missing is not None:
            raise WorkspaceError(f"Folder is not registered: {missing}")
    processor = None
    if file_type is not None:
        processor = PROCESSORS.get("." + file_type.lower().lstrip("."))
        if processor is None:
            raise WorkspaceError(f"Unsupported file type: {file_type}")
    return roots, processor


def search(
    workspace: Path,
    query: str,
    *,
    limit: int = 5,
    folder: Path | None = None,
    folders: tuple[Path, ...] = (),
    file_type: str | None = None,
    reference_text: str | None = None,
    reference_paths: tuple[str, ...] = (),
) -> list[SearchHit]:
    if not query.strip():
        raise WorkspaceError("Enter a nonempty search query.")
    if not 1 <= limit <= 100:
        raise WorkspaceError("Search limit must be between 1 and 100.")
    settings = settings_for(workspace)
    explicit = references.explicit_names(query if reference_text is None else reference_text)
    names = explicit or reference_paths
    with connect(workspace) as connection, open_vectors(workspace) as client:
        roots, processor = search_scope(connection, folder, folders, file_type)
        if names:
            connection.execute("BEGIN")
        named = references.resolve(connection, names, roots, settings.collection, processor)
        if len(named) > limit:
            raise WorkspaceError(f"This search can cover up to {limit} named files. Ask about fewer files or increase the search limit.")
        if not client.collection_exists(settings.collection):
            if named:
                raise WorkspaceError("The local search index is unavailable. Run Index files to rebuild it.")
            return []
        if not connection.execute(
            """
            SELECT 1 FROM files JOIN vector_batches AS b ON files.vector_batch_id = b.id
            JOIN vector_chunks AS c ON c.batch_id = b.id
            WHERE b.collection = ? AND b.revision = files.revision AND files.present = 1
              AND files.indexed_at IS NOT NULL LIMIT 1
            """,
            (settings.collection,),
        ).fetchone():
            return []

        vector = Embedder(workspace, settings).encode([query])[0]
        if named:
            first_hits, extra_hits = [], []
            for file in named:
                label = file.path.name if not explicit and len(named) == 1 else file.name
                points = client.query_points(
                    settings.collection, query=vector, limit=limit, with_payload=False,
                    query_filter=Filter(must=[FieldCondition(key="batch_id", match=MatchValue(value=file.batch_id))]),
                ).points
                hits = [
                    replace(hit, reference=label) for _, hit in read_hits(connection, points, settings.collection)
                    if hit.path == file.path
                ]
                if not hits:
                    raise WorkspaceError(f'"{file.path}" is unavailable in the search index. Run Index files, then retry.')
                first_hits.append(hits[0])
                extra_hits.extend(hits[1:])
            return (first_hits + sorted(extra_hits, key=lambda hit: hit.score, reverse=True))[:limit]

        connection.execute("BEGIN")
        hits = []
        page_size = max(32, limit)
        offset = 0
        while len(hits) < limit:
            points = client.query_points(
                settings.collection, query=vector, limit=page_size, offset=offset, with_payload=False
            ).points
            if not points:
                break
            for source_root, hit in read_hits(connection, points, settings.collection):
                if roots and source_root not in roots:
                    continue
                if processor is not None and PROCESSORS.get(hit.path.suffix.lower()) is not processor:
                    continue
                hits.append(hit)
                if len(hits) == limit:
                    break
            if len(points) < page_size:
                break
            offset += len(points)
        return hits


def read_hits(connection, points, collection: str):
    if not points:
        return
    placeholders = ", ".join("?" for _ in points)
    rows = connection.execute(
        f"""
        SELECT c.point_id, c.text, c.location, folders.path AS folder, files.path
        FROM vector_chunks AS c JOIN vector_batches AS b ON b.id = c.batch_id
        JOIN files ON files.id = b.file_id AND files.vector_batch_id = b.id
        JOIN folders ON folders.id = files.folder_id
        WHERE c.point_id IN ({placeholders}) AND b.collection = ?
          AND b.revision = files.revision AND files.present = 1 AND files.indexed_at IS NOT NULL
        """,
        (*[str(point.id) for point in points], collection),
    )
    sources = {row["point_id"]: row for row in rows}
    for point in points:
        if (source := sources.get(str(point.id))) is not None:
            root = Path(source["folder"])
            yield root, SearchHit(root / source["path"], source["text"], json.loads(source["location"]), point.score)


def source_label(location: dict) -> str:
    details = [
        f"{key} {location[key]}"
        for key in ("page", "section", "paragraph", "table", "sheet", "row")
        if key in location
    ]
    if "line_start" in location:
        first, last = location["line_start"], location.get("line_end", location["line_start"])
        details.append(f"line {first}" if first == last else f"lines {first}–{last}")
    return ", ".join(details)
