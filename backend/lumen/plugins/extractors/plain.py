"""Plain fallback extractor (DESIGN §8.3): used when Docling fails or is too slow.

PDF text layer (pypdfium2), Word (python-docx), PowerPoint (python-pptx),
Excel (openpyxl), plain text, Markdown, CSV and HTML. No OCR: scanned pages
have no text here, which raises ExtractionError so the document is marked failed.
The reader is chosen by the file's extension.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Callable, Iterable
from html.parser import HTMLParser
from pathlib import Path

from lumen.plugins.registry import ExtractionError, register_extractor
from lumen.plugins.types import Block, BlockType, Extractor

MIMES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "text/csv",
    "text/html",
    "application/xhtml+xml",
}


def markdown_table(rows: list[list[str]]) -> str:
    """Rows (the first is the header) as a Markdown table."""
    cleaned = [[" ".join(cell.split()).replace("|", "\\|") for cell in row] for row in rows]
    width = max(len(row) for row in cleaned)
    padded = [row + [""] * (width - len(row)) for row in cleaned]
    lines = ["| " + " | ".join(row) + " |" for row in padded]
    return "\n".join([lines[0], "| " + " | ".join(["---"] * width) + " |", *lines[1:]])


def paragraphs(text: str, page: int | None = None) -> list[Block]:
    """Text split on blank lines; line breaks inside a paragraph become spaces."""
    parts = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    return [Block(type="paragraph", text=" ".join(p.split()), page=page) for p in parts]


def read_text(path: Path) -> str:
    """A text file as UTF-8 (a byte-order mark is dropped; bad bytes become U+FFFD)."""
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _list_block(lines: list[str], page: int | None = None) -> Block:
    return Block(type="list", text="\n".join(f"- {line}" for line in lines), page=page)


def read_pdf(path: Path) -> list[Block]:
    """The PDF's text layer, page by page."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    try:
        blocks = []
        for number, page in enumerate(pdf, start=1):
            text = page.get_textpage().get_text_bounded()
            blocks += paragraphs(text, page=number)
        return blocks
    finally:
        pdf.close()


def read_docx(path: Path) -> list[Block]:
    """Headings (by style), paragraphs, bulleted lists and tables, in order."""
    from docx import Document
    from docx.table import Table

    blocks: list[Block] = []
    items: list[str] = []
    for part in Document(str(path)).iter_inner_content():
        if isinstance(part, Table):
            if items:
                blocks.append(_list_block(items))
                items = []
            rows = [[cell.text for cell in row.cells] for row in part.rows]
            if rows:
                blocks.append(Block(type="table", text=markdown_table(rows)))
            continue
        style = part.style.name if part.style is not None and part.style.name else ""
        if style.startswith("List"):
            items.append(part.text.strip())
            continue
        if items:
            blocks.append(_list_block(items))
            items = []
        if style == "Title":
            blocks.append(Block(type="heading", text=part.text, level=1))
        elif match := re.fullmatch(r"Heading (\d)", style):
            # Same levels as Docling: Title = 1, "Heading 1" = 2, ...
            blocks.append(Block(type="heading", text=part.text, level=int(match.group(1)) + 1))
        else:
            blocks.append(Block(type="paragraph", text=part.text))
    if items:
        blocks.append(_list_block(items))
    return blocks


def read_pptx(path: Path) -> list[Block]:
    """Each slide's title, text boxes (several lines become a list) and tables."""
    from pptx import Presentation

    blocks: list[Block] = []
    for number, slide in enumerate(Presentation(str(path)).slides, start=1):
        title = slide.shapes.title
        for shape in slide.shapes:
            if title is not None and shape.shape_id == title.shape_id:
                blocks.append(
                    Block(type="heading", text=shape.text_frame.text, level=1, page=number)
                )
            elif shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                blocks.append(Block(type="table", text=markdown_table(rows), page=number))
            elif shape.has_text_frame:
                lines = [p.text.strip() for p in shape.text_frame.paragraphs if p.text.strip()]
                if len(lines) > 1:
                    blocks.append(_list_block(lines, page=number))
                elif lines:
                    blocks.append(Block(type="paragraph", text=lines[0], page=number))
    return blocks


def read_xlsx(path: Path) -> list[Block]:
    """Each sheet as a heading and one table (empty rows skipped)."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        blocks = []
        for sheet in book.worksheets:
            rows = [
                ["" if value is None else str(value) for value in row]
                for row in sheet.iter_rows(values_only=True)
                if any(value is not None for value in row)
            ]
            if rows:
                blocks.append(Block(type="heading", text=sheet.title, level=1))
                blocks.append(Block(type="table", text=markdown_table(rows)))
        return blocks
    finally:
        book.close()


def read_csv(path: Path) -> list[Block]:
    """The whole file as one table."""
    rows = [row for row in csv.reader(read_text(path).splitlines()) if any(row)]
    return [Block(type="table", text=markdown_table(rows))] if rows else []


def read_plain_text(path: Path) -> list[Block]:
    """Paragraphs separated by blank lines."""
    return paragraphs(read_text(path))


def read_markdown(path: Path) -> list[Block]:
    """Headings (#), fenced code, lists (-, *, 1.) and paragraphs."""
    blocks: list[Block] = []
    lines = read_text(path).splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        if line.startswith("```"):
            end = next(
                (i for i in range(index + 1, len(lines)) if lines[i].startswith("```")), len(lines)
            )
            blocks.append(Block(type="code", text="\n".join(lines[index + 1 : end])))
            index = end + 1
        elif match := re.match(r"(#{1,6})\s+(.*)", line):
            blocks.append(Block(type="heading", text=match.group(2), level=len(match.group(1))))
            index += 1
        elif re.match(r"\s*([-*]|\d+\.)\s+", line):
            items = []
            while index < len(lines) and (m := re.match(r"\s*(?:[-*]|\d+\.)\s+(.*)", lines[index])):
                items.append(m.group(1).strip())
                index += 1
            blocks.append(_list_block(items))
        elif line.strip():
            text = []
            while (
                index < len(lines)
                and lines[index].strip()
                and not re.match(r"(#{1,6}\s|```|\s*([-*]|\d+\.)\s)", lines[index])
            ):
                text.append(lines[index].strip())
                index += 1
            blocks.append(Block(type="paragraph", text=" ".join(text)))
        else:
            index += 1
    return blocks


class _HtmlText(HTMLParser):
    """Collects visible text, with headings kept as headings."""

    BLOCK_TAGS = {"p", "div", "li", "tr", "br", "section", "article", "table", "ul", "ol"}
    SKIPPED_TAGS = {"script", "style", "head", "noscript", "template"}

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[Block] = []
        self.text: list[str] = []
        self.heading: int | None = None
        self.skipping = 0

    def flush(self) -> None:
        text = " ".join(" ".join(self.text).split())
        if text:
            kind: BlockType = "heading" if self.heading else "paragraph"
            self.blocks.append(Block(type=kind, text=text, level=self.heading))
        self.text = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIPPED_TAGS:
            self.skipping += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.heading = int(tag[1])
        elif tag in self.BLOCK_TAGS:
            self.flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIPPED_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.heading = None
        elif tag in self.BLOCK_TAGS:
            self.flush()

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.text.append(data)


def html_blocks(html: str) -> list[Block]:
    """Visible text of an HTML string: headings and one paragraph per block element."""
    parser = _HtmlText()
    parser.feed(html)
    parser.close()
    parser.flush()
    return parser.blocks


def read_html(path: Path) -> list[Block]:
    """Visible text: headings and one paragraph per block element."""
    return html_blocks(read_text(path))


READERS: dict[str, Callable[[Path], Iterable[Block]]] = {
    ".pdf": read_pdf,
    ".docx": read_docx,
    ".pptx": read_pptx,
    ".xlsx": read_xlsx,
    ".csv": read_csv,
    ".txt": read_plain_text,
    ".md": read_markdown,
    ".markdown": read_markdown,
    ".html": read_html,
    ".htm": read_html,
}


@register_extractor("plain")
class PlainExtractor(Extractor):
    """Fallback extractor: simple libraries, no models, no OCR."""

    is_fallback = True

    def can_handle(self, mime: str) -> bool:
        """True for the formats in MIMES."""
        return mime in MIMES

    def extract(self, path: Path) -> list[Block]:
        """The file as blocks; raises ExtractionError if it has no text."""
        reader = READERS.get(path.suffix.lower())
        if reader is None:
            raise ExtractionError("plain extraction does not read this file type")
        blocks = [block for block in reader(path) if block.text.strip()]
        if not blocks:
            raise ExtractionError("no text found (scanned pages need OCR)")
        return blocks
