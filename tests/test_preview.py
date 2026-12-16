import base64
from pathlib import Path

import pytest
from openpyxl import Workbook

from localai import desktop, workspace


FIXTURES = Path(__file__).parent.resolve() / "fixtures" / "mvp"


@pytest.mark.parametrize(("file", "label", "kind"), [
    ("travel/deadline.txt", "line 1", "text"),
    ("travel/portal.md", "line 1", "markdown"),
    ("reference/mileage.pdf", "page 2", "pdf"),
    ("reference/approvals.docx", "section Travel approval, paragraph 2", "word"),
    ("reference/expense-codes.csv", "row 2", "table"),
    ("reference/lodging.xlsx", "sheet Lodging, row 2", "table"),
])
def test_previews_supported_documents_from_saved_citations(tmp_path, file, label, kind):
    root = tmp_path.resolve() / "workspace"
    workspace.initialize(root)
    workspace.register_folder(root, FIXTURES)
    result = desktop.dispatch(root, {"action": "preview", "path": str(FIXTURES / file), "label": label})

    assert result["kind"] == kind
    if kind in {"text", "markdown"}:
        assert result["focus"] == [1, 1]
        assert result["lines"] and result["first"] == 1
    elif kind == "pdf":
        assert result["page"] == result["pages"] == 2
        assert base64.b64decode(result["image"]).startswith(b"\x89PNG\r\n\x1a\n")
    elif kind == "word":
        assert result["blocks"] == [
            {"kind": "heading", "text": "Travel approval", "focus": False},
            {"kind": "paragraph", "text": "International trips require approval from the Acme travel manager.", "focus": True},
        ]
    elif file.endswith(".csv"):
        assert result["focus"] == 2
        assert result["rows"][1] == ["Conference registration", "TR-420"]
    else:
        assert result["sheet"] == "Lodging" and "Lodging" in result["sheets"]
        assert result["rows"][1] == ["Amber Bay", "185"]


def test_workbook_preview_opens_cited_row_switches_sheets_and_keeps_boundaries(tmp_path):
    root = tmp_path.resolve() / "workspace"
    workspace.initialize(root)
    folder = tmp_path.resolve() / "registered"
    folder.mkdir()
    workspace.register_folder(root, folder)
    path = folder / "schedule.xlsx"
    workbook = Workbook()
    workbook.active.title = "Summary"
    workbook.active.append(["Ready"])
    schedule = workbook.create_sheet("Schedule, 2026")
    for number in range(1, 81):
        schedule.append([number, f"Event {number}"])
    workbook.save(path)
    workbook.close()

    request = {"action": "preview", "path": str(path), "coordinates": {"sheet": "Schedule, 2026", "row": 72}}
    cited = desktop.dispatch(root, request)
    assert cited["sheet"] == "Schedule, 2026" and cited["page"] == 2 and cited["has_next"]
    assert cited["first"] == 37 and cited["rows"][-1] == ["72", "Event 72"] and cited["focus"] == 72

    switched = desktop.dispatch(root, {**request, "sheet": "Summary", "page": 1})
    assert switched["rows"] == [["Ready"]] and not switched["has_next"] and switched["focus"] is None

    outside = tmp_path.resolve() / "private.txt"
    outside.write_text("private")
    with pytest.raises(workspace.WorkspaceError, match="no longer available"):
        desktop.dispatch(root, {"action": "preview", "path": str(outside)})
