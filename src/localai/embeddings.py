"""Configure and run a pinned embedding model on the local CPU."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from localai.workspace import WorkspaceError, load_config

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_REVISION = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
CHUNK_VERSION = 1


@dataclass(frozen=True)
class EmbeddingSettings:
    model: str
    revision: str

    @property
    def collection(self) -> str:
        key = f"{self.model}@{self.revision}/chunks-{CHUNK_VERSION}"
        return "localai_" + hashlib.sha256(key.encode()).hexdigest()[:32]


def settings_for(workspace: Path) -> EmbeddingSettings:
    config = load_config(workspace)
    model = config.get("embedding_model", DEFAULT_MODEL)
    revision = config.get("embedding_revision")
    if revision is None and model == DEFAULT_MODEL:
        revision = DEFAULT_REVISION
    if not isinstance(model, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", model):
        raise WorkspaceError("embedding_model must be a repository ID in owner/model format.")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        raise WorkspaceError("embedding_revision must be a 40-character model commit ID.")
    return EmbeddingSettings(model, revision.lower())


class Embedder:
    def __init__(self, workspace: Path, settings: EmbeddingSettings, *, local_only: bool = False) -> None:
        from sentence_transformers import SentenceTransformer

        try:
            self.model = SentenceTransformer(
                settings.model,
                revision=settings.revision,
                cache_folder=str(workspace / "models"),
                device="cpu",
                token=False,
                trust_remote_code=False,
                local_files_only=local_only,
                model_kwargs={"use_safetensors": True},
            )
        except (OSError, ValueError, RuntimeError) as error:
            raise WorkspaceError(f"Could not load embedding model {settings.model}: {error}") from error

        dimension = getattr(self.model, "get_embedding_dimension", None)
        self.dimensions = dimension() if dimension else self.model.get_sentence_embedding_dimension()
        if self.dimensions is None:
            raise WorkspaceError("Could not determine the embedding model's vector dimensions.")
        self.tokenizer = self.model.tokenizer
        if not self.tokenizer.is_fast:
            raise WorkspaceError("The embedding model must provide a fast tokenizer with source offsets.")
        self.token_budget = min(200, self.model.max_seq_length - self.tokenizer.num_special_tokens_to_add())
        if self.token_budget < 8:
            raise WorkspaceError("The embedding model's input window is too small.")

    def offsets(self, text: str) -> list[tuple[int, int]]:
        tokens = self.tokenizer(
            text, add_special_tokens=False, return_offsets_mapping=True, truncation=False, verbose=False
        )
        return tokens["offset_mapping"]

    def encode(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(
            texts, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False
        ).tolist()
