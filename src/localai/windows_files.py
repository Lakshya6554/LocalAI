"""Pin Windows paths with handles that reject reparse points."""

import ctypes
import msvcrt
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import BinaryIO

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
OPEN_EXISTING = 3
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
FILE_TYPE_DISK = 1
INVALID_HANDLE = ctypes.c_void_p(-1).value


class FileAttributeTagInfo(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("reparse_tag", wintypes.DWORD)]


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.argtypes = (
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
)
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.GetFileInformationByHandleEx.argtypes = (
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
)
kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
kernel.GetFileType.argtypes = (wintypes.HANDLE,)
kernel.GetFileType.restype = wintypes.DWORD
kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel.CloseHandle.restype = wintypes.BOOL


def open_handle(path: Path, *, directory: bool) -> int:
    flags = FILE_FLAG_OPEN_REPARSE_POINT
    access, sharing = GENERIC_READ, FILE_SHARE_READ
    if directory:
        flags |= FILE_FLAG_BACKUP_SEMANTICS
        access, sharing = 0, FILE_SHARE_READ | FILE_SHARE_WRITE
    # Omitting FILE_SHARE_DELETE keeps every opened ancestor at its original path.
    handle = kernel.CreateFileW(str(path), access, sharing, None, OPEN_EXISTING, flags, None)
    if handle == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FileAttributeTagInfo()
        if not kernel.GetFileInformationByHandleEx(
            handle, FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(f"Symbolic links, junctions and other reparse points are excluded: {path}")
        if bool(info.attributes & FILE_ATTRIBUTE_DIRECTORY) != directory or kernel.GetFileType(handle) != FILE_TYPE_DISK:
            raise OSError(f"Unexpected file type: {path}")
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return handle


@contextmanager
def open_root(folder: Path) -> Iterator[Path]:
    with ExitStack() as stack:
        path = Path(folder.anchor)
        stack.callback(kernel.CloseHandle, open_handle(path, directory=True))
        for component in folder.parts[1:]:
            path /= component
            stack.callback(kernel.CloseHandle, open_handle(path, directory=True))
        yield folder


@contextmanager
def open_child(directory: Path, name: str) -> Iterator[Path]:
    path = directory / name
    handle = open_handle(path, directory=True)
    try:
        yield path
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def open_regular(directory: Path, name: str) -> Iterator[BinaryIO]:
    handle = open_handle(directory / name, directory=False)
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    try:
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            yield source
    finally:
        os.close(descriptor)
