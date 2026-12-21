import os
import time

from typer.testing import CliRunner

from localai import daemon, jobs, retrieval, workspace
from localai.cli import app
from test_semantic_search import FixtureEmbedder


def test_native_monitor(tmp_path, monkeypatch):
    # Give the detached interpreter a deterministic offline embedding model.
    (tmp_path / "sentence_transformers.py").write_text("""
from pathlib import Path
import time
import numpy as np

class SentenceTransformer:
    is_fast = True
    max_seq_length = 128

    def __init__(self, *args, **kwargs):
        assert kwargs["local_files_only"]
        self.tokenizer = self

    def get_embedding_dimension(self):
        return 3

    def num_special_tokens_to_add(self):
        return 0

    def __call__(self, text, **kwargs):
        return {"offset_mapping": [(0, len(text))]}

    def encode(self, texts, **kwargs):
        if any("pause" in text for text in texts):
            marker = Path(__file__).parent / "encoding"
            marker.touch()
            for _ in range(200):
                if not marker.exists():
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("Search did not finish while encoding")
        return np.array([[1., 0., 0.]] * len(texts))
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path) + os.pathsep + os.getenv("PYTHONPATH", ""))
    root = tmp_path.resolve() / "workspace"
    docs = root.parent / "docs"
    docs.mkdir()

    def run(*args):
        result = CliRunner().invoke(app, ["--workspace", str(root), *args])
        assert result.exit_code == 0, (result.output, result.exception)
        return result.output

    def wait_for(expected, *args):
        for _ in range(80):
            output = run(*args)
            if expected in output:
                return
            time.sleep(0.1)
        raise AssertionError(output)

    run("init")
    run("add", str(docs))
    assert "stopped" in run("daemon", "status")
    try:
        started = run("daemon", "start")
        assert "running" in started
        identity = started.split(" - ")[0]
        assert identity in run("daemon", "start")
        assert identity in run("status")
        time.sleep(0.5)
        path = docs / "a.txt"
        with jobs.worker_lock(root):
            path.write_text("hello")
            wait_for("indexing failed (retrying)", "daemon", "status")
        wait_for("Indexed files: 1", "status")

        monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)

        def check_search(expected_path, text):
            for _ in range(80):
                if "idle" in run("daemon", "status"):
                    hits = retrieval.search(root, "refund")
                    if [(hit.path, hit.text) for hit in hits] == [(expected_path, text)]:
                        return
                time.sleep(0.1)
            raise AssertionError(run("status"))

        check_search(path, "hello")
        path.write_text("draft")
        path.write_text("updated")
        check_search(path, "updated")
        path = path.rename(docs / "b.txt")
        check_search(path, "updated")
        (docs / "nested").mkdir()
        path = path.rename(docs / "nested" / path.name)
        check_search(path, "updated")
        path.unlink()
        wait_for("Discovered files: 0", "status")
        wait_for("idle", "daemon", "status")
        assert not retrieval.search(root, "refund")
        run("daemon", "stop")
        path.write_text("interrupted")
        run("reindex")
        assert jobs.claim(root, lease_seconds=3600) is not None
        other = docs / "offline.txt"
        other.write_text("downtime")
        run("daemon", "start")
        wait_for("Indexed files: 2", "status")
        assert {hit.text for hit in retrieval.search(root, "refund")} == {"interrupted", "downtime"}

        # Hold the background encoder open until a foreground query completes.
        marker = tmp_path / "encoding"
        other.write_text("pause")
        try:
            for _ in range(100):
                if marker.exists():
                    break
                time.sleep(0.1)
            assert marker.exists()
            assert [hit.text for hit in retrieval.search(root, "refund")] == ["interrupted"]
            wait_for(" - indexing", "daemon", "status")
        finally:
            marker.unlink(missing_ok=True)
        wait_for("Indexed files: 2", "status")
        assert {hit.text for hit in retrieval.search(root, "refund")} == {"interrupted", "pause"}
        docs.rename(root.parent / "moved")
        wait_for("degraded", "daemon", "status")
    finally:
        assert "stopped" in run("daemon", "stop")
    assert "stopped" in run("daemon", "stop")

def test_periodic_scan_recovers_without_events(tmp_path, monkeypatch):
    from threading import Event

    root, docs = tmp_path / "workspace", tmp_path / "docs"
    docs.mkdir()
    workspace.initialize(root)
    workspace.register_folder(root, docs)
    handler = daemon.Changes(root)
    worker = daemon.IndexWorker(root, Event())
    monkeypatch.setattr(worker, "load_model", lambda settings: FixtureEmbedder(root, settings))
    monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)

    assert handler.ready()
    worker.schedule(docs, handler)
    worker.reconcile()
    assert not handler.ready()
    (docs / "missed.txt").write_text("missed")
    # Expire the periodic deadline without sending a Watchdog notification.
    handler.next_scan -= daemon.RECONCILE_SECONDS
    assert handler.ready()
    worker.schedule(docs, handler)
    worker.reconcile()
    worker.update_index()
    assert retrieval.search(root, "refund")[0].text == "missed"
