import pytest

from localai import server, workspace


def test_shared_backend_uses_only_configured_document_mounts(tmp_path):
    root = tmp_path.resolve() / "workspace"
    documents = root.with_name("documents")
    mounted = documents / "travel"
    mounted.mkdir(parents=True)
    outside = documents.with_name("outside")
    outside.mkdir()
    source = mounted / "deadline.txt"
    source.write_text("Deadline is 14 days.\n")
    (outside / "private.txt").write_text("Private document.\n")
    workspace.initialize(root)
    engine = server.Engine(root, documents)

    status = engine.call({"action": "status"})
    assert status["mountedFolders"] == [
        {"name": "documents", "path": str(documents)}, {"name": "travel", "path": str(mounted)},
    ]
    with pytest.raises(workspace.WorkspaceError, match="mounted document folders"):
        engine.call({"action": "register", "path": str(outside)})
    reply = engine.call({"action": "register", "path": str(mounted)})
    assert reply["status"]["folders"] == [{"name": "travel", "path": str(mounted)}]
    assert engine.call({"action": "source", "path": str(source)}) == {"path": str(source)}
    with pytest.raises(workspace.WorkspaceError, match="registered folder"):
        engine.call({"action": "source", "path": str(outside / "private.txt")})

    workspace.register_folder(root, outside)
    with pytest.raises(workspace.WorkspaceError, match="outside the current document mount"):
        engine.call({"action": "source", "path": str(outside / "private.txt")})
    with pytest.raises(workspace.WorkspaceError, match="outside the current document mount"):
        engine.call({"action": "index"})


def test_shared_backend_can_cancel_an_answer_before_it_starts(tmp_path):
    engine = server.Engine(tmp_path / "workspace", tmp_path / "documents")
    request_id = "ec0a11a1-7700-425a-a47b-a83a1b00f890"
    assert engine.call({"action": "stop", "id": request_id}) == {"cancelled": True}
    assert engine.call({"action": "ask", "id": request_id, "question": "What is in the file?"}) == {"cancelled": True}
