"""Split normalized text at token boundaries while retaining its source location."""

import json
from collections.abc import Iterator
from dataclasses import dataclass

from localai.embeddings import Embedder


@dataclass(frozen=True)
class Chunk:
    text: str
    embedding_text: str
    location: str


def split_block(text: str, location: str, embedder: Embedder) -> Iterator[Chunk]:
    source = json.loads(location)
    context = source.get("section") or source.get("sheet") or ""
    if context == text:
        context = ""
    context_offsets = embedder.offsets(context)
    context_limit = min(24, embedder.token_budget // 4)
    if len(context_offsets) > context_limit:
        context = context[:context_offsets[context_limit - 1][1]]
    prefix = f"{context}\n" if context else ""
    budget = embedder.token_budget - len(embedder.offsets(prefix)) - 2
    offsets = [(start, end) for start, end in embedder.offsets(text) if start < end]
    overlap = min(24, budget // 5)
    for start in range(0, len(offsets), budget - overlap):
        end = min(start + budget, len(offsets))
        first_character = 0 if start == 0 else offsets[start][0]
        last_character = len(text) if end == len(offsets) else offsets[end - 1][1]
        piece = text[first_character:last_character].strip()
        if piece:
            yield Chunk(piece, prefix + piece, location)
        if end == len(offsets):
            break
