"""Normalize supported documents into text blocks with source locations."""

import csv
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from localai import media, ocr

ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+|$)(.*)$")
SETEXT_HEADING = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")


@dataclass(frozen=True)
class Location:
    page: int | None = None
    timestamp_start: int | None = None
    timestamp_end: int | None = None
    segment: int | None = None
    section: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    paragraph: int | None = None
    table: int | None = None
    sheet: str | None = None
    row: int | None = None


@dataclass(frozen=True)
class TextBlock:
    text: str
    location: Location


def text_sections(path: Path, *, markdown: bool = False) -> Iterator[TextBlock]:
    section = None
    fence = None
    lines: list[str] = []
    start = 0

    def flush() -> Iterator[TextBlock]:
        if lines:
            content = "\n".join(lines).strip()
            if content:
                yield TextBlock(
                    content, Location(section=section, line_start=start, line_end=start + len(lines) - 1)
                )
            lines.clear()

    with path.open(encoding="utf-8-sig") as source:
        for number, line in enumerate(source, start=1):
            line = line.rstrip("\r\n")
            marker = FENCE.match(line) if markdown else None
            if marker and fence is None:
                yield from flush()
                fence = marker[1]
                continue
            if (
                marker and fence and marker[1][0] == fence[0]
                and len(marker[1]) >= len(fence) and not marker[2].strip()
            ):
                yield from flush()
                fence = None
                continue

            heading = ATX_HEADING.match(line) if markdown and fence is None else None
            if heading:
                yield from flush()
                section = re.sub(r"[ \t]+#+[ \t]*$", "", heading[1]).strip() or None
                if section:
                    yield TextBlock(section, Location(section=section, line_start=number, line_end=number))
                continue
            if markdown and fence is None and lines and SETEXT_HEADING.match(line):
                section = " ".join(part.strip() for part in lines)
                yield TextBlock(section, Location(section=section, line_start=start, line_end=number))
                lines.clear()
                continue
            if not line.strip() and fence is None:
                yield from flush()
                continue
            if len(lines) == 64:
                yield from flush()
            if not lines:
                start = number
            lines.append(line)
    yield from flush()


def markdown_sections(path: Path) -> Iterator[TextBlock]:
    yield from text_sections(path, markdown=True)


def image_blocks(path: Path) -> Iterator[TextBlock]:
    text = ocr.image_text(path)
    if text:
        yield TextBlock(text, Location())


def pdf_pages(path: Path) -> Iterator[TextBlock]:
    import pymupdf

    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError("PDF requires a password.")
        for number, page in enumerate(document, start=1):
            text = page.get_text(sort=True).strip()
            if not text and page.get_image_info():
                text = ocr.page_text(page)
            if text:
                yield TextBlock(text, Location(page=number))


def word_blocks(path: Path) -> Iterator[TextBlock]:
    from docx import Document
    from docx.text.paragraph import Paragraph

    section = None
    paragraph = 0
    table = 0
    for item in Document(path).iter_inner_content():
        if isinstance(item, Paragraph):
            paragraph += 1
            text = item.text.strip()
            if text:
                if item.style is not None and re.fullmatch(r"Heading[1-9]", item.style.style_id):
                    section = text
                yield TextBlock(text, Location(section=section, paragraph=paragraph))
        else:
            table += 1
            for number, row in enumerate(item.rows, start=1):
                values = [cell.text.strip() for cell in row.cells]
                if any(values):
                    yield TextBlock(" | ".join(values), Location(section=section, table=table, row=number))


def spreadsheet_rows(
    rows: Iterable[Iterable[object]], *, sheet: str | None = None
) -> Iterator[TextBlock]:
    headers: list[str] | None = None
    for number, row in enumerate(rows, start=1):
        values = ["" if value is None else str(value).strip() for value in row]
        if not any(values):
            continue
        if headers is None:
            headers = values
            text = " | ".join(values)
        else:
            fields = []
            for index, value in enumerate(values):
                if value:
                    header = headers[index] if index < len(headers) else ""
                    label = header or f"Column {index + 1}"
                    fields.append(f"{label}: {value}")
            text = " | ".join(fields)
        yield TextBlock(text, Location(sheet=sheet, row=number))


def csv_rows(path: Path) -> Iterator[TextBlock]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        yield from spreadsheet_rows(csv.reader(source, strict=True))


def excel_rows(path: Path) -> Iterator[TextBlock]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            yield from spreadsheet_rows(sheet.iter_rows(values_only=True), sheet=sheet.title)
    finally:
        workbook.close()


def transcript_blocks(path: Path, *, root: Path, check_lease: Callable[[], None]) -> Iterator[TextBlock]:
    for number, (text, start, end) in enumerate(media.transcribe(root, path, check_lease), 1):
        yield TextBlock(text, Location(timestamp_start=start, timestamp_end=end, segment=number))


# Search filters compare processor identity. Only JPG and JPEG share a format.
IMAGE_PROCESSORS = {kind: partial(image_blocks) for kind in set(ocr.IMAGE_TYPES.values())}

PROCESSORS: dict[str, Callable[..., Iterator[TextBlock]]] = {
    **{suffix: partial(transcript_blocks) for suffix in media.FORMATS},
    **{suffix: IMAGE_PROCESSORS[kind] for suffix, kind in ocr.IMAGE_TYPES.items()},
    ".txt": text_sections,
    ".md": markdown_sections,
    ".markdown": markdown_sections,
    ".pdf": pdf_pages,
    ".docx": word_blocks,
    ".csv": csv_rows,
    ".xlsx": excel_rows,
}
