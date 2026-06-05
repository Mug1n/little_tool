"""Indexer: builds and manages L0/L1/L2 index for PDF documents."""

import json
from pathlib import Path
from .config import get_dirs
from .pdf_utils import extract_text_from_pdf, extract_text_with_ocr


def _load_manifest(group: str) -> dict:
    dirs = get_dirs(group)
    p = dirs["manifest"]
    if p.exists():
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"documents": {}}


def get_map(group: str) -> list[dict]:
    """L0 map: return flat list of all lecture TOCs with doc metadata."""
    manifest = _load_manifest(group)
    dirs = get_dirs(group)
    maps = []
    for doc_id, info in manifest["documents"].items():
        if info["type"] != "lecture":
            continue
        cache_path = dirs["index"] / f"{doc_id}.json"
        if cache_path.exists():
            with open(cache_path, "r", encoding="utf-8") as f:
                toc_data = json.load(f)
        else:
            toc_data = {"toc": [], "pages": []}
        maps.append({
            "doc_id": doc_id,
            "filename": info["filename"],
            "toc": toc_data.get("toc", []),
            "total_pages": len(toc_data.get("pages", [])),
            "needs_vl": toc_data.get("needs_vl", False),
        })
    return maps


def read_pages(doc_id: str, page_start: int, page_end: int | None = None,
               expand: int = 1, group: str = "default") -> str:
    """L1/L2: read full text of specified page range from a document.
    expand: number of adjacent pages to include before/after (L2 adjacency)."""
    manifest = _load_manifest(group)
    if doc_id not in manifest["documents"]:
        return f"[Error: document {doc_id} not found]"
    filepath = manifest["documents"][doc_id]["file_path"]
    if not Path(filepath).exists():
        return f"[Error: PDF file missing for {doc_id}]"
    pages = extract_text_with_ocr(filepath, get_dirs(group)["index"], doc_id)
    total = len(pages)
    if page_end is None:
        page_end = page_start

    # L2 adjacency: expand range by `expand` pages
    start = max(1, page_start - expand)
    end = min(total, page_end + expand)

    lines = [f"--- Document: {manifest['documents'][doc_id]['filename']} "
             f"(Pages {start}-{end}, requested {page_start}-{page_end}) ---"]
    for p in pages:
        if start <= p["page_num"] <= end:
            marker = " ***" if page_start <= p["page_num"] <= page_end else ""
            lines.append(f"\n[Page {p['page_num']}{marker}]\n{p['text']}")
    return "\n".join(lines)


def get_exam_texts(group: str) -> list[dict]:
    """Return full text of all exam documents (loaded into context wholesale)."""
    manifest = _load_manifest(group)
    exams = []
    for doc_id, info in manifest["documents"].items():
        if info["type"] != "exam":
            continue
        filepath = info["file_path"]
        if not Path(filepath).exists():
            continue
        pages = extract_text_with_ocr(filepath, get_dirs(group)["index"], doc_id)
        full_text = "\n\n".join(f"[Page {p['page_num']}]\n{p['text']}" for p in pages)
        exams.append({
            "doc_id": doc_id,
            "filename": info["filename"],
            "text": full_text,
            "pages": len(pages),
        })
    return exams


def search_keyword(query: str, group: str = "default") -> list[dict]:
    """Simple keyword/substring search across all indexed documents.
    Returns list of {doc_id, filename, page_num, snippet}."""
    manifest = _load_manifest(group)
    results = []
    for doc_id, info in manifest["documents"].items():
        filepath = info["file_path"]
        if not Path(filepath).exists():
            continue
        pages = extract_text_with_ocr(filepath, get_dirs(group)["index"], doc_id)
        for p in pages:
            idx = p["text"].find(query)
            if idx >= 0:
                start = max(0, idx - 40)
                end = min(len(p["text"]), idx + len(query) + 60)
                snippet = ("..." if start > 0 else "") + p["text"][start:end] + ("..." if end < len(p["text"]) else "")
                results.append({
                    "doc_id": doc_id,
                    "filename": info["filename"],
                    "page_num": p["page_num"],
                    "snippet": snippet,
                })
        if len(results) >= 20:
            break
    return results[:20]
