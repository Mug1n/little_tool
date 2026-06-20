"""Indexer: builds and manages L0/L1/L2 index for PDF documents."""

import json
from pathlib import Path
from .config import get_dirs
from .pdf_utils import extract_text_from_pdf, extract_text_with_ocr

try:
    import jieba
    _has_jieba = True
except ImportError:
    _has_jieba = False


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
        if info["type"] not in ("lecture", "material"):
            continue
        cache_path = dirs["index"] / f"{doc_id}.json"
        if cache_path.exists():
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    toc_data = json.load(f)
            except (json.JSONDecodeError, UnicodeDecodeError):
                # Cache file was corrupted (e.g. incomplete write due to surrogate chars)
                cache_path.unlink()
                toc_data = {"toc": [], "pages": []}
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
               expand: int = 1, group: str = "default",
               seen_pages: set[int] | None = None) -> str:
    """L1/L2: read full text of specified page range from a document.
    expand: number of adjacent pages to include before/after (L2 adjacency).
    seen_pages: if given, pages already returned earlier this conversation are
    skipped (and added to the set), so overlapping re-reads don't waste tokens."""
    manifest = _load_manifest(group)
    if doc_id not in manifest["documents"]:
        available = "\n".join(f"  {did} → {info['filename']}" for did, info in list(manifest["documents"].items())[:10])
        return f"[Error: document '{doc_id}' not found。可用的文档ID：\n{available}\n请用正确的 doc_id 重新调用 read_pages]"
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

    fname = manifest['documents'][doc_id]['filename']
    body = []
    skipped = []
    for p in pages:
        if start <= p["page_num"] <= end:
            if seen_pages is not None and p["page_num"] in seen_pages:
                skipped.append(p["page_num"])
                continue
            marker = " ***" if page_start <= p["page_num"] <= page_end else ""
            body.append(f"\n[Page {p['page_num']}{marker}]\n{p['text']}")
            if seen_pages is not None:
                seen_pages.add(p["page_num"])

    # Everything in this range was already read earlier — don't re-read, point back.
    if seen_pages is not None and not body:
        return (f"--- Document: {fname} (Pages {start}-{end}) ---\n"
                f"[这些页此前已读取过，内容见之前的工具结果，请勿重复读取。"
                f"若答案不在其中，请改读其他页码或基于已有信息作答。]")

    header = f"--- Document: {fname} (Pages {start}-{end}, requested {page_start}-{page_end}) ---"
    if skipped:
        rng = f"{min(skipped)}-{max(skipped)}" if len(skipped) > 1 else str(skipped[0])
        header += f"\n[第 {rng} 页此前已读，下方仅列新增页面]"
    return header + "\n" + "\n".join(body)


def get_exam_texts(group: str) -> list[dict]:
    """Return full text of all exam documents (loaded into context wholesale)."""
    manifest = _load_manifest(group)
    exams = []
    for doc_id, info in manifest["documents"].items():
        if info["type"] not in ("exam", "homework"):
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


def search_keyword(query: str, group: str = "default") -> dict:
    """Keyword search across all indexed documents using token-level matching.
    Returns {results: [...], hint: str} sorted by score."""
    manifest = _load_manifest(group)
    results = []

    if _has_jieba:
        tokens = [w for w in jieba.cut(query) if len(w) >= 2]
    else:
        tokens = [query]
    if not tokens:
        tokens = [query]

    for doc_id, info in manifest["documents"].items():
        filepath = info["file_path"]
        if not Path(filepath).exists():
            continue
        pages = extract_text_with_ocr(filepath, get_dirs(group)["index"], doc_id)
        for p in pages:
            text = p["text"]
            score = 0
            best_pos = -1
            for t in tokens:
                pos = text.find(t)
                if pos >= 0:
                    score += 1
                    if best_pos < 0 or pos < best_pos:
                        best_pos = pos
            if score > 0:
                if best_pos < 0:
                    best_pos = 0
                start = max(0, best_pos - 40)
                end = min(len(text), best_pos + len(query) + 60)
                snippet = ("..." if start > 0 else "") + text[start:end] + ("..." if end < len(text) else "")
                results.append({
                    "doc_id": doc_id,
                    "filename": info["filename"],
                    "page_num": p["page_num"],
                    "snippet": snippet,
                    "score": score,
                })

    results.sort(key=lambda r: r["score"], reverse=True)
    top = results[:20]
    hint = ""
    if not top:
        hint = f"未找到匹配 '{query}' 的结果。建议：1) 拆分为更短的词 2) 尝试近义词 3) 使用 query_graph 查概念"
    return {"results": top, "hint": hint}
