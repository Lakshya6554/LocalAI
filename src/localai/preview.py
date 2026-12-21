"""Read bounded, structured previews of registered documents for the desktop app."""

import base64
import csv
import io
import json
import math
import os
import re
from itertools import islice
from pathlib import Path
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile

from localai import media, ocr
from localai.file_access import open_regular, open_root
from localai.workspace import WorkspaceError, connect

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_OFFICE_BYTES = 96 * 1024 * 1024
TEXT_LINES = 80
TABLE_ROWS = 36
TABLE_COLUMNS = 24
WORD_BLOCKS = 8
WORD_TABLE_ROWS = 9


def legacy_location(label: str) -> dict:
    """Recover location data from citations saved before structured coordinates."""
    result = {}
    sheet = re.search(r"(?:^|, )sheet (.*?)(?:, row \d+)?$", label)
    if sheet:
        result["sheet"] = sheet[1]
    for name in ("page", "paragraph", "table", "row"):
        match = re.search(rf"(?:^|, ){name} (\d+)(?:,|$)", label)
        if match:
            result[name] = int(match[1])
    lines = re.search(r"(?:^|, )lines? (\d+)(?:–(\d+))?$", label)
    if lines:
        result["line_start"] = int(lines[1])
        result["line_end"] = int(lines[2] or lines[1])
    return result


def validate_archive(source: BinaryIO) -> None:
    with ZipFile(source) as archive:
        if sum(member.file_size for member in archive.infolist()) > MAX_OFFICE_BYTES:
            raise WorkspaceError("This document is too large for the inline preview. Open the original file to view it.")
    source.seek(0)


def pdf_preview(source: BinaryIO, page: int) -> dict:
    import pymupdf

    with pymupdf.open(stream=source.read(), filetype="pdf") as document:
        if document.needs_pass or not document.page_count:
            raise WorkspaceError("This PDF has no accessible pages for preview.")
        page = min(page, document.page_count)
        pdf_page = document.load_page(page - 1)
        width, height = pdf_page.rect.width, pdf_page.rect.height
        if width <= 0 or height <= 0:
            raise WorkspaceError("This PDF page has invalid dimensions.")
        scale = min(2, 840 / width, 1300 / height, math.sqrt(730_000 / (width * height)))
        image = pdf_page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
        return {
            "kind": "pdf", "page": page, "pages": document.page_count, "has_next": page < document.page_count,
            "image": base64.b64encode(image.tobytes("png")).decode("ascii"),
        }


def text_preview(source: BinaryIO, page: int | None, location: dict, markdown: bool) -> dict:
    line = location.get("line_start", 1)
    page = page or (line - 1) // TEXT_LINES + 1
    first = (page - 1) * TEXT_LINES + 1
    with io.TextIOWrapper(source, encoding="utf-8-sig", errors="replace") as handle:
        lines = list(islice(handle, first - 1, first + TEXT_LINES))
    visible = [line.rstrip("\r\n") for line in lines[:TEXT_LINES]]
    return {
        "kind": "markdown" if markdown else "text", "page": page, "has_next": len(lines) > TEXT_LINES,
        "first": first, "lines": [line[:1400] for line in visible],
        "truncated": any(len(line) > 1400 for line in visible),
        "focus": [location.get("line_start"), location.get("line_end", location.get("line_start"))],
    }


def table_preview(rows: list, page: int, first: int, location: dict) -> dict:
    visible = rows[:TABLE_ROWS]
    width = min(TABLE_COLUMNS, max((len(row) for row in visible), default=0))
    values = [["" if value is None else str(value) for value in row[:width]] for row in visible]
    return {
        "kind": "table", "page": page, "first": first, "has_next": len(rows) > TABLE_ROWS,
        "columns": width, "rows": [[value[:220] for value in row] for row in values],
        "focus": location.get("row"),
        "truncated": any(len(row) > width for row in visible) or any(len(value) > 220 for row in values for value in row),
    }


def csv_preview(source: BinaryIO, page: int | None, location: dict) -> dict:
    page = page or (location.get("row", 1) - 1) // TABLE_ROWS + 1
    first = (page - 1) * TABLE_ROWS + 1
    with io.TextIOWrapper(source, encoding="utf-8-sig", newline="") as handle:
        rows = list(islice(csv.reader(handle, strict=True), first - 1, first + TABLE_ROWS))
    return table_preview(rows, page, first, location)


def excel_preview(source: BinaryIO, page: int | None, location: dict, selected: str | None) -> dict:
    from openpyxl import load_workbook

    validate_archive(source)
    workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
    try:
        sheet = selected or location.get("sheet") or workbook.sheetnames[0]
        if sheet not in workbook.sheetnames:
            if selected:
                raise WorkspaceError("This worksheet is no longer available.")
            sheet = workbook.sheetnames[0]
        if location.get("sheet") and sheet != location["sheet"]:
            location = {}
        page = page or (location.get("row", 1) - 1) // TABLE_ROWS + 1
        first = (page - 1) * TABLE_ROWS + 1
        worksheet = workbook[sheet]
        worksheet.reset_dimensions()
        rows = []
        for record in worksheet.iter_rows(
            min_row=first, max_row=first + TABLE_ROWS, max_col=TABLE_COLUMNS + 1, values_only=True
        ):
            row = list(record)
            while row and row[-1] is None:
                row.pop()
            rows.append(row)
        return {**table_preview(rows, page, first, location), "sheet": sheet, "sheets": workbook.sheetnames}
    finally:
        workbook.close()


def word_preview(source: BinaryIO, page: int | None, location: dict) -> dict:
    from docx import Document
    from docx.text.paragraph import Paragraph

    validate_archive(source)
    document = Document(source)

    def items():
        paragraph = table = 0
        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                paragraph += 1
                if item.text.strip():
                    yield item, "paragraph", paragraph
            else:
                table += 1
                yield item, "table", table

    if page is None:
        index = next((index for index, (_, kind, number) in enumerate(items()) if location.get(kind) == number), 0)
        page = index // WORD_BLOCKS + 1
    start = (page - 1) * WORD_BLOCKS
    visible = list(islice(items(), start, start + WORD_BLOCKS + 1))
    blocks = []
    for item, kind, number in visible[:WORD_BLOCKS]:
        focus = location.get(kind) == number
        if kind == "paragraph":
            style = item.style.style_id if item.style else ""
            blocks.append({
                "kind": "heading" if style.startswith(("Heading", "Title")) else "paragraph",
                "text": item.text[:4000], "focus": focus,
            })
        else:
            row = location.get("row", 1) if focus else 1
            first = max(1, min(row - 4, len(item.rows) - WORD_TABLE_ROWS + 1))
            values = [
                [cell.text[:100] for cell in record.cells[:TABLE_COLUMNS]]
                for record in item.rows[first - 1:first - 1 + WORD_TABLE_ROWS]
            ]
            blocks.append({
                "kind": "table", "first": first, "rows": values, "focus": row if focus else None,
                "columns": max((len(value) for value in values), default=0), "truncated": len(item.rows) > WORD_TABLE_ROWS,
            })
    return {"kind": "word", "page": page, "has_next": len(visible) > WORD_BLOCKS, "blocks": blocks}


def media_preview(root: Path, path: Path, page: int | None, location: dict) -> dict:
    page_size = 30
    focus = location.get("segment", 1)
    page = page or (focus - 1) // page_size + 1
    first = (page - 1) * page_size + 1
    with connect(root) as db:
        folders = (Path(row[0]) for row in db.execute("SELECT path FROM folders"))
        folder = next((item for item in folders if path.is_relative_to(item)), None)
        if folder is None:
            raise WorkspaceError("Recording is outside registered folders.")
        if "frame_ms" in location:
            frame = db.execute(
                """SELECT v.thumbnail FROM video_frames v
                   JOIN extracted_blocks e ON e.file_id=v.file_id AND e.ordinal=v.ordinal
                   JOIN files f ON f.id=e.file_id AND f.revision=e.revision
                   JOIN folders ON folders.id=f.folder_id
                   WHERE folders.path=? AND f.path=? AND f.present=1 AND v.timestamp_ms=?""",
                (str(folder), str(path.relative_to(folder)), location["frame_ms"]),
            ).fetchone()
            if frame is None:
                raise WorkspaceError("The cited frame is no longer indexed.")
            return {"kind": "frame", "image": base64.b64encode(frame["thumbnail"]).decode("ascii"),
                    "time": media.timestamp(location["frame_ms"])}
        rows = db.execute(
            """
            SELECT e.ordinal, e.text, e.location FROM extracted_blocks e
            JOIN files f ON f.id=e.file_id AND f.revision=e.revision
            JOIN folders ON folders.id=f.folder_id
            WHERE folders.path=? AND f.path=? AND f.present=1 AND e.ordinal>=?
              AND NOT EXISTS (SELECT 1 FROM video_frames v WHERE v.file_id=e.file_id AND v.ordinal=e.ordinal)
            ORDER BY e.ordinal LIMIT ?
            """, (str(folder), str(path.relative_to(folder)), first, page_size + 1),
        ).fetchall()
    if not rows:
        raise WorkspaceError("No transcript available for this part of the recording.")
    segments = []
    for row in rows[:page_size]:
        point = json.loads(row["location"])
        segments.append({
            "time": media.timestamp(point["timestamp_start"]), "text": row["text"],
            "focus": row["ordinal"] == focus,
        })
    return {"kind": "transcript", "page": page, "has_next": len(rows) > page_size, "segments": segments}


def document_preview(path: Path, page: int | None, sheet: str | None, location: dict) -> dict:
    suffix = path.suffix.lower()
    with open_root(path.parent) as directory, open_regular(directory, path.name) as source:
        if os.fstat(source.fileno()).st_size > MAX_FILE_BYTES:
            raise WorkspaceError("This file is too large for the inline preview. Open the original file to view it.")
        try:
            if suffix in ocr.IMAGE_TYPES:
                image = ocr.read_image(source, suffix, 1600)
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                return {"kind": "image", "image": base64.b64encode(buffer.getvalue()).decode("ascii")}
            if suffix == ".pdf":
                return pdf_preview(source, page or location.get("page", 1))
            if suffix == ".docx":
                return word_preview(source, page, location)
            if suffix == ".csv":
                return csv_preview(source, page, location)
            if suffix == ".xlsx":
                return excel_preview(source, page, location, sheet)
            return text_preview(source, page, location, suffix in {".md", ".markdown"})
        except (BadZipFile, csv.Error, KeyError, ValueError) as error:
            raise WorkspaceError(f"Could not read the preview for {path.name}: {error}") from error
