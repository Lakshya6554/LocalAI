"""SQLite-backed processing queue with a single active job lease."""

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from localai.workspace import connect

LEASE_SECONDS = 300


@dataclass(frozen=True)
class Job:
    id: int
    file_id: int
    revision: int
    operation: str
    folder: Path
    relative_path: Path
    content_hash: str
    lease_token: str


def enqueue(connection: sqlite3.Connection, file_id: int, revision: int, operation: str) -> None:
    connection.execute(
        """
        UPDATE processing_jobs
        SET status = 'superseded', lease_token = NULL, lease_until = NULL
        WHERE file_id = ? AND status IN ('pending', 'running', 'failed')
        """,
        (file_id,),
    )
    connection.execute(
        "INSERT INTO processing_jobs (file_id, revision, operation) VALUES (?, ?, ?)",
        (file_id, revision, operation),
    )


def claim(workspace: Path, *, lease_seconds: float = LEASE_SECONDS) -> Job | None:
    """Lease the oldest pending job or reclaim it after an interrupted worker."""
    if lease_seconds <= 0:
        raise ValueError("Job lease duration must be positive.")
    with connect(workspace) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = time.time()
        if connection.execute(
            "SELECT 1 FROM processing_jobs WHERE status = 'running' AND lease_until > ?", (now,)
        ).fetchone():
            return None
        row = connection.execute(
            """
            SELECT j.id, j.file_id, j.revision, j.operation, folders.path AS folder,
                   files.path AS relative_path, files.content_hash
            FROM processing_jobs AS j
            JOIN files ON files.id = j.file_id
            JOIN folders ON folders.id = files.folder_id
            WHERE j.status = 'pending' OR (j.status = 'running' AND j.lease_until <= ?)
            ORDER BY j.id LIMIT 1
            """,
            (now,),
        ).fetchone()
        if row is None:
            return None
        token = uuid4().hex
        connection.execute(
            """
            UPDATE processing_jobs
            SET status = 'running', attempts = attempts + 1, lease_token = ?, lease_until = ?
            WHERE id = ?
            """,
            (token, now + lease_seconds, row["id"]),
        )
        return Job(
            row["id"], row["file_id"], row["revision"], row["operation"],
            Path(row["folder"]), Path(row["relative_path"]), row["content_hash"], token,
        )


def renew(workspace: Path, job: Job) -> bool:
    with connect(workspace) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = time.time()
        result = connection.execute(
            """
            UPDATE processing_jobs SET lease_until = ?
            WHERE id = ? AND status = 'running' AND lease_token = ? AND lease_until > ?
            """,
            (now + LEASE_SECONDS, job.id, job.lease_token, now),
        )
        return result.rowcount == 1


def finish(
    workspace: Path,
    job: Job,
    *,
    error: str | None = None,
    publish: Callable[[sqlite3.Connection], None] | None = None,
) -> bool:
    """Record an outcome only while the worker still owns the lease."""
    with connect(workspace) as connection:
        connection.execute("BEGIN IMMEDIATE")
        result = connection.execute(
            """
            UPDATE processing_jobs
            SET status = ?, last_error = ?, lease_token = NULL, lease_until = NULL
            WHERE id = ? AND status = 'running' AND lease_token = ? AND lease_until > ?
            """,
            ("done" if error is None else "failed", error, job.id, job.lease_token, time.time()),
        )
        if result.rowcount == 1 and publish is not None:
            publish(connection)
        return result.rowcount == 1


def retry_failed(workspace: Path) -> int:
    with connect(workspace) as connection:
        result = connection.execute(
            "UPDATE processing_jobs SET status = 'pending' WHERE status = 'failed'"
        )
        return result.rowcount
