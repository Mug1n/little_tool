"""考试复习辅助工具 — FastAPI backend, bound to 127.0.0.1 only."""

import json
import uuid
import shutil
import time
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .config import (
    BIND_HOST, BIND_PORT, MAX_UPLOAD_MB, LLM_AVAILABLE,
    DEFAULT_GROUP, get_dirs, ensure_dirs, list_groups,
)
from .pdf_utils import extract_text_from_pdf, build_toc_map
from .graph import extract_graph_for_doc, merge_graph, query_graph, link_problems_llm

app = FastAPI(title="Study Assistant")

# Keep only the N most recent .bak files per note (auto-save makes them pile up)
MAX_NOTE_BACKUPS = 10


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Groups ───────────────────────────────────────────────────────────────────

@app.get("/api/groups")
def api_list_groups():
    groups = list_groups()
    if DEFAULT_GROUP not in groups:
        groups = [DEFAULT_GROUP] + groups
    return {"groups": groups, "default": DEFAULT_GROUP}


@app.post("/api/groups")
def api_create_group(name: str = Query(...)):
    name = name.strip()
    if not name or "/" in name or "\\" in name:
        raise HTTPException(400, "Invalid group name")
    ensure_dirs(name)
    dirs = get_dirs(name)
    manifest = dirs["manifest"]
    if not manifest.exists():
        with open(manifest, "w", encoding="utf-8") as f:
            json.dump({"documents": {}}, f)
    return {"group": name, "created": True}


# ── Manifest helpers ──────────────────────────────────────────────────────────

def _load_manifest(group: str) -> dict:
    dirs = get_dirs(group)
    p = dirs["manifest"]
    if p.exists():
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"documents": {}}


def _save_manifest(group: str, m: dict) -> None:
    dirs = ensure_dirs(group)
    with open(dirs["manifest"], "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)


def _load_graph(group: str) -> dict:
    """Load the merged group graph (after link_problems_llm has written its edges)."""
    graph_path = get_dirs(group)["index"].parent / "graph.json"
    if not graph_path.exists():
        return {"knowledge_nodes": {}, "problem_nodes": {}, "edges": []}
    with open(graph_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── Upload ────────────────────────────────────────────────────────────────────

@app.post("/api/upload")
async def upload_pdf(
    file: UploadFile = File(...),
    doc_type: str = Form("lecture"),
    group: str = Query(DEFAULT_GROUP),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are accepted")

    content = await file.read()
    if len(content) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {MAX_UPLOAD_MB}MB limit")

    filename = file.filename

    async def _stream():
        def evt(data):
            return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        yield evt({"step": "uploading", "filename": filename})

        doc_id = uuid.uuid4().hex[:12]
        dirs = ensure_dirs(group)
        dest = dirs["pdf"] / f"{doc_id}.pdf"
        with open(dest, "wb") as f:
            f.write(content)

        manifest = _load_manifest(group)
        manifest["documents"][doc_id] = {
            "id": doc_id,
            "filename": filename,
            "type": doc_type,
            "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "size_bytes": len(content),
            "file_path": str(dest),
        }
        _save_manifest(group, manifest)

        yield evt({"step": "extracting", "filename": filename})
        pages = extract_text_from_pdf(str(dest))

        total_chars = sum(p["char_count"] for p in pages)
        ocr_used = False
        if total_chars == 0:
            yield evt({"step": "ocr", "filename": filename})
            from .ocr import ocr_pdf
            pages = ocr_pdf(str(dest), dirs["index"], doc_id)
            ocr_used = True

        yield evt({"step": "indexing", "filename": filename})
        toc = build_toc_map(str(dest), pages, doc_id, dirs["index"])

        graph_status = "skipped"
        graph_summary = None
        if LLM_AVAILABLE:
            yield evt({"step": "graph", "filename": filename})
            try:
                doc_graph = await extract_graph_for_doc(
                    doc_id, str(dest), doc_type, pages, group
                )
                if doc_graph:
                    merged = merge_graph(group)
                    if merged.get("problem_nodes"):
                        yield evt({"step": "linking", "filename": filename})
                        await link_problems_llm(group)
                        merged = _load_graph(group)
                    k_count = len(merged.get("knowledge_nodes", {}))
                    p_count = len(merged.get("problem_nodes", {}))
                    e_count = len(merged.get("edges", []))
                    graph_summary = f"知识节点:{k_count} 题目节点:{p_count} 边:{e_count}"
                    graph_status = "done"
            except Exception:
                graph_status = "failed"

        yield evt({
            "step": "done",
            "id": doc_id,
            "filename": filename,
            "type": doc_type,
            "group": group,
            "pages": len(pages),
            "total_chars": sum(p["char_count"] for p in pages),
            "has_toc": len(toc.get("toc", [])) > 0,
            "needs_vl": toc.get("needs_vl", False),
            "ocr_used": ocr_used,
            "graph_status": graph_status,
            "graph_summary": graph_summary,
        })

    return StreamingResponse(_stream(), media_type="text/event-stream")


# ── Document list ─────────────────────────────────────────────────────────────

@app.get("/api/documents")
def api_list_documents(group: str = Query(DEFAULT_GROUP)):
    manifest = _load_manifest(group)
    return {"documents": list(manifest["documents"].values()), "group": group}


class DocMoveRequest(BaseModel):
    target_group: str


@app.post("/api/documents/{doc_id}/move")
def api_move_document(doc_id: str, body: DocMoveRequest, group: str = Query(DEFAULT_GROUP)):
    target = body.target_group.strip()
    if not target or "/" in target or "\\" in target:
        raise HTTPException(400, "Invalid target group")
    if target == group:
        raise HTTPException(400, "Target group is the same as source")

    src_manifest = _load_manifest(group)
    if doc_id not in src_manifest["documents"]:
        raise HTTPException(404, "Document not found")

    src_dirs = get_dirs(group)
    dst_dirs = ensure_dirs(target)
    info = src_manifest["documents"][doc_id]

    # Move associated files: PDF, page/TOC cache, per-doc graph cache, text+OCR cache
    moves = [
        (src_dirs["pdf"] / f"{doc_id}.pdf", dst_dirs["pdf"] / f"{doc_id}.pdf"),
        (src_dirs["index"] / f"{doc_id}.json", dst_dirs["index"] / f"{doc_id}.json"),
        (src_dirs["index"] / f"{doc_id}_graph.json", dst_dirs["index"] / f"{doc_id}_graph.json"),
        (src_dirs["index"] / f"{doc_id}_text.json", dst_dirs["index"] / f"{doc_id}_text.json"),
        (src_dirs["index"] / f"{doc_id}_ocr.json", dst_dirs["index"] / f"{doc_id}_ocr.json"),
    ]
    for src, dst in moves:
        if src.exists():
            shutil.move(str(src), str(dst))

    # Update file_path in the moved document entry
    info["file_path"] = str(dst_dirs["pdf"] / f"{doc_id}.pdf")

    # Move manifest entry
    dst_manifest = _load_manifest(target)
    dst_manifest.setdefault("documents", {})[doc_id] = info
    _save_manifest(target, dst_manifest)
    del src_manifest["documents"][doc_id]
    _save_manifest(group, src_manifest)

    # Rebuild merged graph for both groups
    merge_graph(group)
    merge_graph(target)

    return {"ok": True, "doc_id": doc_id, "from": group, "to": target}


@app.delete("/api/documents/{doc_id}")
def api_delete_document(doc_id: str, group: str = Query(DEFAULT_GROUP)):
    manifest = _load_manifest(group)
    if doc_id not in manifest["documents"]:
        raise HTTPException(404, "Document not found")

    dirs = get_dirs(group)
    # Remove associated files: PDF, page/TOC cache, per-doc graph cache, text+OCR cache
    for p in (
        dirs["pdf"] / f"{doc_id}.pdf",
        dirs["index"] / f"{doc_id}.json",
        dirs["index"] / f"{doc_id}_graph.json",
        dirs["index"] / f"{doc_id}_text.json",
        dirs["index"] / f"{doc_id}_ocr.json",
    ):
        if p.exists():
            p.unlink()

    del manifest["documents"][doc_id]
    _save_manifest(group, manifest)

    # Rebuild merged graph without the deleted document
    merge_graph(group)

    return {"ok": True, "doc_id": doc_id, "group": group}


VALID_DOC_TYPES = {"lecture", "material", "homework", "exam"}
KNOWLEDGE_TYPES = {"lecture", "material"}


class DocUpdateRequest(BaseModel):
    filename: str | None = None
    type: str | None = None


@app.patch("/api/documents/{doc_id}")
def api_update_document(doc_id: str, body: DocUpdateRequest, group: str = Query(DEFAULT_GROUP)):
    manifest = _load_manifest(group)
    if doc_id not in manifest["documents"]:
        raise HTTPException(404, "Document not found")

    info = manifest["documents"][doc_id]
    need_reextract = False

    if body.filename is not None:
        new_name = body.filename.strip()
        if not new_name:
            raise HTTPException(400, "Filename cannot be empty")
        info["filename"] = new_name

    if body.type is not None:
        new_type = body.type.strip()
        if new_type not in VALID_DOC_TYPES:
            raise HTTPException(400, f"Invalid type: {new_type}")
        old_type = info.get("type", "lecture")
        if new_type != old_type:
            info["type"] = new_type
            # Cross-camp change (knowledge <-> exam) invalidates the graph cache
            crossed = (old_type in KNOWLEDGE_TYPES) != (new_type in KNOWLEDGE_TYPES)
            if crossed:
                cache_path = get_dirs(group)["index"] / f"{doc_id}_graph.json"
                if cache_path.exists():
                    cache_path.unlink()
                need_reextract = True

    _save_manifest(group, manifest)

    if need_reextract:
        # Drop stale nodes from the merged graph; frontend triggers re-extract via /rebuild
        merge_graph(group)

    return {"ok": True, "doc_id": doc_id, "need_reextract": need_reextract}


# ── PDF serving (for PDF.js) ─────────────────────────────────────────────────

@app.get("/api/pdf/{doc_id}")
def serve_pdf(doc_id: str, group: str = Query(DEFAULT_GROUP)):
    manifest = _load_manifest(group)
    if doc_id not in manifest["documents"]:
        raise HTTPException(404, "Document not found")
    filepath = manifest["documents"][doc_id]["file_path"]
    if not Path(filepath).exists():
        raise HTTPException(404, "PDF file missing")
    return FileResponse(filepath, media_type="application/pdf")


# ── Notes ─────────────────────────────────────────────────────────────────────

@app.get("/api/notes")
def list_notes(group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    notes_dir = dirs["notes"]
    if not notes_dir.exists():
        return {"notes": []}
    notes = []
    for f in sorted(notes_dir.rglob("*.md")):
        rel = f.relative_to(notes_dir)
        notes.append(str(rel).replace("\\", "/"))
    return {"notes": notes}


@app.get("/api/notes/{name:path}")
def read_note(name: str, group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    note_path = (dirs["notes"] / name).resolve()
    if not str(note_path).startswith(str(dirs["notes"].resolve())):
        raise HTTPException(403, "Path traversal denied")
    if not note_path.exists():
        return {"content": "", "exists": False}
    with open(note_path, "r", encoding="utf-8") as f:
        return {"content": f.read(), "exists": True}


class NoteWriteRequest(BaseModel):
    content: str
    mode: str = "append"
    cursor_line: int | None = None
    original_content: str | None = None


def _prune_note_backups(backup_dir: Path, prefix: str) -> None:
    """Delete all but the newest MAX_NOTE_BACKUPS backups for one note."""
    backups = sorted(
        backup_dir.glob(f"{prefix}.*.bak"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in backups[MAX_NOTE_BACKUPS:]:
        old.unlink(missing_ok=True)


@app.post("/api/notes/{name:path}")
async def write_note(name: str, body: NoteWriteRequest, group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    note_path = (dirs["notes"] / name).resolve()
    if not str(note_path).startswith(str(dirs["notes"].resolve())):
        raise HTTPException(403, "Path traversal denied")

    note_path.parent.mkdir(parents=True, exist_ok=True)

    if note_path.exists():
        prefix = name.replace("/", "_")
        backup_name = f"{prefix}.{int(time.time())}.bak"
        shutil.copy2(note_path, dirs["backup"] / backup_name)
        _prune_note_backups(dirs["backup"], prefix)

    with open(note_path, "w", encoding="utf-8") as f:
        f.write(body.content)

    return {"ok": True, "path": str(note_path)}


@app.delete("/api/notes/{name:path}")
def delete_note(name: str, group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    note_path = (dirs["notes"] / name).resolve()
    if not str(note_path).startswith(str(dirs["notes"].resolve())):
        raise HTTPException(403, "Path traversal denied")
    if not note_path.exists():
        raise HTTPException(404, "Note not found")
    backup_name = f"{name.replace('/', '_')}.{int(time.time())}.bak"
    shutil.copy2(note_path, dirs["backup"] / backup_name)
    note_path.unlink()
    return {"ok": True}


class NoteRenameRequest(BaseModel):
    new_name: str


@app.patch("/api/notes/{name:path}")
def rename_note(name: str, body: NoteRenameRequest, group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    notes_dir = dirs["notes"].resolve()
    old_path = (dirs["notes"] / name).resolve()
    if not str(old_path).startswith(str(notes_dir)):
        raise HTTPException(403, "Path traversal denied")
    if not old_path.exists():
        raise HTTPException(404, "Note not found")
    new_path = (dirs["notes"] / body.new_name).resolve()
    if not str(new_path).startswith(str(notes_dir)):
        raise HTTPException(403, "Path traversal denied")
    if new_path.exists():
        raise HTTPException(409, "Target already exists")
    new_path.parent.mkdir(parents=True, exist_ok=True)
    backup_name = f"{name.replace('/', '_')}.{int(time.time())}.bak"
    shutil.copy2(old_path, dirs["backup"] / backup_name)
    old_path.rename(new_path)
    return {"ok": True, "path": str(new_path)}


# ── Assets ────────────────────────────────────────────────────────────────────

@app.post("/api/assets")
async def upload_asset(file: UploadFile = File(...), group: str = Query(DEFAULT_GROUP)):
    dirs = ensure_dirs(group)
    ext = Path(file.filename).suffix or ".png"
    asset_name = f"{uuid.uuid4().hex}{ext}"
    dest = dirs["assets"] / asset_name
    content = await file.read()
    with open(dest, "wb") as f:
        f.write(content)
    return {"ok": True, "path": f"assets/{asset_name}", "group": group}


@app.get("/api/assets/{name}")
def serve_asset(name: str, group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    asset_path = (dirs["assets"] / name).resolve()
    if not str(asset_path).startswith(str(dirs["assets"].resolve())):
        raise HTTPException(403, "Path traversal denied")
    if not asset_path.exists():
        raise HTTPException(404, "Asset not found")
    return FileResponse(asset_path)


# ── Graph ────────────────────────────────────────────────────────────────────

@app.get("/api/graph")
def api_graph_stats(group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return {"exists": False, "knowledge_nodes": 0, "problem_nodes": 0, "edges": 0}
    with open(graph_path, "r", encoding="utf-8") as f:
        g = json.load(f)
    return {
        "exists": True,
        "knowledge_nodes": len(g.get("knowledge_nodes", {})),
        "problem_nodes": len(g.get("problem_nodes", {})),
        "edges": len(g.get("edges", [])),
    }


@app.get("/api/graph/status")
def api_graph_status(group: str = Query(DEFAULT_GROUP)):
    """Return per-document graph status for the repair panel."""
    manifest = _load_manifest(group)
    dirs = get_dirs(group)
    docs = []
    for doc_id, info in manifest["documents"].items():
        graph_path = dirs["index"] / f"{doc_id}_graph.json"
        status = "missing"
        kn = pn = ed = 0
        if graph_path.exists():
            try:
                with open(graph_path, "r", encoding="utf-8") as f:
                    g = json.load(f)
                kn = len(g.get("knowledge_nodes", []))
                pn = len(g.get("problem_nodes", []))
                ed = len(g.get("edges", []))
                status = "ok" if (kn + pn) > 0 else "empty"
            except Exception:
                status = "error"
        docs.append({
            "doc_id": doc_id,
            "filename": info["filename"],
            "type": info.get("type", "lecture"),
            "status": status,
            "knowledge_nodes": kn,
            "problem_nodes": pn,
            "edges": ed,
        })
    return {"documents": docs, "group": group}


@app.post("/api/graph/rebuild")
async def api_graph_rebuild(request: Request, group: str = Query(DEFAULT_GROUP)):
    """Rebuild graph for selected documents, then re-merge."""
    from .pdf_utils import extract_text_from_pdf, build_toc_map

    body = await request.json()
    doc_ids = body.get("doc_ids", [])
    if not doc_ids:
        raise HTTPException(400, "No doc_ids provided")

    manifest = _load_manifest(group)
    dirs = get_dirs(group)
    results = []

    async def _stream():
        for doc_id in doc_ids:
            if doc_id not in manifest["documents"]:
                yield _sse({"doc_id": doc_id, "step": "error", "error": "Document not found"})
                continue

            info = manifest["documents"][doc_id]
            filepath = info["file_path"]
            if not Path(filepath).exists():
                yield _sse({"doc_id": doc_id, "step": "error", "error": "PDF file missing"})
                continue

            # Delete old caches so re-extraction is fresh. Drop the OCR/text caches too:
            # a doc that failed OCR before keeps a poisoned empty {doc_id}_ocr.json, and
            # ocr_pdf would re-read it instead of re-rendering.
            for stale in (f"{doc_id}_graph.json", f"{doc_id}_ocr.json", f"{doc_id}_text.json"):
                p = dirs["index"] / stale
                if p.exists():
                    p.unlink()

            yield _sse({"doc_id": doc_id, "filename": info["filename"], "step": "extracting"})

            # Re-extract pages
            try:
                pages = extract_text_from_pdf(str(Path(filepath)))
                total_chars = sum(p["char_count"] for p in pages)
                if total_chars == 0:
                    from .ocr import ocr_pdf
                    pages = ocr_pdf(str(Path(filepath)), dirs["index"], doc_id)
            except Exception as e:
                yield _sse({"doc_id": doc_id, "step": "error", "error": f"Extract failed: {e}"})
                continue

            # Rebuild toc (update cache)
            try:
                build_toc_map(str(Path(filepath)), pages, doc_id, dirs["index"])
            except Exception:
                pass  # toc rebuild is best-effort

            # Re-extract graph
            if not LLM_AVAILABLE:
                yield _sse({"doc_id": doc_id, "step": "error", "error": "LLM not available"})
                continue

            yield _sse({"doc_id": doc_id, "filename": info["filename"], "step": "graph"})
            try:
                doc_graph = await extract_graph_for_doc(
                    doc_id, str(Path(filepath)), info.get("type", "lecture"), pages, group
                )
                kn = len(doc_graph.get("knowledge_nodes", [])) if doc_graph else 0
                pn = len(doc_graph.get("problem_nodes", [])) if doc_graph else 0
                ed = len(doc_graph.get("edges", [])) if doc_graph else 0
                yield _sse({
                    "doc_id": doc_id,
                    "filename": info["filename"],
                    "step": "done",
                    "knowledge_nodes": kn,
                    "problem_nodes": pn,
                    "edges": ed,
                })
            except Exception as e:
                yield _sse({"doc_id": doc_id, "step": "error", "error": f"Graph extraction failed: {e}"})

        # Merge all graphs
        yield _sse({"step": "merging"})
        merged = merge_graph(group)
        if merged.get("problem_nodes") and LLM_AVAILABLE:
            yield _sse({"step": "linking"})
            await link_problems_llm(group)
            merged = _load_graph(group)
        k_count = len(merged.get("knowledge_nodes", {}))
        p_count = len(merged.get("problem_nodes", {}))
        e_count = len(merged.get("edges", []))
        yield _sse({
            "step": "merge_done",
            "knowledge_nodes": k_count,
            "problem_nodes": p_count,
            "edges": e_count,
        })

    return StreamingResponse(_stream(), media_type="text/event-stream")


# ── Chat ─────────────────────────────────────────────────────────────────────

@app.post("/api/chat")
async def chat(
    request: Request,
    group: str = Query(DEFAULT_GROUP),
):
    from .llm import chat_stream

    body = await request.json()
    messages = body.get("messages", [])
    mode = body.get("mode", "qa")
    use_exams = body.get("use_exams", False)
    note = body.get("note", "")
    note_name = body.get("note_name", "")
    cursor_pos = body.get("cursor_pos", 0)

    async def safe_stream():
        try:
            async for chunk in chat_stream(messages, mode, group, use_exams, note, note_name, cursor_pos):
                yield chunk
        except Exception as e:
            import traceback
            traceback.print_exc()
            yield f"data: {json.dumps({'type': 'error', 'content': f'{e}'})}\n\n"

    return StreamingResponse(
        safe_stream(),
        media_type="text/event-stream",
    )


# ── Vision analyze ────────────────────────────────────────────────────────────

class VisionRequest(BaseModel):
    image_paths: list[str]
    prompt: str = "请详细描述图片内容，提取其中文字和公式。"


@app.post("/api/vision")
async def vision_analyze(request: VisionRequest, group: str = Query(DEFAULT_GROUP)):
    from .llm import vision_analyze as va
    result = await va(request.image_paths, request.prompt, group)
    return {"content": result, "group": group}


# ── Startup ───────────────────────────────────────────────────────────────────

def run():
    import uvicorn
    uvicorn.run("backend.main:app", host=BIND_HOST, port=BIND_PORT, reload=True)


if __name__ == "__main__":
    run()
