from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings, get_settings
from app.ingestion.chunker import ParsedBlock
from app.ingestion.ocr import get_ocr_adapter

logger = logging.getLogger(__name__)


@dataclass
class ParsedDocument:
    blocks: list[ParsedBlock]
    page_count: int | None
    ocr_used: bool
    parser_name: str


def _parse_text_or_markdown(path: Path, is_markdown: bool) -> ParsedDocument:
    raw = path.read_text(encoding="utf-8", errors="replace")
    blocks: list[ParsedBlock] = []
    heading: str | None = None
    buf: list[str] = []

    def flush(btype: str = "text") -> None:
        nonlocal buf
        text = "\n".join(buf).strip()
        if text:
            blocks.append(ParsedBlock(text=text, page_number=1, section_heading=heading, block_type=btype))
        buf = []

    for line in raw.splitlines():
        stripped = line.strip()
        if is_markdown and re.match(r"^#{1,6}\s+", stripped):
            flush()
            heading = re.sub(r"^#{1,6}\s+", "", stripped).strip()
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            if buf and not all(l.strip().startswith("|") for l in buf):
                flush()
            buf.append(line)
            continue
        if not stripped:
            btype = "table" if buf and all(l.strip().startswith("|") for l in buf) else "text"
            flush(btype)
            continue
        if buf and all(l.strip().startswith("|") for l in buf):
            flush("table")
        buf.append(line)

    btype = "table" if buf and all(l.strip().startswith("|") for l in buf) else "text"
    flush(btype)
    return ParsedDocument(blocks=blocks, page_count=1, ocr_used=False, parser_name="text_markdown")


def _extract_pdf_text_per_page(path: Path) -> tuple[list[str], int]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = [(p.extract_text() or "").strip() for p in reader.pages]
    return pages, len(pages)


OCR_RENDER_SCALE = 2.0


def _ocr_pdf_pages_with_adapter(path: Path, page_indices: list[int], settings: Settings) -> dict[int, tuple[str, dict]]:
    """Render specified PDF pages to PNG in D:\\rag\\storage\\tmp and run local OCR adapter,
    preserving bounding boxes, confidences, image dimensions, and page rotation."""
    import pypdfium2 as pdfium

    adapter = get_ocr_adapter(settings)
    tmp_root = Path(settings.temp_work_dir)
    tmp_root.mkdir(parents=True, exist_ok=True)
    extracted: dict[int, tuple[str, dict]] = {}

    pdf = pdfium.PdfDocument(str(path))
    try:
        with tempfile.TemporaryDirectory(dir=str(tmp_root)) as td:
            for idx in page_indices:
                page = pdf[idx]
                page_rotation = int(page.get_rotation() or 0) % 360
                bitmap = page.render(scale=OCR_RENDER_SCALE)
                pil_img = bitmap.to_pil()
                img_path = Path(td) / f"page_{idx + 1}.png"
                pil_img.save(img_path)
                page_res = adapter.extract_regions_from_image(img_path)
                meta = page_res.to_ocr_meta(
                    page_number=idx + 1,
                    render_scale=OCR_RENDER_SCALE,
                    page_rotation=page_rotation,
                )
                extracted[idx] = (page_res.text.strip(), meta)
                logger.info(
                    "Local OCR (%s) extracted %d chars / %d regions (rot=%d°, img=%dx%d) from %s page %d",
                    adapter.name,
                    len(extracted[idx][0]),
                    len(page_res.regions),
                    page_rotation,
                    page_res.image_width,
                    page_res.image_height,
                    path.name,
                    idx + 1,
                )
    finally:
        pdf.close()
    return extracted


def _parse_with_docling(path: Path, *, do_ocr: bool, settings: Settings) -> ParsedDocument | None:
    """Use Docling with remote services & external plugins strictly disabled."""
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pdf_opts = PdfPipelineOptions(
            do_ocr=do_ocr,
            do_table_structure=True,
            enable_remote_services=False,
        )
        artifacts = Path(settings.docling_models_dir)
        if artifacts.exists() and any(artifacts.iterdir()):
            pdf_opts.artifacts_path = artifacts

        converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_opts)}
        )
        result = converter.convert(str(path))
        doc = result.document

        blocks: list[ParsedBlock] = []
        current_heading: str | None = None
        max_page = 0

        for item, _level in doc.iterate_items():
            page_no: int | None = None
            prov = getattr(item, "prov", None)
            if prov:
                page_no = getattr(prov[0], "page_no", None)
                if isinstance(page_no, int) and page_no > max_page:
                    max_page = page_no

            label = str(getattr(item, "label", "")).lower()
            text = ""
            btype = "text"

            if "table" in label and hasattr(item, "export_to_markdown"):
                try:
                    text = item.export_to_markdown(doc=doc).strip()
                    btype = "table"
                except Exception:
                    text = str(getattr(item, "text", "") or "").strip()
            else:
                text = str(getattr(item, "text", "") or "").strip()

            if not text:
                continue

            if "section_header" in label or "title" in label:
                current_heading = text[:200]
                continue
            if "list_item" in label:
                btype = "list"

            blocks.append(
                ParsedBlock(
                    text=text,
                    page_number=page_no or 1,
                    section_heading=current_heading,
                    block_type=btype,
                )
            )

        if not blocks:
            md = doc.export_to_markdown().strip()
            if md:
                blocks.append(ParsedBlock(text=md, page_number=1, section_heading=None, block_type="text"))

        return ParsedDocument(
            blocks=blocks,
            page_count=max_page or len(getattr(doc, "pages", {}) or {}) or 1,
            ocr_used=do_ocr,
            parser_name="docling",
        )
    except Exception as exc:
        logger.warning("Docling parse failed for %s (do_ocr=%s): %s", path.name, do_ocr, exc)
        return None


def parse_document(path: Path, mime_type: str, settings: Settings | None = None) -> ParsedDocument:
    """Parse PDF (digital or scanned), DOCX, PPTX, TXT, or Markdown 100% locally."""
    cfg = settings or get_settings()
    ext = path.suffix.lower()

    if ext in {".txt", ".md"}:
        return _parse_text_or_markdown(path, is_markdown=(ext == ".md"))

    if ext in {".docx", ".pptx"}:
        parsed = _parse_with_docling(path, do_ocr=False, settings=cfg)
        if parsed is None or not parsed.blocks:
            raise RuntimeError(f"Docling failed to extract content from {path.name}.")
        return parsed

    if ext == ".pdf":
        # Fast digital text density check so we NEVER apply OCR unnecessarily to digital PDFs
        page_texts, page_count = _extract_pdf_text_per_page(path)
        scanned_indices = [i for i, txt in enumerate(page_texts) if len(txt) < cfg.ocr_min_chars_per_page]
        needs_ocr = len(scanned_indices) > 0

        if not needs_ocr:
            # Prefer Docling for structure/table extraction on digital PDFs (with OCR off!)
            parsed = _parse_with_docling(path, do_ocr=False, settings=cfg)
            if parsed is not None and parsed.blocks:
                docling_pages = {b.page_number for b in parsed.blocks if b.page_number}
                non_empty_pypdf_pages = {i + 1 for i, t in enumerate(page_texts) if t}
                # Guard against layout models merging distinct PDF pages into a single item
                if len(docling_pages) >= len(non_empty_pypdf_pages):
                    parsed.page_count = page_count or parsed.page_count
                    return parsed
                logger.info(
                    "Docling collapsed pages %s -> %s for %s; using page-exact pypdf text + Docling tables.",
                    sorted(non_empty_pypdf_pages),
                    sorted(docling_pages),
                    path.name,
                )
                tables = [b for b in parsed.blocks if b.block_type == "table"]
                blocks = [
                    ParsedBlock(text=txt, page_number=i + 1, section_heading=None, block_type="text")
                    for i, txt in enumerate(page_texts)
                    if txt
                ] + tables
                blocks.sort(key=lambda b: b.page_number or 0)
                return ParsedDocument(
                    blocks=blocks,
                    page_count=page_count,
                    ocr_used=False,
                    parser_name="pypdf+docling_tables",
                )
            # Reliable local pypdf fallback preserving exact page numbers
            blocks = [
                ParsedBlock(text=txt, page_number=i + 1, section_heading=None, block_type="text")
                for i, txt in enumerate(page_texts)
                if txt
            ]
            return ParsedDocument(blocks=blocks, page_count=page_count, ocr_used=False, parser_name="pypdf")

        # Scanned or mixed PDF: run local OCR ONLY on pages lacking extractable text
        logger.info(
            "PDF %s has %d/%d low-text page(s); invoking local OCR (%s).",
            path.name,
            len(scanned_indices),
            page_count,
            cfg.ocr_engine,
        )
        ocr_results = _ocr_pdf_pages_with_adapter(path, scanned_indices, cfg)
        blocks = []
        for i, digital_txt in enumerate(page_texts):
            if i in ocr_results:
                ocr_txt, ocr_meta = ocr_results[i]
                if ocr_txt:
                    blocks.append(
                        ParsedBlock(
                            text=ocr_txt,
                            page_number=i + 1,
                            section_heading=None,
                            block_type="text",
                            ocr_meta=ocr_meta,
                        )
                    )
            elif digital_txt:
                blocks.append(
                    ParsedBlock(
                        text=digital_txt,
                        page_number=i + 1,
                        section_heading=None,
                        block_type="text",
                        ocr_meta=None,
                    )
                )
        if not blocks:
            raise RuntimeError(f"No readable text extracted from scanned PDF {path.name} after local OCR.")
        return ParsedDocument(blocks=blocks, page_count=page_count, ocr_used=True, parser_name=f"pypdf+{cfg.ocr_engine}")

    raise ValueError(f"Unsupported file extension for parsing: {ext}")
