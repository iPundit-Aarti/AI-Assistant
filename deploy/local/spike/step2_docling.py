"""Step 2: parse the three sample files with Docling (layout, tables, RapidOCR).

Run make_samples.py first. Saves the extracted Markdown to work/extracted/ for step 3.

    uv run python step2_docling.py
"""

from __future__ import annotations

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

import common

FILES = ["handbook.pdf", "scanned.pdf", "policies.docx"]


def make_converter() -> DocumentConverter:
    """A converter with table structure and RapidOCR, as DESIGN §8.3 plans."""
    options = PdfPipelineOptions(
        do_ocr=True, do_table_structure=True, ocr_options=RapidOcrOptions()
    )
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


def main() -> None:
    """Convert each sample file and record time, pages, tables and memory."""
    samples = common.WORK_DIR / "samples"
    missing = [f for f in FILES if not (samples / f).exists()]
    if missing:
        raise SystemExit(f"Missing {missing}: run `uv run python make_samples.py` first.")
    out_dir = common.WORK_DIR / "extracted"
    out_dir.mkdir(parents=True, exist_ok=True)

    with common.timer() as load:
        converter = make_converter()
        converter.initialize_pipeline(
            InputFormat.PDF
        )  # loads (and first time downloads) the models
    print(f"Docling models loaded in {load['seconds']} s")

    files = []
    for name in FILES:
        with common.timer() as t:
            result = converter.convert(samples / name)
        document = result.document
        markdown = document.export_to_markdown()
        (out_dir / f"{name}.md").write_text(markdown, encoding="utf-8")
        pages = len(document.pages) or 1
        row = {
            "file": name,
            "seconds": t["seconds"],
            "pages": len(document.pages),
            "seconds_per_page": round(t["seconds"] / pages, 2),
            "tables_found": len(document.tables),
            "characters": len(markdown),
            "status": str(result.status),
        }
        print(row)
        files.append(row)

    common.save_result(
        "step2_docling",
        {
            "model_load_seconds": load["seconds"],
            "files": files,
            "peak_memory_mb": common.peak_memory_mb(),
        },
    )


if __name__ == "__main__":
    main()
