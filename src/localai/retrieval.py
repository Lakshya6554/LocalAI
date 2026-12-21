"""Find semantic matches and resolve them against the current SQLite index."""

import heapq
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

from qdrant_client.models import FieldCondition, Filter, MatchValue

from localai import media, ocr, references, vision
from localai.embeddings import Embedder, settings_for
from localai.extractors import PROCESSORS
from localai.indexing import open_vectors
from localai.workspace import WorkspaceError, connect

CSV_HEADER_QUERY = re.compile(r"\b(?:headers?|column (?:names?|headings?)|names? of (?:the )?columns)\b", re.IGNORECASE)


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


IMAGE_REQUEST = re.compile(
    r"(?:(?:show(?: me)?|find|list|give me)\s+)?(?:(?:a|an|my|the|all|some)\s+)*"
    r"(?:photos?|pictures?|images?|screenshots?)\s+(?:of|showing|depicting|with)\s+(.+)", re.I,
)


SCENE_REQUEST = re.compile(
    r"(?:(?:show(?: me)?|find|list|give me)\s+)?(?:(?:a|an|my|the|all|some|video)\s+)*"
    r"(?:videos?|scenes?|frames?|clips?)\s+(?:of|showing|depicting|with)\s+(.+)", re.I,
)


def visual_hits(connection, workspace, collection, query, roots, processor, request):
    import numpy as np

    rows = connection.execute(
        """
        SELECT folders.path AS folder, f.path, i.caption, i.embedding, i.timestamp_ms
        FROM (
            SELECT file_id, revision, caption, embedding, model, NULL AS timestamp_ms FROM image_features
            UNION ALL
            SELECT v.file_id, e.revision, e.text, v.embedding, v.model, v.timestamp_ms
            FROM video_frames v JOIN extracted_blocks e ON v.file_id=e.file_id AND v.ordinal=e.ordinal
        ) i JOIN files f ON f.id=i.file_id AND f.revision=i.revision
        JOIN folders ON folders.id=f.folder_id
        JOIN vector_batches b ON b.id=f.vector_batch_id AND b.revision=f.revision
        WHERE f.present=1 AND f.indexed_at IS NOT NULL AND i.model=? AND b.collection=?
        """,
        (vision.MODEL_ID, collection),
    )
    vector = None
    for row in rows:
        timestamp = row["timestamp_ms"]
        if request and (request.re is SCENE_REQUEST) != (timestamp is not None):
            continue
        root = Path(row["folder"])
        if roots and root not in roots:
            continue
        path = root / row["path"]
        if processor and PROCESSORS.get(path.suffix.lower()) is not processor:
            continue
        if vector is None:
            vector = vision.query_vector(workspace, query)
        score = float(vector @ np.frombuffer(row["embedding"], dtype="<f4"))
        location = {"section": "AI-generated caption"}
        if timestamp is not None:
            location["frame_ms"] = timestamp
        yield SearchHit(path, row["caption"], location, score)


def merge_visual(hits, images, limit, request):
    # Merge captions and CLIP matches for the same instant without combining
    # different scenes or replacing spoken passages from that video.
    matches = {}
    for hit in images:
        if hit.score >= 0.23:
            weight = 12 if request else 8
            scaled = 1 - (0.7 if request else 0.9) / (1 + weight * (hit.score - 0.23))
            matches[hit.path, hit.location.get("frame_ms")] = replace(hit, score=scaled)
    remaining = []
    for hit in hits:
        if request and hit.score < 0.30:
            continue
        key = hit.path, hit.location.get("frame_ms")
        if key in matches or request:
            if key not in matches or hit.score > matches[key].score:
                matches[key] = hit
        else:
            remaining.append(hit)
    return sorted([*matches.values(), *remaining], key=lambda hit: hit.score, reverse=True)[:limit]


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
    request = None if names else IMAGE_REQUEST.fullmatch(query.strip()) or SCENE_REQUEST.fullmatch(query.strip())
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

        vector = Embedder(workspace, settings).encode([request[1] if request else query])[0]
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
                if file.path.suffix.lower() == ".csv" and CSV_HEADER_QUERY.search(query):
                    header = csv_header(connection, file, label)
                    if header is not None:
                        hits = [header, *(hit for hit in hits if hit.location != header.location)]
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
                if request and request.re is SCENE_REQUEST and "frame_ms" not in hit.location:
                    continue
                if request and request.re is IMAGE_REQUEST and hit.path.suffix.lower() not in ocr.IMAGE_TYPES:
                    continue
                hits.append(hit)
                if len(hits) == limit:
                    break
            if len(points) < page_size:
                break
            offset += len(points)
    with connect(workspace) as connection:
        try:
            images = heapq.nlargest(
                limit,
                visual_hits(connection, workspace, settings.collection, request[1] if request else query, roots, processor, request),
                key=lambda hit: hit.score,
            )
        except WorkspaceError:
            if request:
                raise
            images = []  # A missing optional model must not disable document search.
    return merge_visual(hits, images, limit, request)


def csv_header(connection, file: references.ReferencedFile, label: str) -> SearchHit | None:
    # The CSV extractor uses the first nonblank record as the header.
    row = connection.execute(
        """
        SELECT e.text, e.location FROM extracted_blocks AS e
        JOIN vector_batches AS b ON b.file_id = e.file_id AND b.revision = e.revision
        WHERE b.id = ? ORDER BY e.ordinal LIMIT 1
        """,
        (file.batch_id,),
    ).fetchone()
    if row is None:
        return None
    return SearchHit(file.path, row["text"], json.loads(row["location"]), 1.0, label)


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
    if "frame_ms" in location:
        return f"frame at {media.timestamp(location['frame_ms'])}"
    if "timestamp_start" in location:
        return f"{media.timestamp(location['timestamp_start'])}–{media.timestamp(location['timestamp_end'])}"
    details = [
        f"{key} {location[key]}"
        for key in ("page", "section", "paragraph", "table", "sheet", "row")
        if key in location
    ]
    if "line_start" in location:
        first, last = location["line_start"], location.get("line_end", location["line_start"])
        details.append(f"line {first}" if first == last else f"lines {first}–{last}")
    return ", ".join(details)
