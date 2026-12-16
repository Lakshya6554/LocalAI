import sqlite3

from typer.testing import CliRunner

from localai.cli import app

runner = CliRunner()


def test_init_preserves_settings_and_registrations(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    monkeypatch.setenv("LOCALAI_WORKSPACE", str(root))
    documents = tmp_path / "docs"
    documents.mkdir()

    assert runner.invoke(app, ["init"]).exit_code == 0
    config = root / "config.yaml"
    assert config.read_text() == "# LocalAI workspace settings\nexclusions: []\n"
    assert all((root / name).is_dir() for name in ("qdrant", "models", "cache", "logs"))
    config.write_text("exclusions: ['private/']\n")
    assert runner.invoke(app, ["add", str(documents)]).exit_code == 0

    assert runner.invoke(app, ["init"]).exit_code == 0
    assert config.read_text() == "exclusions: ['private/']\n"
    assert runner.invoke(app, ["list"]).stdout.strip() == str(documents.resolve())


def test_registration_rejects_aliases_and_overlap(tmp_path):
    root = tmp_path / "workspace"
    args = ["--workspace", str(root)]
    parent = tmp_path / "projects"
    child = parent / "project-a"
    child.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(child, target_is_directory=True)
    file = child / "notes.txt"
    file.touch()

    assert runner.invoke(app, [*args, "init"]).exit_code == 0
    assert runner.invoke(app, [*args, "add", str(child)]).exit_code == 0
    for folder, message in (
        (alias, "already registered"),
        (parent, "overlaps"),
        (file, "not a directory"),
        (child / "missing", "No such file"),
        (root / "cache", "outside the LocalAI workspace"),
    ):
        result = runner.invoke(app, [*args, "add", str(folder)])
        assert result.exit_code == 1
        assert message in result.stderr


def test_remove_requires_confirmation_and_preserves_files(tmp_path):
    args = ["--workspace", str(tmp_path / "workspace")]
    documents = tmp_path / "docs"
    projects = tmp_path / "projects"
    documents.mkdir()
    projects.mkdir()
    source = documents / "notes.txt"
    source.write_text("Original content")

    assert runner.invoke(app, [*args, "init"]).exit_code == 0
    assert runner.invoke(app, [*args, "add", str(documents)]).exit_code == 0
    assert runner.invoke(app, [*args, "add", str(projects)]).exit_code == 0
    assert runner.invoke(app, [*args, "remove", str(documents)], input="n\n").exit_code == 1
    assert str(documents.resolve()) in runner.invoke(app, [*args, "list"]).stdout

    assert runner.invoke(app, [*args, "remove", str(documents)], input="y\n").exit_code == 0
    assert runner.invoke(app, [*args, "list"]).stdout.strip() == str(projects.resolve())
    assert source.read_text() == "Original content"

    projects.rmdir()
    assert runner.invoke(app, [*args, "remove", str(projects)], input="y\n").exit_code == 0


def test_commands_report_missing_or_unsupported_workspace(tmp_path):
    root = tmp_path / "workspace"
    args = ["--workspace", str(root)]
    result = runner.invoke(app, [*args, "list"])
    assert result.exit_code == 1
    assert "Run `localai init`" in result.stderr
    assert not root.exists()

    assert runner.invoke(app, [*args, "init"]).exit_code == 0
    with sqlite3.connect(root / "metadata.db") as connection:
        connection.execute("PRAGMA user_version = 99")
    for command in ("init", "list"):
        result = runner.invoke(app, [*args, command])
        assert result.exit_code == 1
        assert "Unsupported workspace schema" in result.stderr
