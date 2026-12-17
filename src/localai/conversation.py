"""Bound conversation hints and resolve references to previously cited files."""

import re
from dataclasses import dataclass
from pathlib import Path

RECENT_TURNS = 4
MAX_FILES = 5
FILE_REFERENCE = re.compile(
    r"\b(?:that|this|those|these|the same|the previous|the last)\s+(?P<kind>files?|documents?)\b"
    r"|\bit\b(?=\s+(?:say|mention|list|give)\b)|(?<=\bin )it\b", re.IGNORECASE,
)


def bracketed_citations(text: str) -> str:
    return re.sub(r"\[\d+\]", "", text)


def short_text(value, limit: int) -> str:
    return " ".join(value[:limit].split()) if isinstance(value, str) else ""


def file_paths(value) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(dict.fromkeys(
        path for path in value[:MAX_FILES]
        if isinstance(path, str) and 0 < len(path) <= 8192 and "\0" not in path and Path(path).is_absolute()
    ))


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str
    cited_files: tuple[str, ...]


@dataclass(frozen=True)
class Context:
    turns: tuple[Turn, ...] = ()
    earlier_topics: tuple[str, ...] = ()
    earlier_cited_files: tuple[str, ...] = ()
    selected_files: tuple[str, ...] = ()

    @classmethod
    def from_request(cls, value: dict) -> "Context":
        turns, topics = value.get("turns"), value.get("earlierTopics")
        recent = tuple(
            Turn(short_text(turn.get("question"), 600), short_text(turn.get("answer"), 600), file_paths(turn.get("citedFiles")))
            for turn in turns[-RECENT_TURNS:] if isinstance(turn, dict)
        ) if isinstance(turns, list) else ()
        earlier = tuple(short_text(topic, 160) for topic in topics[-RECENT_TURNS:]) if isinstance(topics, list) else ()
        return cls(recent, earlier, file_paths(value.get("earlierCitedFiles")), file_paths(value.get("selectedFiles")))

    def last_cited_files(self) -> tuple[str, ...]:
        return next((turn.cited_files for turn in reversed(self.turns) if turn.cited_files), self.earlier_cited_files)

    def query_topic(self) -> str:
        topics = [*self.earlier_topics, *(turn.question for turn in self.turns)]
        return next((topic for topic in reversed(topics) if topic and not FILE_REFERENCE.search(topic)), "")[:400]

    def prompt_hints(self) -> dict:
        return {
            "earlier_topics": [topic[:100] for topic in self.earlier_topics if topic],
            "recent_turns": [{"question": turn.question[:220], "answer": bracketed_citations(turn.answer)[:220]}
                             for turn in self.turns[-2:]],
        }
