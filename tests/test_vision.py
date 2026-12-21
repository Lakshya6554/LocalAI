import numpy as np
from PIL import Image
from typer.testing import CliRunner

from localai import answers, desktop, indexing, retrieval, vision, workspace
from localai.cli import app
from test_semantic_search import FixtureEmbedder


def test_enable_visual_search_and_follow_image_lifecycle(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspace"
    docs, other = root.parent / "docs", root.parent / "other"
    workspace.initialize(root)
    for folder in (docs, other):
        folder.mkdir()
        workspace.register_folder(root, folder)
    first, second = docs / "1.png", other / "2.jpg"
    Image.new("RGB", (200, 100), "red").save(first)
    Image.new("RGB", (200, 100), "white").save(second)
    monkeypatch.setattr(indexing, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)

    def describe(root, path):
        with Image.open(path) as image:
            red = image.getpixel((0, 0))[1] == 0
        vector = [1, 0] if red else [0, 1]
        return "a picture", np.array(vector, dtype="<f4").tobytes()

    monkeypatch.setattr(vision, "model_files", lambda *a, **k: {})
    monkeypatch.setattr(vision, "describe", describe)
    monkeypatch.setattr(vision, "query_vector", lambda root, query: np.array([1, 0]))
    assert not desktop.index_workspace(root)
    assert not vision.enabled(root)
    result = CliRunner().invoke(app, ["--workspace", str(root), "setup-vision"])
    assert result.exit_code == 0, result.output
    assert not desktop.index_workspace(root)
    vision.setup(root)
    assert not list(indexing.index_pending(root))

    # The captions are identical. Only the visual embedding can identify the match.
    query = "Show me photos of refund receipts"
    answer = answers.ask(root, query)
    assert [source.path for source in answer.sources.values()] == [first]
    assert answer.sources[1].location == {"section": "AI-generated caption"}
    assert not retrieval.search(root, query, folder=other)
    assert not retrieval.search(root, query, file_type="jpg")
    assert retrieval.search(root, 'describe "2.jpg"')[0].path == second
    moved = first.rename(docs / "renamed.png")
    assert not desktop.index_workspace(root)
    assert retrieval.search(root, query)[0].path == moved

    Image.new("RGB", (200, 100), "white").save(moved)
    assert not desktop.index_workspace(root)
    assert not retrieval.search(root, query)
    moved.unlink()
    assert not desktop.index_workspace(root)
    with workspace.connect(root) as db:
        assert db.execute("SELECT count(*) FROM image_features").fetchone()[0] == 1
    desktop.unregister(root, other)
    with workspace.connect(root) as db:
        assert not db.execute("SELECT 1 FROM image_features").fetchone()
