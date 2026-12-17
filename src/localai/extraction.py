"""Consume queued document jobs and publish normalized blocks atomically."""

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO, TextIO

from localai import jobs
from localai.extractors import PROCESSORS
from localai.file_access import open_regular, open_root


@dataclass(frozen=True)
class ExtractionResult:
    path: Path
    operation: str
    blocks: int = 0
    error: str | None = None
    interrupted: bool = False


class LeaseLost(Exception):
    """The job was superseded or its lease expired."""


def copy_snapshot(job: jobs.Job, target: BinaryIO, check_lease: Callable[[], None]) -> None:
    relative = job.relative_path
    if relative.anchor or ".." in relative.parts or not relative.name:
        raise ValueError("Invalid registered file path.")
    digest = hashlib.sha256()
    with open_root(job.folder / relative.parent) as directory, open_regular(directory, relative.name) as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            target.write(chunk)
            check_lease()
    if digest.hexdigest() != job.content_hash:
        raise ValueError("File contents changed after discovery. Run localai reindex.")
    target.flush()


def store_blocks(connection: sqlite3.Connection, job: jobs.Job, spool: TextIO) -> None:
    connection.execute("DELETE FROM extracted_blocks WHERE file_id = ?", (job.file_id,))
    spool.seek(0)
    connection.executemany(
        """
        INSERT INTO extracted_blocks (file_id, revision, ordinal, text, location)
        VALUES (?, ?, ?, ?, ?)
        """,
        ((job.file_id, job.revision, number, *json.loads(line)) for number, line in enumerate(spool, 1)),
    )
    connection.execute(
        "UPDATE files SET extracted_revision = ? WHERE id = ?", (job.revision, job.file_id)
    )


def clear_blocks(connection: sqlite3.Connection, job: jobs.Job) -> None:
    connection.execute("DELETE FROM extracted_blocks WHERE file_id = ?", (job.file_id,))
    connection.execute("UPDATE files SET extracted_revision = NULL WHERE id = ?", (job.file_id,))


def extract_job(workspace: Path, job: jobs.Job) -> ExtractionResult:
    path = job.folder / job.relative_path
    if job.operation == "delete":
        completed = jobs.finish(workspace, job, publish=lambda connection: clear_blocks(connection, job))
        return ExtractionResult(path, job.operation, interrupted=not completed)

    next_check = time.monotonic() + jobs.LEASE_SECONDS / 3

    def check_lease() -> None:
        nonlocal next_check
        now = time.monotonic()
        if now >= next_check:
            if not jobs.renew(workspace, job):
                raise LeaseLost
            next_check = now + jobs.LEASE_SECONDS / 3

    cache = workspace / "cache"
    suffix = path.suffix.lower()
    with TemporaryFile(mode="w+t", encoding="utf-8", dir=cache) as spool:
        count = 0
        try:
            with TemporaryDirectory(dir=cache) as directory:
                snapshot = Path(directory) / f"source{suffix}"
                with snapshot.open("wb") as target:
                    copy_snapshot(job, target, check_lease)
                for block in PROCESSORS[suffix](snapshot):
                    location = json.dumps(
                        {key: value for key, value in asdict(block.location).items() if value is not None},
                        ensure_ascii=False,
                    )
                    spool.write(json.dumps([block.text, location], ensure_ascii=False) + "\n")
                    count += 1
                    check_lease()
        except LeaseLost:
            return ExtractionResult(path, job.operation, interrupted=True)
        except Exception as error:
            message = str(error) or type(error).__name__
            completed = jobs.finish(workspace, job, error=message)
            return ExtractionResult(path, job.operation, error=message, interrupted=not completed)

        completed = jobs.finish(
            workspace, job, publish=lambda connection: store_blocks(connection, job, spool)
        )
        return ExtractionResult(path, job.operation, blocks=count, interrupted=not completed)


def extract_pending(workspace: Path) -> Iterator[ExtractionResult]:
    with jobs.worker_lock(workspace):
        while job := jobs.claim(workspace):
            result = extract_job(workspace, job)
            yield result
            if result.interrupted:
                break
