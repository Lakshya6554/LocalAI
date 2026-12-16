"""Open registered directories and files without following links."""

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

if os.name == "nt":
    from localai.windows_files import open_child, open_regular, open_root
else:
    DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    @contextmanager
    def open_root(folder: Path) -> Iterator[int]:
        descriptor = os.open(folder.anchor, DIRECTORY_FLAGS)
        try:
            for component in folder.parts[1:]:
                child = os.open(component, DIRECTORY_FLAGS, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            yield descriptor
        finally:
            os.close(descriptor)

    @contextmanager
    def open_child(directory: int, name: str) -> Iterator[int]:
        descriptor = os.open(name, DIRECTORY_FLAGS, dir_fd=directory)
        try:
            yield descriptor
        finally:
            os.close(descriptor)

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


def stat_entry(directory: int | Path, name: str) -> os.stat_result:
    if isinstance(directory, Path):
        return (directory / name).lstat()
    return os.stat(name, dir_fd=directory, follow_symlinks=False)


def is_link(entry: os.DirEntry) -> bool:
    if os.name == "nt":
        return bool(entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return entry.is_symlink()
