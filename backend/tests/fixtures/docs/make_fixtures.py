"""Write the sample files for the extraction tests (task 1.5). All content is fictional.

The files are committed; run this only to change them, then refresh the snapshots:

    cd backend
    uv run python tests/fixtures/docs/make_fixtures.py
    UPDATE_SNAPSHOTS=1 uv run pytest tests/unit/test_extractors.py
"""

from __future__ import annotations

from pathlib import Path

from docx import Document as DocxDocument
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = Path(__file__).parent

TABLE = [
    ["Expense type", "Limit (EUR)", "Approval"],
    ["Hotel per night", "140", "Manager"],
    ["Dinner", "45", "None"],
    ["Taxi per day", "60", "Manager"],
]


def make_table_pdf(path: Path) -> None:
    """A text PDF with headings, paragraphs and one table."""
    styles = getSampleStyleSheet()
    table = Table(TABLE)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story = [
        Paragraph("Travel Policy", styles["Title"]),
        Paragraph("1. Booking travel", styles["Heading2"]),
        Paragraph(
            "Employees book trips through the travel desk at least ten days before departure. "
            "Economy class is the default for flights shorter than six hours.",
            styles["BodyText"],
        ),
        Paragraph("2. Expense limits", styles["Heading2"]),
        Paragraph("The limits below apply in every country.", styles["BodyText"]),
        Spacer(1, 8),
        table,
    ]
    SimpleDocTemplate(str(path), pagesize=A4, title="Travel Policy").build(story)


def text_image(lines: list[str], size: tuple[int, int] = (1240, 600)) -> Image.Image:
    """White image with black text lines, large enough for OCR."""
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=36)
    for row, line in enumerate(lines):
        draw.text((60, 60 + row * 70), line, fill="black", font=font)
    return image


def make_scanned_pdf(path: Path) -> None:
    """An image-only PDF (no text layer), so the text needs OCR."""
    text_image(
        [
            "Visitor Policy",
            "Visitors sign in at the reception desk.",
            "A host employee stays with the visitor",
            "for the whole visit.",
        ],
        size=(1240, 1754),
    ).save(path, resolution=150)


def make_png(path: Path) -> None:
    """A picture of text (a notice board photo, for example)."""
    text_image(["Parking Notice", "The north car park is closed", "on Friday for repairs."]).save(
        path
    )


def make_docx(path: Path) -> None:
    """A Word file with a title, headings, paragraphs, a list and a table."""
    document = DocxDocument()
    document.add_heading("Leave Policy", level=0)
    document.add_heading("Annual leave", level=1)
    document.add_paragraph("Full-time employees get 25 days of annual leave per year.")
    document.add_heading("Carrying over", level=2)
    document.add_paragraph("Up to five unused days move to the next year.")
    document.add_paragraph("Ask your manager first.", style="List Bullet")
    document.add_paragraph("Use them before the end of March.", style="List Bullet")
    document.add_heading("Sick leave", level=1)
    document.add_paragraph("Tell your manager before 10:00 on the first day.")
    table = document.add_table(rows=len(TABLE), cols=len(TABLE[0]))
    for r, row in enumerate(TABLE):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(path))


def make_pptx(path: Path) -> None:
    """Two slides with titles and bullet points."""
    deck = Presentation()
    for title, bullets in [
        ("Quarterly Update", ["Revenue grew in every region", "Two new offices opened"]),
        ("Next Steps", ["Hire three support engineers", "Launch the partner portal"]),
    ]:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        body = slide.placeholders[1].text_frame
        body.text = bullets[0]
        for bullet in bullets[1:]:
            body.add_paragraph().text = bullet
    deck.slide_width, deck.slide_height = Inches(10), Inches(7.5)
    deck.save(str(path))


def make_xlsx(path: Path) -> None:
    """One sheet with a header row and three data rows."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Expense limits"
    for row in TABLE:
        sheet.append(row)
    book.save(path)


HTML = """<!doctype html>
<html><head><title>IT Help</title></head>
<body>
<h1>IT Help</h1>
<p>Most problems are solved by restarting the laptop.</p>
<h2>Passwords</h2>
<p>Passwords expire every 90 days.</p>
<ul><li>Use at least 14 characters.</li><li>Never share your password.</li></ul>
<table>
<tr><th>Service</th><th>Hours</th></tr>
<tr><td>Help desk</td><td>08:00-18:00</td></tr>
<tr><td>On-call</td><td>Always</td></tr>
</table>
</body></html>
"""

MARKDOWN = """# Onboarding

Welcome to the team. This page lists your first steps.

## First day

- Collect your laptop from IT.
- Meet your buddy.

## Tools

Install the command-line tools:

```
setup-tools --all
```
"""


def main() -> None:
    """Write every fixture file next to this script."""
    make_table_pdf(HERE / "table.pdf")
    make_scanned_pdf(HERE / "scanned.pdf")
    make_png(HERE / "notice.png")
    make_docx(HERE / "headings.docx")
    make_pptx(HERE / "slides.pptx")
    make_xlsx(HERE / "sheet.xlsx")
    (HERE / "page.html").write_text(HTML, encoding="utf-8")
    (HERE / "notes.md").write_text(MARKDOWN, encoding="utf-8")
    for path in sorted(HERE.iterdir()):
        if path.is_file() and path.suffix != ".py":
            print(f"{path.name}: {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
