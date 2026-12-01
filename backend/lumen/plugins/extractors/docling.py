"""Docling extractor: PDF (with OCR for pages without text), Office, HTML, Markdown,
CSV, images and email, as blocks (DESIGN §8.3).

Only the formats below are enabled, so Docling's audio and video pipelines never
run (02 §3.1). Docling is imported on first use: it loads large libraries.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lumen.plugins.registry import ExtractionError, register_extractor
from lumen.plugins.types import Block, Extractor

if TYPE_CHECKING:
    from docling.document_converter import DocumentConverter
    from docling_core.types.doc.document import DoclingDocument

# DESIGN §8.3: a file that takes longer goes to the plain fallback.
# Docling checks it between pages of PDFs and images; other formats are fast.
TIME_LIMIT_SECONDS: float = 120

# MIME type -> Docling input format.
MIME_FORMATS = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/html": "html",
    "application/xhtml+xml": "html",
    "text/markdown": "md",
    "text/x-markdown": "md",
    "text/csv": "csv",
    "image/png": "image",
    "image/jpeg": "image",
    "message/rfc822": "email",
}

# Docling labels that are layout noise, not content.
SKIPPED_LABELS = {"page_header", "page_footer", "picture", "chart", "document_index"}


@lru_cache(maxsize=2)
def converter(num_threads: int, artifacts: str | None = None) -> DocumentConverter:
    """A Docling converter for the enabled formats (built once: it loads models).
    `artifacts` is the folder `lumen init` downloaded Docling's models into, if any."""
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import (
        DocumentConverter,
        ImageFormatOption,
        PdfFormatOption,
    )

    options = PdfPipelineOptions(
        do_ocr=True,  # only areas without a text layer are OCR'd
        ocr_options=RapidOcrOptions(backend="onnxruntime"),
        do_table_structure=True,
        document_timeout=TIME_LIMIT_SECONDS,
        accelerator_options=AcceleratorOptions(
            num_threads=num_threads, device=AcceleratorDevice.CPU
        ),
        enable_remote_services=False,
        allow_external_plugins=False,
        artifacts_path=artifacts,
    )
    return DocumentConverter(
        allowed_formats=[InputFormat(value) for value in sorted(set(MIME_FORMATS.values()))],
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=options),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
        },
    )


def _page(item: Any) -> int | None:
    provenance = getattr(item, "prov", None)
    return provenance[0].page_no if provenance else None


def to_blocks(document: DoclingDocument) -> list[Block]:
    """Docling's document items as blocks; consecutive list items become one list block."""
    from docling_core.types.doc.items.table.table import TableItem
    from docling_core.types.doc.items.text import TextItem

    blocks: list[Block] = []
    list_lines: list[str] = []
    list_page: int | None = None

    def flush_list() -> None:
        nonlocal list_page
        if list_lines:
            blocks.append(Block(type="list", text="\n".join(list_lines), page=list_page))
            list_lines.clear()
            list_page = None

    for item, _depth in document.iterate_items():
        label = str(getattr(item, "label", ""))
        if label == "list_item" and isinstance(item, TextItem):
            if text := item.text.strip():
                list_page = list_page if list_lines else _page(item)
                list_lines.append(f"- {text}")
            continue
        flush_list()
        if label in SKIPPED_LABELS:
            continue
        if isinstance(item, TableItem):
            block = Block(type="table", text=item.export_to_markdown(doc=document))
        elif not isinstance(item, TextItem):
            continue
        elif label == "title":
            block = Block(type="heading", text=item.text, level=1)
        elif label == "section_header":
            # Docling numbers section headings from 1 below the title; keep the title on top.
            block = Block(type="heading", text=item.text, level=getattr(item, "level", 1) + 1)
        elif label == "code":
            block = Block(type="code", text=item.text)
        else:
            block = Block(type="paragraph", text=item.text)
        if text := block.text.strip():
            blocks.append(Block(type=block.type, text=text, level=block.level, page=_page(item)))
    flush_list()
    return blocks


@register_extractor("docling")
class DoclingExtractor(Extractor):
    """The main extractor (DESIGN §8.3)."""

    def can_handle(self, mime: str) -> bool:
        """True for the formats in MIME_FORMATS."""
        return mime in MIME_FORMATS

    def extract(self, path: Path) -> list[Block]:
        """The file as blocks; raises ExtractionError if Docling doesn't finish cleanly."""
        from docling.datamodel.base_models import ConversionStatus

        models = self.settings.models.cache_path / "docling"
        artifacts = str(models) if models.is_dir() and any(models.iterdir()) else None
        result = converter(self.settings.models.cpu_threads, artifacts).convert(
            path, raises_on_error=False
        )
        if result.status != ConversionStatus.SUCCESS:
            raise ExtractionError(
                f"Docling did not finish (status {result.status.value}; "
                f"time limit {TIME_LIMIT_SECONDS:g} s)"
            )
        blocks = to_blocks(result.document)
        if not blocks:
            raise ExtractionError("Docling found no text")
        return blocks
