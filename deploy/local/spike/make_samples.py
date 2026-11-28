"""Generate the three sample files for step 2 from the spike documents.

- handbook.pdf: about 40 pages of text with a table on every other page
- scanned.pdf:  5 pages of handbook.pdf turned into slightly rotated, noisy images
                (no text layer, so Docling must use OCR)
- policies.docx: headings, paragraphs, a bulleted list and a table

The output is deterministic (fixed seed), so every machine parses the same files.

    uv run python make_samples.py
"""

from __future__ import annotations

import random
from pathlib import Path

import pypdfium2 as pdfium
from docx import Document as DocxDocument
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import common

SAMPLES = common.WORK_DIR / "samples"
PAGES = 40


def _table_rows(rng: random.Random, page: int) -> list[list[str]]:
    """A small, realistic-looking data table (alternating two kinds)."""
    if page % 4 == 0:
        header = ["Model", "Flow (m³/h)", "Head (m)", "Pressure class", "Lead time (weeks)"]
        rows = [
            [
                f"HX-{100 + 50 * i}",
                str(rng.randint(20, 400)),
                str(rng.randint(10, 120)),
                rng.choice(["PN16", "PN25", "PN40"]),
                str(rng.randint(4, 14)),
            ]
            for i in range(6)
        ]
    else:
        header = ["Expense type", "Pune (INR)", "Manchester (GBP)", "Austin (USD)", "Approval"]
        items = ["Breakfast", "Lunch", "Dinner", "Hotel / night", "Taxi / day", "Client meal"]
        rows = [
            [
                item,
                str(rng.randint(3, 60) * 100),
                str(rng.randint(10, 180)),
                str(rng.randint(12, 220)),
                rng.choice(["Manager", "Director", "None"]),
            ]
            for item in items
        ]
    return [header, *rows]


def make_handbook(path: Path, docs: list[common.Document]) -> None:
    """A PDF of about 40 pages: one document per page, tables on every other page."""
    styles = getSampleStyleSheet()
    rng = random.Random(4)
    story: list[object] = []
    for page, doc in enumerate(docs[:PAGES]):
        story.append(Paragraph(f"{page + 1}. {doc.title}", styles["Heading2"]))
        for paragraph in doc.text.split("\n"):
            if paragraph.strip():
                story.append(
                    Paragraph(
                        paragraph.replace("&", "&amp;").replace("<", "&lt;"), styles["BodyText"]
                    )
                )
        if page % 2 == 0:
            table = Table(_table_rows(rng, page), repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                        ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ]
                )
            )
            story += [Spacer(1, 8), table]
        story.append(PageBreak())
    SimpleDocTemplate(
        str(path), pagesize=A4, title="Halverstone Employee Handbook (spike sample)"
    ).build(story)


def make_scanned(source: Path, path: Path, pages: int = 5) -> None:
    """Image-only PDF: rendered pages, greyscale, slightly rotated and blurred."""
    rng = random.Random(7)
    pdf = pdfium.PdfDocument(str(source))
    images: list[Image.Image] = []
    for index in range(pages):
        image = pdf[index].render(scale=150 / 72).to_pil().convert("L")
        image = image.rotate(rng.uniform(-1.2, 1.2), expand=True, fillcolor=255)
        image = image.filter(ImageFilter.GaussianBlur(0.6))
        noise = Image.effect_noise(image.size, 18).convert("L")
        images.append(Image.blend(image, noise, 0.08).convert("RGB"))
    images[0].save(path, save_all=True, append_images=images[1:], resolution=150)


def make_docx(path: Path, docs: list[common.Document]) -> None:
    """A Word file with headings, paragraphs, a bulleted list and a table."""
    document = DocxDocument()
    document.add_heading("Halverstone Policies (spike sample)", level=0)
    for doc in docs[PAGES : PAGES + 6]:
        document.add_heading(doc.title, level=1)
        for paragraph in doc.text.split("\n"):
            text = paragraph.strip()
            if text.startswith("- "):
                document.add_paragraph(text[2:], style="List Bullet")
            elif text:
                document.add_paragraph(text)
    rows = _table_rows(random.Random(9), 1)
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(path))


def main() -> None:
    """Write the three sample files to work/samples/."""
    SAMPLES.mkdir(parents=True, exist_ok=True)
    docs = common.load_documents()
    rng = random.Random(1)
    shuffled = docs[:]
    rng.shuffle(shuffled)
    make_handbook(SAMPLES / "handbook.pdf", shuffled)
    make_scanned(SAMPLES / "handbook.pdf", SAMPLES / "scanned.pdf")
    make_docx(SAMPLES / "policies.docx", shuffled)
    for name in ("handbook.pdf", "scanned.pdf", "policies.docx"):
        path = SAMPLES / name
        print(f"Wrote {path.relative_to(common.REPO)} ({path.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
