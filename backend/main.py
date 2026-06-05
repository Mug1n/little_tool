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
from .graph import extract_graph_for_doc, merge_graph, query_graph

app = FastAPI(title="Study Assistant")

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


@app.post("/api/notes/{name:path}")
async def write_note(name: str, body: NoteWriteRequest, group: str = Query(DEFAULT_GROUP)):
    dirs = get_dirs(group)
    note_path = (dirs["notes"] / name).resolve()
    if not str(note_path).startswith(str(dirs["notes"].resolve())):
        raise HTTPException(403, "Path traversal denied")

    note_path.parent.mkdir(parents=True, exist_ok=True)

    if note_path.exists():
        backup_name = f"{name.replace('/', '_')}.{int(time.time())}.bak"
        shutil.copy2(note_path, dirs["backup"] / backup_name)

    with open(note_path, "w", encoding="utf-8") as f:
        f.write(body.content)

    return {"ok": True, "path": str(note_path)}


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


# ── Chat ─────────────────────────────────────────────────────────────────────

@app.post("/api/chat")
async def chat(
    request: Request,
    group: str = Query(DEFAULT_GROUP),
):
    from .llm import chat_stream
    from .indexer import get_exam_texts

    body = await request.json()
    messages = body.get("messages", [])
    mode = body.get("mode", "qa")
    use_exams = body.get("use_exams", False)

    exam_contexts = get_exam_texts(group) if use_exams else []

    return StreamingResponse(
        chat_stream(messages, exam_contexts, mode, group),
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
