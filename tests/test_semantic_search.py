import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from localai import indexing, retrieval, scanner, workspace
from localai.chunking import split_block
from localai.cli import app
from localai.embeddings import settings_for


class FixtureEmbedder:
    """Keep storage and lifecycle tests independent of model downloads."""

    dimensions = 3
    token_budget = 16
    encoded: list[str] = []

    def __init__(self, workspace, settings):
        pass

    def offsets(self, text):
        return [match.span() for match in re.finditer(r"\S+", text)]

    def encode(self, texts):
        self.encoded.extend(texts)
        vectors = []
        for text in texts:
            words = text.lower()
            if any(word in words for word in ("refund", "reimburs", "receipts")):
                vectors.append([1.0, 0.0, 0.0])
            elif any(word in words for word in ("garden", "basil")):
                vectors.append([0.0, 1.0, 0.0])
            else:
                vectors.append([0.0, 0.0, 1.0])
        return vectors


@pytest.fixture
def localai(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspace"
    docs = tmp_path.resolve() / "docs"
    docs.mkdir()
    FixtureEmbedder.encoded = []
    monkeypatch.setattr(indexing, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)

    def invoke(*args, answer=None):
        return CliRunner().invoke(app, ["--workspace", str(root), *map(str, args)], input=answer)

    assert invoke("init").exit_code == 0
    return root, docs, invoke


def point_count(workspace_path: Path, collection: str) -> int:
    with indexing.open_vectors(workspace_path) as client:
        return client.count(collection, exact=True).count


def test_chunking_preserves_source_locations_and_token_budget():
    embedder = FixtureEmbedder(None, None)
    location = '{"page":5,"section":"Travel expenses"}'
    text = " ".join(f"word{number}" for number in range(70))
    chunks = list(split_block(text, location, embedder))
    assert len(chunks) > 1
    assert chunks[0].text.startswith("word0 ")
    assert chunks[-1].text.endswith("word69")
    assert all(chunk.location == location for chunk in chunks)
    assert all(chunk.embedding_text.startswith("Travel expenses\n") for chunk in chunks)
    assert all(len(embedder.offsets(chunk.embedding_text)) <= embedder.token_budget for chunk in chunks)
    assert set.union(*(set(chunk.text.split()) for chunk in chunks)) == set(text.split())


def test_index_search_filters_and_unchanged_files(localai):
    root, docs, invoke = localai
    (docs / "expenses.md").write_text("# Travel\n\nSubmit receipts for a refund.")
    other = docs.parent / "other"
    other.mkdir()
    (other / "garden.txt").write_text("Water the basil each morning.")
    assert invoke("add", docs).exit_code == 0
    assert invoke("add", other).exit_code == 0
    assert invoke("extract").exit_code == 0
    result = invoke("index")
    assert result.exit_code == 0, result.output
    assert "2 indexed, 0 skipped, 0 failed" in result.stdout
    assert "Indexed files: 2" in invoke("status").stdout
    assert "Pending indexing: 0" in invoke("status").stdout

    query = "How do I get reimbursed for a work trip?"
    hits = retrieval.search(root, query, limit=1)
    assert len(hits) == 1
    assert hits[0].path == docs / "expenses.md"
    assert "Submit receipts" in hits[0].text
    assert hits[0].location == {"section": "Travel", "line_start": 3, "line_end": 3}
    result = invoke("search", query, "--type", "md", "--limit", 1)
    assert result.exit_code == 0
    assert "expenses.md (section Travel, line 3)" in result.stdout
    assert "garden.txt" in invoke("search", query, "--folder", other, "--type", "txt").stdout
    assert "No indexed matches" in invoke("search", query, "--folder", other, "--type", "md").stdout

    encoded_before = len(FixtureEmbedder.encoded)
    assert "0 new, 0 changed" in invoke("reindex").stdout
    assert "0 indexed" in invoke("index").stdout
    assert len(FixtureEmbedder.encoded) == encoded_before

    (docs / "expenses.md").rename(docs / "expenses.txt")
    assert "1 moved" in invoke("reindex").stdout
    assert "1 extracted" in invoke("extract").stdout
    assert "1 indexed" in invoke("index").stdout
    assert retrieval.search(root, query, file_type="md") == []
    assert retrieval.search(root, query, file_type="txt", limit=1)[0].path == docs / "expenses.txt"


def test_interrupted_vector_write_is_hidden_then_cleaned_and_retried(localai, monkeypatch):
    root, docs, invoke = localai
    (docs / "garden.txt").write_text("Water the basil.")
    assert invoke("add", docs).exit_code == 0
    assert invoke("extract").exit_code == 0
    assert invoke("index").exit_code == 0
    collection = settings_for(root).collection
    assert point_count(root, collection) == 1

    (docs / "expenses.txt").write_text("Submit receipts for a refund.")
    assert invoke("reindex").exit_code == 0
    assert invoke("extract").exit_code == 0
    real_upsert = indexing.QdrantClient.upsert

    def crash_after_upsert(client, *args, **kwargs):
        real_upsert(client, *args, **kwargs)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(indexing.QdrantClient, "upsert", crash_after_upsert)
        with pytest.raises(KeyboardInterrupt):
            list(indexing.index_pending(root))
    assert point_count(root, collection) == 2
    assert "Indexed files: 1" in invoke("status").stdout
    assert retrieval.search(root, "refund", limit=1)[0].path.name == "garden.txt"
    assert "1 indexed" in invoke("index").stdout
    assert point_count(root, collection) == 2
    assert retrieval.search(root, "refund", limit=1)[0].path.name == "expenses.txt"

    (docs / "expenses.txt").write_text("Garden notes replace the old policy.")
    assert invoke("reindex").exit_code == 0
    assert retrieval.search(root, "refund", limit=1)[0].path.name == "garden.txt"
    assert invoke("extract").exit_code == 0
    assert "1 indexed" in invoke("index").stdout
    assert point_count(root, collection) == 2
    assert all("receipts" not in hit.text for hit in retrieval.search(root, "refund"))

    (docs / "expenses.txt").unlink()
    assert invoke("reindex").exit_code == 0
    assert invoke("index").exit_code == 0
    assert point_count(root, collection) == 1
    assert invoke("remove", docs, answer="y\n").exit_code == 0
    assert point_count(root, collection) == 0
    assert (docs / "garden.txt").is_file()


def test_filters_can_find_a_match_beyond_the_first_vector_page(localai):
    root, docs, invoke = localai
    (docs / "expenses.txt").write_text("\n\n".join(f"Refund policy {number}" for number in range(40)))
    (docs / "garden.md").write_text("Water the basil.")
    for command in (("add", docs), ("extract",), ("index",)):
        result = invoke(*command)
        assert result.exit_code == 0, result.output

    hits = retrieval.search(root, "refund", file_type="md", limit=1)
    assert [hit.path.name for hit in hits] == ["garden.md"]


def test_model_switch_rebuilds_and_records_pinned_version(localai):
    root, docs, invoke = localai
    (docs / "expenses.txt").write_text("Submit receipts for a refund.")
    assert invoke("add", docs).exit_code == 0
    assert invoke("extract").exit_code == 0
    assert invoke("index").exit_code == 0
    old_collection = settings_for(root).collection

    revision = "a" * 40
    (root / "config.yaml").write_text(f'embedding_model: fixture/other\nembedding_revision: "{revision}"\n')
    assert "Indexed files: 0" in invoke("status").stdout
    assert retrieval.search(root, "refund") == []
    assert "1 indexed" in invoke("index").stdout
    collection = settings_for(root).collection
    assert collection != old_collection
    assert point_count(root, old_collection) == 0
    assert point_count(root, collection) == 1
    with workspace.connect(root) as connection:
        batch = connection.execute("SELECT model, model_revision FROM vector_batches").fetchone()
        assert tuple(batch) == ("fixture/other", revision)

    with indexing.open_vectors(root) as client:
        client.delete_collection(collection)
    assert "1 indexed" in invoke("index").stdout
    assert point_count(root, collection) == 1


def test_upgrade_excludes_previously_queued_and_indexed_dependency_files(localai, monkeypatch):
    root, docs, invoke = localai
    dependency = docs / "nested" / "node_modules" / "package"
    dependency.mkdir(parents=True)
    (dependency / "README.md").write_text("Dependency notes about refund receipts.")
    (docs / "garden.txt").write_text("Water the basil.")
    with monkeypatch.context() as patch:
        patch.setattr(scanner, "NODE_MODULE_DIRECTORIES", ())
        assert invoke("add", docs).exit_code == 0
        assert invoke("extract").exit_code == 0
        assert invoke("index").exit_code == 0
        (dependency / "queued.txt").write_text("Previously queued dependency notes.")
        assert invoke("reindex").exit_code == 0
    with workspace.connect(root) as connection:
        connection.execute("PRAGMA user_version = 4")

    assert "0 extracted, 0 removed, 0 failed" in invoke("extract").stdout
    assert [hit.path.name for hit in retrieval.search(root, "refund")] == ["garden.txt"]
    assert "1 discovered, 0 new" in invoke("reindex").stdout
    assert invoke("index").exit_code == 0
    assert point_count(root, settings_for(root).collection) == 1
    assert (dependency / "README.md").is_file()
    assert (dependency / "queued.txt").is_file()
