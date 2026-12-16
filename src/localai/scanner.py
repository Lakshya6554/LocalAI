"""Discover supported files and reconcile them with workspace metadata."""

import hashlib
import os
import sqlite3
import stat
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import BinaryIO

import yaml

from localai.extractors import PROCESSORS
from localai.jobs import enqueue
from localai.workspace import WorkspaceError, connect

DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@dataclass(frozen=True)
class FileSnapshot:
    path: Path
    metadata: os.stat_result
    content_hash: str

    @property
    def identity(self) -> tuple[int, int, str]:
        return self.metadata.st_dev, self.metadata.st_ino, self.content_hash


@dataclass(frozen=True)
class ScanResult:
    folder: Path
    discovered: int
    added: int
    changed: int
    moved: int
    deleted: int
    errors: dict[Path, str]


def load_exclusions(workspace: Path) -> tuple[str, ...]:
    try:
        config = yaml.safe_load((workspace / "config.yaml").read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise WorkspaceError("Missing workspace configuration. Run `localai init`.") from error
    except yaml.YAMLError as error:
        raise WorkspaceError(f"Invalid workspace configuration: {error}") from error
    if config is None:
        return ()
    if not isinstance(config, dict):
        raise WorkspaceError("Workspace configuration must be a YAML mapping.")
    patterns = config.get("exclusions", [])
    if not isinstance(patterns, list) or any(
        not isinstance(pattern, str) or not pattern for pattern in patterns
    ):
        raise WorkspaceError("The exclusions setting must be a list of nonempty strings.")
    return tuple(patterns)


def open_root(folder: Path) -> int:
    # Open each component relative to its parent so replacing an ancestor with a
    # symlink cannot redirect a registered folder outside its canonical path.
    descriptor = os.open(folder.anchor, DIRECTORY_FLAGS)
    try:
        for component in folder.parts[1:]:
            child = os.open(component, DIRECTORY_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def open_regular(directory: int, name: str) -> Iterator[BinaryIO]:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(name, flags, dir_fd=directory)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("Path is no longer a regular file.")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            yield source
    finally:
        os.close(descriptor)


def read_file(directory: int, path: Path) -> FileSnapshot:
    with open_regular(directory, path.name) as source:
        before = os.fstat(source.fileno())
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        after = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if file_signature(before) != file_signature(after):
            raise OSError("File changed during the scan. Reindex to try again.")
    return FileSnapshot(path, after, digest)


def file_signature(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev, metadata.st_ino, metadata.st_mode, metadata.st_size,
        metadata.st_mtime_ns, metadata.st_ctime_ns,
    )


def is_excluded(path: Path, is_directory: bool, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if pattern.endswith("/") and not is_directory:
            continue
        glob = pattern.rstrip("/")
        target = path.as_posix() if "/" in glob else path.name
        if fnmatchcase(target, glob):
            return True
    return False


def discover(
    folder: Path, workspace: Path, patterns: tuple[str, ...]
) -> tuple[dict[Path, FileSnapshot], dict[Path, str]]:
    files: dict[Path, FileSnapshot] = {}
    errors: dict[Path, str] = {}

    def walk(directory: int, relative: Path) -> None:
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = relative / entry.name
                    try:
                        if entry.is_symlink() or folder / path == workspace:
                            continue
                        is_directory = entry.is_dir(follow_symlinks=False)
                        if is_excluded(path, is_directory, patterns):
                            continue
                        if is_directory:
                            child = os.open(entry.name, DIRECTORY_FLAGS, dir_fd=directory)
                            try:
                                walk(child, path)
                            finally:
                                os.close(child)
                        elif (
                            path.suffix.lower() in PROCESSORS
                            and entry.is_file(follow_symlinks=False)
                        ):
                            files[path] = read_file(directory, path)
                    except OSError as error:
                        errors[path] = str(error)
        except OSError as error:
            errors[relative] = str(error)

    try:
        root = open_root(folder)
    except OSError as error:
        errors[Path(".")] = str(error)
    else:
        try:
            walk(root, Path("."))
        finally:
            os.close(root)
    return files, errors


def save_file(
    connection: sqlite3.Connection,
    folder_id: int,
    snapshot: FileSnapshot,
    existing: sqlite3.Row | None,
) -> bool:
    size, modified_ns = snapshot.metadata.st_size, snapshot.metadata.st_mtime_ns
    device, inode, content_hash = snapshot.identity
    values = (snapshot.path.as_posix(), size, modified_ns, device, inode, content_hash)
    if existing is None:
        result = connection.execute(
            """
            INSERT INTO files (folder_id, path, size, modified_ns, device, inode, content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (folder_id, *values),
        )
        enqueue(connection, result.lastrowid, 1, "process")
        return True

    changed = existing["content_hash"] != content_hash
    revision = existing["revision"] + changed
    previous_values = tuple(existing[key] for key in ("path", "size", "modified_ns", "device", "inode"))
    if changed or values[:-1] != previous_values:
        connection.execute(
            """
            UPDATE files SET path = ?, size = ?, modified_ns = ?, device = ?, inode = ?,
                content_hash = ?, revision = ?, indexed_at = ?
            WHERE id = ?
            """,
            (*values, revision, None if changed else existing["indexed_at"], existing["id"]),
        )
    if changed:
        enqueue(connection, existing["id"], revision, "process")
    return changed


def reconcile(workspace: Path, folder: Path, patterns: tuple[str, ...]) -> ScanResult:
    with connect(workspace) as connection:
        # Serialize scan commits with scans and folder removal. A slower scan
        # cannot overwrite a newer scan's view of the same folder.
        connection.execute("BEGIN IMMEDIATE")
        registered = connection.execute(
            "SELECT id FROM folders WHERE path = ?", (str(folder),)
        ).fetchone()
        if registered is None:
            raise WorkspaceError(f"Folder is not registered: {folder}")
        folder_id = registered["id"]
        files, errors = discover(folder, workspace, patterns)
        existing = {
            Path(row["path"]): row for row in connection.execute(
                "SELECT * FROM files WHERE folder_id = ? AND present = 1", (folder_id,)
            )
        }
        missing = existing.keys() - files.keys()
        removed = {
            path: existing[path]
            for path in missing
            if not any(parent in errors for parent in (path, *path.parents))
        }
        new = files.keys() - existing.keys()
        removed_by_identity = {}
        for row in removed.values():
            identity = (row["device"], row["inode"], row["content_hash"])
            removed_by_identity.setdefault(identity, []).append(row)
        new_identities = Counter(files[path].identity for path in new)

        moved = 0
        added = 0
        changed = 0
        for path, snapshot in files.items():
            previous = existing.get(path)
            if previous is not None:
                changed += save_file(connection, folder_id, snapshot, previous)
                continue
            matches = removed_by_identity.get(snapshot.identity, [])
            if len(matches) == 1 and new_identities[snapshot.identity] == 1:
                previous = matches[0]
                del removed[Path(previous["path"])]
                moved += 1
            else:
                added += 1
            save_file(connection, folder_id, snapshot, previous)

        for row in removed.values():
            revision = row["revision"] + 1
            connection.execute(
                "UPDATE files SET present = 0, revision = ?, indexed_at = NULL WHERE id = ?",
                (revision, row["id"]),
            )
            enqueue(connection, row["id"], revision, "delete")
        connection.execute("DELETE FROM scan_errors WHERE folder_id = ?", (folder_id,))
        connection.executemany(
            "INSERT INTO scan_errors (folder_id, path, message) VALUES (?, ?, ?)",
            ((folder_id, path.as_posix(), error) for path, error in errors.items()),
        )
        connection.execute(
            "UPDATE folders SET last_scan_at = CURRENT_TIMESTAMP WHERE id = ?", (folder_id,)
        )
    return ScanResult(folder, len(files), added, changed, moved, len(removed), errors)
