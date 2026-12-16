"""Initialize the local workspace and manage registered folders."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

SCHEMA_VERSION = 3
DEFAULT_CONFIG = "# LocalAI workspace settings\nexclusions: []\n"

MIGRATIONS = (
    (
        """
        CREATE TABLE folders (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
    ),
    (
        "ALTER TABLE folders ADD COLUMN last_scan_at TEXT",
        """
        CREATE TABLE files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
            path TEXT NOT NULL,
            size INTEGER NOT NULL,
            modified_ns INTEGER NOT NULL,
            device INTEGER NOT NULL,
            inode INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            present INTEGER NOT NULL DEFAULT 1,
            indexed_at TEXT
        )
        """,
        "CREATE UNIQUE INDEX files_present_path ON files(folder_id, path) WHERE present = 1",
        """
        CREATE TABLE processing_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            operation TEXT NOT NULL CHECK (operation IN ('process', 'delete')),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'running', 'done', 'failed', 'superseded')),
            attempts INTEGER NOT NULL DEFAULT 0,
            lease_token TEXT,
            lease_until REAL,
            last_error TEXT,
            UNIQUE (file_id, revision)
        )
        """,
        "CREATE INDEX processing_jobs_status ON processing_jobs(status, id)",
        """
        CREATE TABLE scan_errors (
            folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
            path TEXT NOT NULL,
            message TEXT NOT NULL,
            PRIMARY KEY (folder_id, path)
        )
        """,
    ),
    (
        "ALTER TABLE files ADD COLUMN extracted_revision INTEGER",
        """
        CREATE TABLE extracted_blocks (
            file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL,
            ordinal INTEGER NOT NULL,
            text TEXT NOT NULL,
            location TEXT NOT NULL,
            PRIMARY KEY (file_id, ordinal)
        )
        """,
    ),
)


class WorkspaceError(Exception):
    """An operation cannot proceed in the current workspace."""


@contextmanager
def connect(workspace: Path, *, create: bool = False) -> Iterator[sqlite3.Connection]:
    database = workspace / "metadata.db"
    if not create and not database.is_file():
        raise WorkspaceError("Workspace is not initialized. Run `localai init`.")

    mode = "rwc" if create else "rw"
    connection = sqlite3.connect(f"{database.as_uri()}?mode={mode}", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            connection.execute("PRAGMA foreign_keys = ON")
            if not create:
                version = schema_version(connection)
                if version == 0 or version > SCHEMA_VERSION:
                    raise WorkspaceError("Unsupported workspace schema. Check your LocalAI version.")
                if version < SCHEMA_VERSION:
                    connection.execute("BEGIN IMMEDIATE")
                    migrate(connection)
                    connection.commit()
            yield connection
    finally:
        connection.close()


def schema_version(connection: sqlite3.Connection) -> int:
    return connection.execute("PRAGMA user_version").fetchone()[0]


def migrate(connection: sqlite3.Connection) -> None:
    version = schema_version(connection)
    if version > SCHEMA_VERSION:
        raise WorkspaceError("Unsupported workspace schema. Check your LocalAI version.")
    for number, statements in enumerate(MIGRATIONS[version:], start=version + 1):
        for statement in statements:
            connection.execute(statement)
        connection.execute(f"PRAGMA user_version = {number}")


def initialize(workspace: Path) -> None:
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect(workspace, create=True) as connection:
        connection.execute("BEGIN IMMEDIATE")
        migrate(connection)

        for name in ("qdrant", "models", "cache", "logs"):
            (workspace / name).mkdir(exist_ok=True)

        config = workspace / "config.yaml"
        if not config.exists():
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=workspace, delete=False) as draft:
                draft_path = Path(draft.name)
                try:
                    draft.write(DEFAULT_CONFIG)
                    draft.close()
                    draft_path.replace(config)
                finally:
                    draft_path.unlink(missing_ok=True)


def register_folder(workspace: Path, folder: Path) -> Path:
    folder = folder.expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise WorkspaceError(f"Path is not a directory: {folder}")
    if not os.access(folder, os.R_OK | os.X_OK):
        raise WorkspaceError(f"Folder is not accessible: {folder}")
    if folder.is_relative_to(workspace):
        raise WorkspaceError("Choose a folder outside the LocalAI workspace.")

    with connect(workspace) as connection:
        connection.execute("BEGIN IMMEDIATE")
        for (registered_path,) in connection.execute("SELECT path FROM folders"):
            registered = Path(registered_path)
            if folder == registered:
                raise WorkspaceError(f"Folder is already registered: {folder}")
            if folder.is_relative_to(registered) or registered.is_relative_to(folder):
                raise WorkspaceError(f"Folder overlaps a registered folder: {registered}")
        connection.execute("INSERT INTO folders (path) VALUES (?)", (str(folder),))
    return folder


def registered_folders(workspace: Path) -> list[Path]:
    with connect(workspace) as connection:
        rows = connection.execute("SELECT path FROM folders ORDER BY path")
        return [Path(path) for (path,) in rows]


def remove_folder(workspace: Path, folder: Path) -> None:
    with connect(workspace) as connection:
        result = connection.execute("DELETE FROM folders WHERE path = ?", (str(folder),))
        if result.rowcount == 0:
            raise WorkspaceError(f"Folder is not registered: {folder}")
