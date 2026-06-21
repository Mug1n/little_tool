"""OCR pipeline: PDF → image rendering via PyMuPDF, text extraction via RapidOCR (ONNX)."""

import json
import base64
import logging
from pathlib import Path

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

_engine = None

OCR_DPI = 200
# Cap rendered output so huge scanned pages (some declare a 5000+pt MediaBox at the
# scan's native pixel size) don't blow past Pillow's DecompressionBomb limit
# (~178 MP) and silently fail OCR. 40 MP is ample for text recognition.
OCR_MAX_PIXELS = 40_000_000


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def _ocr_image(image_bytes: bytes) -> str:
    """Run OCR on raw image bytes, return concatenated text."""
    engine = _get_engine()
    result, _ = engine(image_bytes)
    if not result:
        return ""
    # result is list of [bbox, text, confidence]
    lines = [item[1] for item in result if len(item) >= 2]
    return "\n".join(lines)


def _render_page(fitz_doc, page_index: int, dpi: int = OCR_DPI) -> bytes:
    """Render a single PDF page to PNG bytes."""
    page = fitz_doc[page_index]
    scale = dpi / 72
    # Clamp scale so the output stays under OCR_MAX_PIXELS (avoids Pillow's bomb guard
    # on pages with an oversized MediaBox; downscaling also speeds OCR).
    rect = page.rect
    pixels = (rect.width * scale) * (rect.height * scale)
    if pixels > OCR_MAX_PIXELS:
        scale *= (OCR_MAX_PIXELS / pixels) ** 0.5
    mat = fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat)
    return pix.tobytes("png")


def ocr_pdf(filepath: str, cache_dir: Path, doc_id: str) -> list[dict]:
    """OCR all pages of a PDF. Returns list of {page_num, text, char_count}.
    Results are cached to cache_dir/{doc_id}_ocr.json."""
    cache_path = cache_dir / f"{doc_id}_ocr.json"
    if cache_path.exists():
        with open(cache_path, "r", encoding="utf-8") as f:
            cached = json.load(f)
        return [
            {"page_num": int(k), "text": v, "char_count": len(v)}
            for k, v in sorted(cached.items(), key=lambda x: int(x[0]))
        ]

    doc = fitz.open(filepath)
    pages = []
    cache_data = {}
    try:
        for i in range(len(doc)):
            try:
                img_bytes = _render_page(doc, i)
                text = _ocr_image(img_bytes)
            except Exception as e:
                logger.warning("OCR failed on page %d: %s", i + 1, e)
                text = ""
            pages.append({"page_num": i + 1, "text": text, "char_count": len(text)})
            cache_data[str(i + 1)] = text
    finally:
        doc.close()

    cache_dir.mkdir(parents=True, exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, ensure_ascii=False)

    return pages


def ocr_single_page(filepath: str, page_num: int, cache_dir: Path, doc_id: str) -> str:
    """OCR a single page. Reads from cache if available."""
    cache_path = cache_dir / f"{doc_id}_ocr.json"
    if cache_path.exists():
        with open(cache_path, "r", encoding="utf-8") as f:
            cached = json.load(f)
        if str(page_num) in cached:
            return cached[str(page_num)]

    doc = fitz.open(filepath)
    try:
        if page_num < 1 or page_num > len(doc):
            return ""
        img_bytes = _render_page(doc, page_num - 1)
        text = _ocr_image(img_bytes)
    finally:
        doc.close()

    # Update cache
    cache_data = {}
    if cache_path.exists():
        with open(cache_path, "r", encoding="utf-8") as f:
            cache_data = json.load(f)
    cache_data[str(page_num)] = text
    cache_dir.mkdir(parents=True, exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, ensure_ascii=False)

    return text


def render_page_to_base64(filepath: str, page_num: int, dpi: int = OCR_DPI) -> str:
    """Render a single PDF page to a base64 data URL string."""
    doc = fitz.open(filepath)
    try:
        if page_num < 1 or page_num > len(doc):
            return ""
        img_bytes = _render_page(doc, page_num - 1, dpi)
        b64 = base64.b64encode(img_bytes).decode("utf-8")
        return f"data:image/png;base64,{b64}"
    finally:
        doc.close()
