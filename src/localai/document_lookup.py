"""Find files by their indexed filenames or exact phrases in searchable text."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from localai.embeddings import settings_for
from localai.extractors import PROCESSORS
from localai.retrieval import SearchHit, search_scope
from localai.workspace import connect

RESUME = r"(?:r[ée]sum[ée]s?|cvs?|curriculum vitae)"
FIND_RESUMES = re.compile(
    rf"(?:give me|list|show(?: me)?|find|which|any)\s+(?:all\s+|the\s+|any\s+)?{RESUME}"
    r"(?:\s+(?:present\s+)?(?:in|across)\s+(?:this|the|my)\s+(?:workspace|folders?))?",
    re.IGNORECASE,
)
FIND_TOPIC = re.compile(
    r"(?:any|are there any|find|show(?: me)?|list|which|give me)\s+(?:all\s+|any\s+|the\s+)?"
    r"(?:documents?|files?)\s+(?:about|on|related to|mentioning|that mention)\s+(.+)",
    re.IGNORECASE,
)
RESUME_OWNER = re.compile(
    rf"what projects (?:has|have|did|does)\s+(.+?)\s+(?:mentioned|mention|listed|list|included|include)\s+"
    rf"in\s+(?:his|her|their|the)\s+{RESUME}",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Lookup:
    kind: str
    term: str = ""


def parse(question: str) -> Lookup | None:
    question = question.rstrip("?.!").strip()
    if FIND_RESUMES.fullmatch(question):
        return Lookup("resumes")
    if match := FIND_TOPIC.fullmatch(question):
        term = match[1].strip(" \"'`")
        if re.search(r"[^\W_]", term):
            return Lookup("topic", term)
    if match := RESUME_OWNER.fullmatch(question):
        return Lookup("owner", match[1])
    return None


def phrase_pattern(term: str) -> str:
    return r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, term.split())) + r"(?![^\W_])"


def filenames(
    workspace: Path, request: Lookup, *, folder: Path | None, folders: tuple[Path, ...], file_type: str | None,
) -> list[SearchHit]:
    collection = settings_for(workspace).collection
    title_resume = re.compile(rf"(?<![^\W_]){RESUME}(?![^\W_])", re.IGNORECASE)
    term = re.compile(phrase_pattern(request.term), re.IGNORECASE) if request.term else None
    matches = []
    with connect(workspace) as connection:
        connection.execute("BEGIN")
        roots, processor = search_scope(connection, folder, folders, file_type)
        if term is not None:
            connection.create_function("matches_phrase", 1, lambda text: bool(term.search(text)), deterministic=True)
        files = connection.execute(
            """
            SELECT folders.path AS root, files.path, b.id AS batch_id
            FROM files JOIN folders ON folders.id = files.folder_id
            JOIN vector_batches AS b ON b.id = files.vector_batch_id
                AND b.file_id = files.id AND b.revision = files.revision
            WHERE files.present = 1 AND files.indexed_at IS NOT NULL AND b.collection = ?
            ORDER BY folders.path, files.path
            """,
            (collection,),
        )
        for row in files:
            root = Path(row["root"])
            path = root / row["path"]
            if roots and root not in roots:
                continue
            if processor is not None and PROCESSORS.get(path.suffix.lower()) is not processor:
                continue
            title = re.sub(r"([a-z])([A-Z])", r"\1 \2", path.stem)
            if request.kind != "topic" and not title_resume.search(title):
                continue

            title_match = term is None or bool(term.search(title))
            passage = None
            if term is not None:
                passage = connection.execute(
                    "SELECT text, location FROM vector_chunks WHERE batch_id = ? AND matches_phrase(text) LIMIT 1",
                    (row["batch_id"],),
                ).fetchone()
            if passage is None and title_match:
                passage = connection.execute(
                    "SELECT text, location FROM vector_chunks WHERE batch_id = ? LIMIT 1",
                    (row["batch_id"],),
                ).fetchone()
            if passage is not None:
                matches.append(SearchHit(path, passage["text"], json.loads(passage["location"]), float(title_match)))
    return sorted(matches, key=lambda hit: (-hit.score, hit.path.name.casefold(), str(hit.path)))
