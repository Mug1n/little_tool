import re
import json
from pathlib import Path
from pypdf import PdfReader


def extract_text_from_pdf(filepath: str) -> list[dict]:
    """Extract text per page from a PDF. Returns list of {page_num, text, char_count}."""
    reader = PdfReader(filepath)
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        # Sanitize: PDF text may contain lone surrogates (e.g. \ud835 from math symbols)
        # which crash UTF-8 / JSON encoding later.
        text = text.encode("utf-8", errors="replace").decode("utf-8")
        pages.append({"page_num": i + 1, "text": text, "char_count": len(text)})
    return pages


def extract_outlines_from_pdf(filepath: str) -> list[dict] | None:
    """Try to extract PDF bookmarks/outlines as structured TOC. Returns None if empty."""
    reader = PdfReader(filepath)
    outlines_raw = reader.outline
    if not outlines_raw:
        return None

    def flatten(outlines, level=0):
        result = []
        for item in outlines:
            if isinstance(item, list):
                result.extend(flatten(item, level + 1))
            else:
                title = getattr(item, "title", str(item)).strip()
                page_num = reader.get_destination_page_number(item) + 1 if hasattr(item, "page") else None
                if title:
                    result.append({"title": title, "page": page_num, "level": level})
        return result

    return flatten(outlines_raw)


def heuristic_toc(pages: list[dict]) -> list[dict]:
    """Heuristic TOC extraction from text lines matching section/chapter patterns."""
    patterns = [
        re.compile(r"^(第[一二三四五六七八九十百千\d]+章)\s*", re.MULTILINE),
        re.compile(r"^(第[一二三四五六七八九十百千\d]+节)\s*", re.MULTILINE),
        re.compile(r"^(\d+(?:\.\d+)*)\s+\S", re.MULTILINE),
        re.compile(r"^([A-Z][A-Za-z\s]+)$", re.MULTILINE),
    ]
    toc = []
    for page in pages:
        text = page["text"]
        for pat in patterns:
            for m in pat.finditer(text):
                title = m.group(1).strip()
                if 2 < len(title) < 100:
                    toc.append({
                        "title": title,
                        "page": page["page_num"],
                        "level": 0 if "章" in title else 1,
                    })
    return _dedup_toc(toc)


def _dedup_toc(toc: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for item in toc:
        key = (item["title"], item["page"])
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _enrich_toc_with_snippets(toc: list[dict], pages: list[dict]) -> list[dict]:
    """Add a text snippet (first ~200 chars) from the starting page of each TOC entry."""
    enriched = []
    for entry in toc:
        page_num = entry.get("page", 1)
        page_text = ""
        for p in pages:
            if p["page_num"] == page_num:
                page_text = p["text"]
                break
        snippet = page_text[:200].replace("\n", " ").strip() if page_text else ""
        # Sanitize: page text may contain surrogates that crash json.dump later
        snippet = snippet.encode("utf-8", errors="replace").decode("utf-8")
        enriched.append({
            **entry,
            "text_snippet": snippet,
        })
    return enriched


def extract_text_with_ocr(filepath: str, cache_dir: Path, doc_id: str) -> list[dict]:
    """Extract text per page, falling back to OCR if pypdf returns all empty.
    Text-layer results are cached to cache_dir/{doc_id}_text.json so repeated
    search/read_pages calls don't re-parse the whole PDF each time. Image-type
    PDFs (no text layer) go through ocr_pdf, which has its own _ocr.json cache."""
    text_cache = cache_dir / f"{doc_id}_text.json"
    if text_cache.exists():
        try:
            with open(text_cache, "r", encoding="utf-8") as f:
                cached = json.load(f)
            return [
                {"page_num": int(k), "text": v, "char_count": len(v)}
                for k, v in sorted(cached.items(), key=lambda x: int(x[0]))
            ]
        except (json.JSONDecodeError, UnicodeDecodeError):
            text_cache.unlink()

    pages = extract_text_from_pdf(filepath)
    total_chars = sum(p["char_count"] for p in pages)
    if total_chars == 0:
        from .ocr import ocr_pdf
        return ocr_pdf(filepath, cache_dir, doc_id)

    cache_dir.mkdir(parents=True, exist_ok=True)
    with open(text_cache, "w", encoding="utf-8") as f:
        json.dump({str(p["page_num"]): p["text"] for p in pages}, f, ensure_ascii=False)
    return pages


def build_toc_map(filepath: str, pages: list[dict], cache_key: str, index_dir: Path) -> dict:
    """Build L0 map (TOC) for a PDF, with 3-level fallback. Caches to index dir."""
    cache_path = index_dir / f"{cache_key}.json"
    if cache_path.exists():
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError):
            cache_path.unlink()

    # Level 1: PDF bookmarks
    toc = extract_outlines_from_pdf(filepath)

    # Level 2: heuristic text patterns
    if not toc:
        toc = heuristic_toc(pages)

    # Enrich TOC entries with text snippets
    toc = _enrich_toc_with_snippets(toc or [], pages)

    pages_meta = [{"num": p["page_num"], "chars": p["char_count"]} for p in pages]
    needs_vl = not toc and all(p["chars"] == 0 for p in pages_meta)

    map_data = {
        "source": filepath,
        "toc": toc,
        "pages": pages_meta,
        "needs_vl": needs_vl,
    }
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(map_data, f, ensure_ascii=False)
    return map_data
