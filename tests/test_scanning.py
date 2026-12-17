import os
import sqlite3
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

from localai import extraction, jobs, references, scanner, workspace
from localai.cli import app
from localai.workspace import WorkspaceError


def link_directory(link: Path, target: Path) -> None:
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def localai(tmp_path):
    root = tmp_path.resolve() / "workspace"

    def invoke(*args, answer=None):
        return CliRunner().invoke(app, ["--workspace", str(root), *map(str, args)], input=answer)

    assert invoke("init").exit_code == 0
    return root, invoke


def test_initial_scan_and_reindex_detect_file_changes(localai):
    root, invoke = localai
    documents = root.parent / "documents"
    nested = documents / "nested"
    nested.mkdir(parents=True)
    changed = documents / "notes.TXT"
    changed.write_text("first")
    moved = nested / "old.md"
    moved.write_text("move me")
    deleted = nested / "obsolete.csv"
    deleted.write_text("a,b")
    initial = invoke("add", documents)
    assert initial.exit_code == 0
    assert "3 discovered, 3 new" in initial.stdout
    assert "3 discovered, 0 new, 0 changed" in invoke("reindex").stdout
    assert "Pending jobs: 3" in invoke("status").stdout

    original = changed.stat()
    changed.write_text("other")
    os.utime(changed, ns=(original.st_atime_ns, original.st_mtime_ns))
    moved.rename(documents / "renamed.md")
    deleted.unlink()
    (nested / "new.pdf").touch()

    result = invoke("reindex")
    assert result.exit_code == 0
    assert "3 discovered, 1 new, 1 changed, 1 moved, 1 removed" in result.stdout
    assert "Discovered files: 3" in invoke("status").stdout
    assert "Pending jobs: 4" in invoke("status").stdout
    with workspace.connect(root) as connection:
        assert connection.execute("SELECT COUNT(*) FROM processing_jobs").fetchone()[0] == 6
        renamed = connection.execute(
            "SELECT revision FROM files WHERE path = 'renamed.md'"
        ).fetchone()
        assert renamed["revision"] == 1
        assert connection.execute(
            "SELECT operation FROM processing_jobs WHERE operation = 'delete'"
        ).fetchone()["operation"] == "delete"
    assert "0 new, 0 changed, 0 moved, 0 removed" in invoke("reindex").stdout
    assert invoke("remove", documents, answer="y\n").exit_code == 0
    assert "Pending jobs: 0" in invoke("status").stdout
    assert changed.read_text() == "other"


def test_scan_respects_exclusions_symlinks_and_workspace(localai, tmp_path):
    root, invoke = localai
    (root / "config.yaml").write_text("exclusions: ['private/', 'nested/*.csv', '*.bak.txt']\n")
    for directory in ("private", "nested", "elsewhere"):
        (tmp_path / directory).mkdir()
    (tmp_path / "private" / "secret.txt").touch()
    (tmp_path / "nested" / "skip.csv").touch()
    (tmp_path / "elsewhere" / "keep.csv").touch()
    for name in ("node_modules", "node_module", "NODE_MODULES"):
        dependency = tmp_path / "nested" / name / "package"
        dependency.mkdir(parents=True, exist_ok=True)
        (dependency / "README.md").write_text("Dependency docs")
    (tmp_path / "irrelevant.bin").touch()
    (tmp_path / "skip.bak.txt").touch()
    (root / "cache" / "internal.txt").touch()
    if os.name != "nt":
        (tmp_path / "alias.txt").symlink_to(tmp_path / "private" / "secret.txt")
        os.mkfifo(tmp_path / "pipe.txt")
    link_directory(tmp_path / "directory-alias", tmp_path / "elsewhere")
    result = invoke("add", tmp_path / "nested" / "node_modules" / "package")
    assert result.exit_code == 1
    assert "node_modules or node_module are excluded" in result.stderr
    assert invoke("add", tmp_path).exit_code == 0
    with workspace.connect(root) as connection:
        rows = connection.execute("SELECT path FROM files").fetchall()
    assert [row["path"] for row in rows] == ["elsewhere/keep.csv"]


def test_partial_scan_preserves_unreadable_subtree(localai, monkeypatch):
    root, invoke = localai
    documents = root.parent / "documents"
    inaccessible = documents / "private"
    inaccessible.mkdir(parents=True)
    (inaccessible / "old.txt").touch()
    assert invoke("add", documents).exit_code == 0
    (documents / "new.txt").touch()
    real_open = scanner.open_child

    @contextmanager
    def open_with_denial(directory, name):
        if name == "private":
            raise PermissionError("permission denied")
        with real_open(directory, name) as child:
            yield child

    with monkeypatch.context() as patch:
        patch.setattr(scanner, "open_child", open_with_denial)
        result = invoke("reindex")
    assert result.exit_code == 1
    assert "1 new, 0 changed, 0 moved, 0 removed" in result.stdout
    state = invoke("status").stdout
    assert "Discovered files: 2" in state
    assert "permission denied" in state

    moved = root.parent / "moved"
    documents.rename(moved)
    link_directory(documents, moved)
    assert invoke("reindex").exit_code == 1
    assert "Discovered files: 2" in invoke("status").stdout


def test_processing_leases_recover_and_failures_can_be_retried(localai, monkeypatch):
    root, invoke = localai
    documents = root.parent / "documents"
    documents.mkdir()
    (documents / "work.txt").touch()
    assert invoke("add", documents).exit_code == 0

    with monkeypatch.context() as patch:
        patch.setattr(jobs.time, "time", lambda: 1000)
        abandoned = jobs.claim(root, lease_seconds=10)
        assert abandoned is not None and abandoned.relative_path == Path("work.txt")
        assert jobs.claim(root) is None

        patch.setattr(jobs.time, "time", lambda: 1011)
        assert "Pending jobs: 1" in invoke("status").stdout
        recovered = jobs.claim(root)
        assert recovered is not None and recovered.id == abandoned.id
        assert recovered.lease_token != abandoned.lease_token
        assert not jobs.finish(root, abandoned)
        assert jobs.finish(root, recovered, error="example processing error")
        assert jobs.claim(root) is None
        assert "example processing error" in invoke("status").stdout

        assert "Failed jobs requeued: 1" in invoke("reindex", "--retry-failed").stdout
        retried = jobs.claim(root)
        assert retried is not None and retried.id == recovered.id
        assert jobs.finish(root, retried)
        assert jobs.claim(root) is None


def test_changed_content_supersedes_an_inflight_job(localai):
    root, invoke = localai
    documents = root.parent / "documents"
    documents.mkdir()
    source = documents / "work.txt"
    source.write_text("first version")
    assert invoke("add", documents).exit_code == 0
    old = jobs.claim(root)
    assert old is not None
    source.write_text("second version")

    assert "1 changed" in invoke("reindex").stdout
    assert not jobs.finish(root, old)
    current = jobs.claim(root)
    assert current is not None
    assert current.file_id == old.file_id
    assert current.revision == old.revision + 1
    assert current.content_hash != old.content_hash
    assert jobs.finish(root, current)


def test_existing_m1_workspace_is_upgraded(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    (root / "config.yaml").write_text(workspace.DEFAULT_CONFIG)
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "notes.txt").touch()
    with sqlite3.connect(root / "metadata.db") as connection:
        connection.execute(
            """
            CREATE TABLE folders (
                id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE,
                registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute("INSERT INTO folders (path) VALUES (?)", (str(folder.resolve()),))
        connection.execute("PRAGMA user_version = 1")
    result = CliRunner().invoke(app, ["--workspace", str(root), "reindex"])
    assert result.exit_code == 0
    assert "1 discovered, 1 new" in result.stdout
    with sqlite3.connect(root / "metadata.db") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == workspace.SCHEMA_VERSION


def test_next_worker_reclaims_a_dead_workers_job_at_once(localai):
    root, run = localai
    docs = root.parent / "docs"
    docs.mkdir()
    (docs / "a.txt").write_text("alpha")
    (docs / "b.txt").write_text("beta")
    assert run("add", docs).exit_code == 0

    with jobs.worker_lock(root):
        assert jobs.claim(root) is not None
        with pytest.raises(WorkspaceError, match="already running"):
            list(extraction.extract_pending(root))
    # The lock is free and the lease is still live, as after a killed worker.
    results = list(extraction.extract_pending(root))

    assert sorted(result.path.name for result in results) == ["a.txt", "b.txt"]
    assert not any(result.error or result.interrupted for result in results)


@pytest.mark.parametrize(("question", "names"), [
    ("What does John's-notes.pdf say?", ("John's-notes.pdf",)),
    ("Summarize report(1).pdf.", ("report(1).pdf",)),
    ("Is budget,final.xlsx current?", ("budget,final.xlsx",)),
    ("Compare a.txt,b.csv and (c.md).", ("a.txt", "b.csv", "c.md")),
    ("Check (see notes.txt), then plan.pdf(page 2)", ("notes.txt", "plan.pdf")),
    ("What is notes.txt's deadline?", ("notes.txt",)),
    ("Open 'my file.pdf' or (report (1).pdf)", ("my file.pdf",)),
])
def test_unquoted_names_keep_their_punctuation(question, names):
    assert references.explicit_names(question) == names
