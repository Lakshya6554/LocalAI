"""Publish searchable text and vectors without exposing partial index writes."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout
from qdrant_client import QdrantClient, models

from localai.chunking import Chunk, split_block
from localai.embeddings import Embedder, EmbeddingSettings, settings_for
from localai.workspace import WorkspaceError, connect

VECTOR_BATCH_SIZE = 32


@dataclass(frozen=True)
class IndexCandidate:
    file_id: int
    revision: int
    path: Path


@dataclass(frozen=True)
class IndexResult:
    path: Path
    chunks: int = 0
    error: str | None = None
    skipped: bool = False


@contextmanager
def exclusive(workspace: Path, name: str) -> Iterator[None]:
    try:
        with FileLock(workspace / name, timeout=15):
            yield
    except Timeout as error:
        raise WorkspaceError("The local vector index is busy. Try again shortly.") from error


@contextmanager
def open_vectors(workspace: Path) -> Iterator[QdrantClient]:
    with exclusive(workspace, "vectors.lock"):
        try:
            client = QdrantClient(path=str(workspace / "qdrant"))
        except (ValueError, RuntimeError) as error:
            raise WorkspaceError(f"Could not open the local vector index: {error}") from error
        try:
            yield client
        finally:
            client.close()


def pending_files(workspace: Path, collection: str) -> list[IndexCandidate]:
    with connect(workspace) as connection:
        rows = connection.execute(
            """
            SELECT files.id, files.revision, files.path, folders.path AS folder
            FROM files JOIN folders ON folders.id = files.folder_id
            LEFT JOIN vector_batches AS b ON b.id = files.vector_batch_id
            WHERE files.present = 1 AND files.extracted_revision = files.revision
              AND (files.indexed_at IS NULL OR b.collection IS NOT ? OR b.revision IS NOT files.revision)
            ORDER BY files.id
            """,
            (collection,),
        )
        return [IndexCandidate(row["id"], row["revision"], Path(row["folder"]) / row["path"]) for row in rows]


def chunk_batches(workspace: Path, file: IndexCandidate, embedder: Embedder) -> Iterator[list[Chunk]]:
    last_ordinal = 0
    batch: list[Chunk] = []
    while True:
        with connect(workspace) as connection:
            rows = connection.execute(
                """
                SELECT ordinal, text, location FROM extracted_blocks
                WHERE file_id = ? AND revision = ? AND ordinal > ?
                ORDER BY ordinal LIMIT 64
                """,
                (file.file_id, file.revision, last_ordinal),
            ).fetchall()
        if not rows:
            break
        last_ordinal = rows[-1]["ordinal"]
        for row in rows:
            for chunk in split_block(row["text"], row["location"], embedder):
                batch.append(chunk)
                if len(batch) == VECTOR_BATCH_SIZE:
                    yield batch
                    batch = []
    if batch:
        yield batch


def prune_stale(workspace: Path, client: QdrantClient) -> None:
    with connect(workspace) as connection:
        stale = connection.execute(
            """
            SELECT b.id, b.collection FROM vector_batches AS b
            LEFT JOIN files ON files.vector_batch_id = b.id AND files.id = b.file_id
              AND files.revision = b.revision AND files.present = 1 AND files.indexed_at IS NOT NULL
            WHERE files.id IS NULL
            """
        ).fetchall()
    collections = {collection.name for collection in client.get_collections().collections}
    for row in stale:
        if row["collection"] in collections:
            client.delete(
                row["collection"],
                points_selector=models.FilterSelector(filter=models.Filter(must=[
                    models.FieldCondition(key="batch_id", match=models.MatchValue(value=row["id"])),
                ])),
                wait=True,
            )
        with connect(workspace) as connection:
            connection.execute(
                "UPDATE files SET vector_batch_id = NULL, indexed_at = NULL WHERE vector_batch_id = ?",
                (row["id"],),
            )
            connection.execute("DELETE FROM vector_batches WHERE id = ?", (row["id"],))


def prune_removed(workspace: Path) -> None:
    with connect(workspace) as connection:
        has_batches = connection.execute("SELECT 1 FROM vector_batches LIMIT 1").fetchone()
    if has_batches:
        with exclusive(workspace, "writer.lock"), open_vectors(workspace) as client:
            prune_stale(workspace, client)


def index_file(
    workspace: Path,
    client: QdrantClient | None,
    settings: EmbeddingSettings,
    embedder: Embedder,
    file: IndexCandidate,
) -> IndexResult:
    collection = settings.collection
    batch_id = str(uuid4())
    # Record intent before writing vectors so a new process can remove a partial write.
    with connect(workspace) as connection:
        connection.execute(
            """
            INSERT INTO vector_batches (id, file_id, revision, collection, model, model_revision)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (batch_id, file.file_id, file.revision, collection, settings.model, settings.revision),
        )

    count = 0
    for batch in chunk_batches(workspace, file, embedder):
        vectors = embedder.encode([chunk.embedding_text for chunk in batch])
        points = [
            models.PointStruct(
                id=str(uuid4()), vector=vector,
                payload={"batch_id": batch_id, "file_id": file.file_id, "revision": file.revision},
            )
            for vector in vectors
        ]
        if len(points) != len(batch):
            raise WorkspaceError("The embedding model returned an unexpected number of vectors.")
        # Background embedding runs without the vector lock. Publish only a batch at a time.
        with (open_vectors(workspace) if client is None else nullcontext(client)) as store:
            store.upsert(collection, points=points, wait=True)
        with connect(workspace) as connection:
            connection.executemany(
                "INSERT INTO vector_chunks (point_id, batch_id, text, location) VALUES (?, ?, ?, ?)",
                ((point.id, batch_id, chunk.text, chunk.location) for point, chunk in zip(points, batch, strict=True)),
            )
        count += len(batch)

    with connect(workspace) as connection:
        result = connection.execute(
            """
            UPDATE files SET vector_batch_id = ?, indexed_at = CURRENT_TIMESTAMP
            WHERE id = ? AND present = 1 AND revision = ? AND extracted_revision = ?
            """,
            (batch_id, file.file_id, file.revision, file.revision),
        )
    return IndexResult(file.path, count, skipped=result.rowcount == 0)


def index_pending(
    workspace: Path, *, model_loader: Callable[[EmbeddingSettings], Embedder] | None = None
) -> Iterator[IndexResult]:
    settings = settings_for(workspace)
    # Never prune another writer's incomplete batch between vector store sessions.
    with connect(workspace), exclusive(workspace, "writer.lock"):
        yield from _index_pending(workspace, settings, model_loader)


def _index_pending(workspace, settings, model_loader):
    with open_vectors(workspace) as client:
        collection = settings.collection
        exists = client.collection_exists(collection)
        if not exists:
            with connect(workspace) as connection:
                connection.execute(
                    """
                    UPDATE files SET indexed_at = NULL, vector_batch_id = NULL
                    WHERE vector_batch_id IN (SELECT id FROM vector_batches WHERE collection = ?)
                    """,
                    (collection,),
                )
        prune_stale(workspace, client)
    pending = pending_files(workspace, collection)
    if not pending:
        return
    embedder = model_loader(settings) if model_loader else Embedder(workspace, settings)
    if not exists:
        with open_vectors(workspace) as client:
            client.create_collection(
                collection, vectors_config=models.VectorParams(size=embedder.dimensions, distance=models.Distance.COSINE)
            )
    # Keep a single client for bulk foreground indexing.
    with (nullcontext(None) if model_loader else open_vectors(workspace)) as client:
        for file in pending:
            try:
                result = index_file(workspace, client, settings, embedder, file)
            except Exception as error:
                result = IndexResult(file.path, error=str(error) or type(error).__name__)
            yield result
    with open_vectors(workspace) as client:
        prune_stale(workspace, client)
