"""Read workspace health for the CLI and desktop app."""

import time
from dataclasses import dataclass
from pathlib import Path

from localai import embeddings, workspace


@dataclass(frozen=True)
class Status:
    folders: tuple[Path, ...]
    discovered: int
    extracted: int
    indexed: int
    pending: int
    running: int
    failed: int
    last_scan: str | None
    storage_bytes: int
    errors: tuple[str, ...]


def read_status(root: Path) -> Status:
    with workspace.connect(root) as connection:
        collection = embeddings.settings_for(root).collection
        connection.execute("BEGIN")
        folders = connection.execute("SELECT path, last_scan_at FROM folders ORDER BY path").fetchall()
        last_scan = max((row["last_scan_at"] for row in folders if row["last_scan_at"]), default=None)
        discovered, extracted, indexed = connection.execute(
            """
            SELECT COUNT(*), COUNT(CASE WHEN files.extracted_revision = files.revision THEN 1 END),
                   COUNT(CASE WHEN b.revision = files.revision AND b.collection = ? THEN indexed_at END)
            FROM files LEFT JOIN vector_batches AS b ON b.id = files.vector_batch_id
            WHERE files.present = 1
            """,
            (collection,),
        ).fetchone()
        counts = dict(connection.execute(
            """
            SELECT CASE WHEN status = 'running' AND lease_until <= ? THEN 'pending' ELSE status END
                   AS effective_status, COUNT(*)
            FROM processing_jobs GROUP BY effective_status
            """,
            (time.time(),),
        ).fetchall())
        errors = [
            f"Scan error: {Path(row['folder']) / row['path']}: {row['message']}"
            for row in connection.execute(
                """
                SELECT folders.path AS folder, scan_errors.path, scan_errors.message
                FROM scan_errors JOIN folders ON folders.id = scan_errors.folder_id
                ORDER BY folder, scan_errors.path
                """
            )
        ]
        errors.extend(
            f"Failed job {row['id']}: {Path(row['folder']) / row['path']}: {row['last_error']}"
            for row in connection.execute(
                """
                SELECT j.id, j.last_error, folders.path AS folder, files.path
                FROM processing_jobs AS j
                JOIN files ON files.id = j.file_id
                JOIN folders ON folders.id = files.folder_id
                WHERE j.status = 'failed' ORDER BY j.id
                """
            )
        )
    return Status(
        tuple(Path(row["path"]) for row in folders), discovered, extracted, indexed,
        counts.get("pending", 0), counts.get("running", 0), counts.get("failed", 0),
        last_scan, (root / "metadata.db").stat().st_size, tuple(errors),
    )
