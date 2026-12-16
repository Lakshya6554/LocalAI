"""Find semantic matches and resolve them against the current SQLite index."""

import json
from dataclasses import dataclass
from pathlib import Path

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


def search(
    workspace: Path,
    query: str,
    *,
    limit: int = 5,
    folder: Path | None = None,
    file_type: str | None = None,
) -> list[SearchHit]:
    if not query.strip():
        raise WorkspaceError("Enter a nonempty search query.")
    if not 1 <= limit <= 100:
        raise WorkspaceError("Search limit must be between 1 and 100.")
    root = folder.expanduser().resolve() if folder is not None else None
    processor = None
    if file_type is not None:
        processor = PROCESSORS.get("." + file_type.lower().lstrip("."))
        if processor is None:
            raise WorkspaceError(f"Unsupported file type: {file_type}")

    settings = settings_for(workspace)
    with connect(workspace) as connection, open_vectors(workspace) as client:
        if root is not None and not connection.execute(
            "SELECT 1 FROM folders WHERE path = ?", (str(root),)
        ).fetchone():
            raise WorkspaceError(f"Folder is not registered: {root}")
        if not client.collection_exists(settings.collection):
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
                (*[str(point.id) for point in points], settings.collection),
            )
            sources = {row["point_id"]: row for row in rows}
            for point in points:
                source = sources.get(str(point.id))
                if source is None:
                    continue
                source_root = Path(source["folder"])
                source_path = source_root / source["path"]
                if root is not None and source_root != root:
                    continue
                if processor is not None and PROCESSORS.get(source_path.suffix.lower()) is not processor:
                    continue
                hits.append(SearchHit(
                    source_path, source["text"], json.loads(source["location"]), point.score
                ))
                if len(hits) == limit:
                    break
            if len(points) < page_size:
                break
            offset += len(points)
        return hits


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
