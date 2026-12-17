"""Resolve explicit document names against the registered file catalog."""

import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from localai.extractors import PROCESSORS
from localai.workspace import WorkspaceError

# Unquoted names may contain commas, parentheses, and apostrophes between letters.
TOKENS = re.compile(r'''(?<!\w)(?:"([^"\n]+)"|'([^'\n]+)'|`([^`\n]+)`)|(?:[^\s"'`<>\[\]{};!?]|(?<=\w)'(?=\w))+''')

COPY_SUFFIX = re.compile(r"\(\d+\)\.\w+")


@dataclass(frozen=True)
class ReferencedFile:
    path: Path
    batch_id: str
    name: str


def reference_key(name: str) -> str:
    path = name.replace("\\", "/")
    normalized = Path(path).as_posix()
    return os.path.normcase(f"./{normalized}" if path.startswith("./") else normalized)


def is_document_name(name: str) -> bool:
    path = name.replace("\\", "/")
    return "://" not in path and Path(path).suffix.lower() in PROCESSORS


def trim_punctuation(token: str) -> str:
    """Drop sentence punctuation around a name, keeping parentheses that belong to it."""
    previous = None
    while token != previous:
        previous = token
        token = token.lstrip(",").rstrip(".:,")
        if token.startswith("(") and token.count("(") > token.count(")"):
            token = token[1:]
        elif token.endswith(")") and token.count(")") > token.count("("):
            token = token[:-1]
        elif token.startswith("(") and token.endswith(")"):
            token = token[1:-1]
        if token[-2:] in ("'s", "\u2019s") and is_document_name(token[:-2]):
            token = token[:-2]
    return token


def unquoted_names(token: str) -> Iterator[str]:
    """Split a token where a comma or parenthesis follows a complete filename."""
    name = ""
    for piece in re.split(r"([,(])", token):
        if piece in (",", "(") and is_document_name(trim_punctuation(name)):
            yield trim_punctuation(name)
            name = ""
        name += piece
    yield trim_punctuation(name)


def explicit_names(text: str) -> tuple[str, ...]:
    names = {}
    for match in TOKENS.finditer(text):
        quoted = next((group for group in match.groups() if group is not None), None)
        for name in (quoted,) if quoted is not None else unquoted_names(match[0]):
            # "(1).pdf" alone is the tail of an unquoted "report (1).pdf", not a filename.
            if is_document_name(name) and not (quoted is None and COPY_SUFFIX.fullmatch(name)):
                names.setdefault(reference_key(name), name)
    return tuple(names.values())


def resolve(
    connection: sqlite3.Connection,
    names: tuple[str, ...],
    roots: set[Path],
    collection: str,
    processor: Callable | None,
) -> list[ReferencedFile]:
    if not names:
        return []

    keys = {name: reference_key(name) for name in names}
    basenames = {os.path.normcase(Path(key).name) for key in keys.values()}
    matches = {key: [] for key in keys.values()}
    rows = connection.execute(
        """
        SELECT folders.path AS root, files.path, files.indexed_at, b.id AS batch_id,
               j.status AS job_status, j.last_error
        FROM files JOIN folders ON folders.id = files.folder_id
        LEFT JOIN vector_batches AS b ON b.id = files.vector_batch_id
            AND b.revision = files.revision AND b.collection = ?
        LEFT JOIN processing_jobs AS j ON j.file_id = files.id AND j.revision = files.revision
        WHERE files.present = 1
        """,
        (collection,),
    )
    for row in rows:
        root, relative = Path(row["root"]), Path(row["path"])
        if os.path.normcase(relative.name) not in basenames or (roots and root not in roots):
            continue
        candidates = (
            relative.name, relative.as_posix(), f"./{relative.as_posix()}",
            (Path(root.name) / relative).as_posix(), (root / relative).as_posix(),
        )
        for key in {reference_key(candidate) for candidate in candidates}:
            if key in matches:
                matches[key].append(row)

    files = {}
    for name, key in keys.items():
        candidates = matches[key]
        paths = sorted({Path(row["root"]) / row["path"] for row in candidates})
        if not paths:
            scope = " in the current search scope" if roots else ""
            raise WorkspaceError(f'No registered file{scope} matches "{name}". Check the name and scope, or run Index files to discover it.')
        if len(paths) > 1:
            options = "\n".join(f'"{path}"' for path in paths[:10])
            more = f"\n{len(paths) - 10} more matches. Narrow the search scope to see them." if len(paths) > 10 else ""
            raise WorkspaceError(f'"{name}" matches multiple files. Specify one of these paths:\n{options}{more}')

        row, path = candidates[0], paths[0]
        if processor is not None and PROCESSORS.get(path.suffix.lower()) is not processor:
            raise WorkspaceError(f'"{path}" does not match the selected file type. Change or clear the file type filter.')
        try:
            current = path.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise WorkspaceError(f'"{path}" is missing or inaccessible. Restore it or run Index files to refresh the workspace.') from error
        if not current.is_relative_to(Path(row["root"])) or not current.is_file():
            raise WorkspaceError(f'"{path}" is no longer available in its registered folder. Run Index files to refresh the workspace.')
        if row["job_status"] == "failed":
            raise WorkspaceError(f'Could not extract "{path}": {row["last_error"]}. Repair the file, then run Index files to retry.')
        if not row["indexed_at"] or not row["batch_id"]:
            raise WorkspaceError(f'"{path}" is waiting to be indexed. Run Index files, then retry the question.')
        if not connection.execute("SELECT 1 FROM vector_chunks WHERE batch_id = ? LIMIT 1", (row["batch_id"],)).fetchone():
            raise WorkspaceError(f'"{path}" has no searchable text. Check that the document contains extractable text and reindex it.')
        files.setdefault(path, ReferencedFile(path, row["batch_id"], name))
    return list(files.values())
