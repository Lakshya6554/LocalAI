import json
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from openpyxl import Workbook
from typer.testing import CliRunner

from localai import extraction, jobs, workspace
from localai.cli import app


@pytest.fixture
def localai(tmp_path):
    root = tmp_path.resolve() / "workspace"
    documents = tmp_path.resolve() / "docs"
    documents.mkdir()

    def invoke(*args, answer=None):
        return CliRunner().invoke(app, ["--workspace", str(root), *map(str, args)], input=answer)

    assert invoke("init").exit_code == 0
    return root, documents, invoke


def stored_blocks(root):
    with workspace.connect(root) as connection:
        rows = connection.execute(
            """
            SELECT files.path, extracted_blocks.text, extracted_blocks.location
            FROM extracted_blocks JOIN files ON files.id = extracted_blocks.file_id
            ORDER BY files.path, extracted_blocks.ordinal
            """
        ).fetchall()
    return [(row["path"], row["text"], json.loads(row["location"])) for row in rows]


def test_extracts_all_six_formats_with_source_locations(localai):
    root, docs, invoke = localai
    (docs / "notes.TXT").write_text("First paragraph\ncontinues here.\n\nFinal line.\n")
    (docs / "guide.md").write_text(
        "# Setup\n\nUse LocalAI.\n\n~~~md\n# Code example\n~~~\n\nRollback\n--------\n\nUndo changes.\n"
    )
    (docs / "teams.csv").write_text('Project,Lead\nLocalAI,"Jane\nDoe"\nMVP,Max\n')
    with pymupdf.open() as pdf:
        for text in ("First page", "Second page"):
            pdf.new_page().insert_text((72, 72), text)
        pdf.save(docs / "manual.pdf")

    word = Document()
    word.add_heading("Deployment", level=1)
    word.add_paragraph("Use the release checklist.")
    cells = word.add_table(rows=1, cols=2).rows[0].cells
    cells[0].text = "Owner"
    cells[1].text = "Operations"
    word.save(docs / "release.docx")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Q1"
    sheet.append(["Item", "Count"])
    sheet.append([None, None])
    sheet.append(["Books", 12])
    workbook.create_sheet("Q2").append(["Next quarter"])
    workbook.save(docs / "stock.xlsx")
    workbook.close()

    assert invoke("add", docs).exit_code == 0
    result = invoke("extract")
    assert result.exit_code == 0, result.output
    assert "6 extracted, 0 removed, 0 failed" in result.stdout
    blocks = stored_blocks(root)
    assert ("notes.TXT", "First paragraph\ncontinues here.", {"line_start": 1, "line_end": 2}) in blocks
    assert ("guide.md", "# Code example", {"section": "Setup", "line_start": 6, "line_end": 6}) in blocks
    assert ("guide.md", "Rollback", {"section": "Rollback", "line_start": 9, "line_end": 10}) in blocks
    assert ("guide.md", "Undo changes.", {"section": "Rollback", "line_start": 12, "line_end": 12}) in blocks
    assert ("manual.pdf", "First page", {"page": 1}) in blocks
    assert ("manual.pdf", "Second page", {"page": 2}) in blocks
    assert ("release.docx", "Use the release checklist.", {"section": "Deployment", "paragraph": 2}) in blocks
    assert ("release.docx", "Owner | Operations", {"section": "Deployment", "table": 1, "row": 1}) in blocks
    assert ("teams.csv", "Project: LocalAI | Lead: Jane\nDoe", {"row": 2}) in blocks
    assert ("teams.csv", "Project: MVP | Lead: Max", {"row": 3}) in blocks
    assert ("stock.xlsx", "Item: Books | Count: 12", {"sheet": "Q1", "row": 3}) in blocks
    assert ("stock.xlsx", "Next quarter", {"sheet": "Q2", "row": 1}) in blocks
    assert "Extracted files: 6" in invoke("status").stdout
    assert "0 extracted, 0 removed, 0 failed" in invoke("extract").stdout
    assert stored_blocks(root) == blocks


def test_malformed_document_does_not_abort_or_publish_partial_text(localai):
    root, docs, invoke = localai
    bad_batch = docs.parent / "broken"
    bad_batch.mkdir()
    (bad_batch / "bad.csv").write_text('Name,Notes\nTest,visible before failure\nBroken,"unfinished')
    (docs / "good.txt").write_text("Keep processing.")
    assert invoke("add", bad_batch).exit_code == 0
    assert invoke("add", docs).exit_code == 0

    result = invoke("extract")
    assert result.exit_code == 1
    assert "Extraction failed" in result.stderr
    assert "1 extracted, 0 removed, 1 failed" in result.stdout
    assert stored_blocks(root) == [("good.txt", "Keep processing.", {"line_start": 1, "line_end": 1})]
    assert "Failed jobs: 1" in invoke("status").stdout


def test_extract_refreshes_changed_files_and_removes_stale_blocks(localai):
    root, docs, invoke = localai
    note = docs / "notes.txt"
    note.write_text("Original")
    assert invoke("add", docs).exit_code == 0
    assert invoke("extract").exit_code == 0
    assert stored_blocks(root)[0][1] == "Original"

    note.write_text("Changed")
    assert invoke("reindex").exit_code == 0
    assert "Extracted files: 0" in invoke("status").stdout
    assert invoke("extract").exit_code == 0
    assert [text for _, text, _ in stored_blocks(root)] == ["Changed"]

    note.unlink()
    assert invoke("reindex").exit_code == 0
    assert "0 extracted, 1 removed, 0 failed" in invoke("extract").stdout
    assert not stored_blocks(root)

    note.write_text("Recreated")
    assert invoke("reindex").exit_code == 0
    assert invoke("extract").exit_code == 0
    assert invoke("remove", docs, answer="y\n").exit_code == 0
    assert not stored_blocks(root)
    assert note.read_text() == "Recreated"


def test_extract_rejects_source_changed_since_scan(localai):
    root, docs, invoke = localai
    note = docs / "notes.txt"
    note.write_text("Scanned version")
    assert invoke("add", docs).exit_code == 0
    note.write_text("Changed before processing")
    result = invoke("extract")
    assert result.exit_code == 1
    assert "File contents changed after discovery" in result.stderr
    assert not stored_blocks(root)
    assert invoke("reindex").exit_code == 0
    assert invoke("extract").exit_code == 0
    assert [text for _, text, _ in stored_blocks(root)] == ["Changed before processing"]


def test_worker_cannot_publish_a_superseded_lease(localai):
    root, docs, invoke = localai
    note = docs / "notes.txt"
    note.write_text("Scanned version")
    assert invoke("add", docs).exit_code == 0
    old_job = jobs.claim(root)
    assert old_job is not None and old_job.relative_path == Path("notes.txt")

    note.write_text("Replacement")
    assert invoke("reindex").exit_code == 0
    note.write_text("Scanned version")
    assert extraction.extract_job(root, old_job).interrupted
    assert not stored_blocks(root)
    note.write_text("Replacement")
    assert invoke("extract").exit_code == 0
    assert [text for _, text, _ in stored_blocks(root)] == ["Replacement"]
