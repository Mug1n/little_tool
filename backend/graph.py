"""Simplified Graph RAG: per-document LLM entity extraction, two-layer graph (knowledge + problems),
cross-layer edges, merged per-group. Query with BFS traversal."""

import json
import sys
import asyncio
import traceback
from .config import get_dirs, LLM_AVAILABLE, OPENAI_MODEL, OPENAI_MAX_TOKENS

try:
    import jieba
    _has_jieba = True
except ImportError:
    _has_jieba = False


# ── LLM extraction prompts ───────────────────────────────────────────────────

LECTURE_EXTRACT_PROMPT = """你是一个知识图谱构建助手。请仔细阅读以下讲义内容，提取所有知识点节点和它们之间的关系。

输出严格 JSON 格式，不要任何额外文字：

{
  "knowledge_nodes": [
    {
      "id": "k_001",
      "name": "概念/定理的简短名称（10字以内）",
      "type": "definition|theorem|concept|method",
      "content": "详细描述或公式（原文字句，50字以内）",
      "section": "所在章节名",
      "page": 页码数字
    }
  ],
  "edges": [
    {
      "from": "k_001",
      "to": "k_002",
      "relation": "precedes|derives|relates|contrasts",
      "note": "关系描述（10字以内）"
    }
  ]
}

规则：
- 每条定义、定理、公式、重要概念各为一个节点。content 尽量用原文词句。
- page 填页码（整数）。
- 边类型：precedes=前置知识, derives=B由A推导, relates=相关概念, contrasts=易混淆。
- **逐页提取**：本讲义多为 PPT，每页文字往往很稀疏（可能只有标题级文字）。这种情况下，**页面标题本身通常就是一个核心知识点**（如"完善保密性""一次一密""唯一解距离"），务必为每个这样的标题建立节点，绝不能因为文字少就跳过。宁可多抽，不可漏抽核心概念。
- 只跳过纯粹的目录页、致谢页、网址水印（如 themegallery）等明显无知识含量的内容；其余只要是术语/概念/方法，一律建节点。
- content 字段若原文信息少，可填页面标题或简短归纳；不要因为 content 不足就丢弃整个节点。
- 如果讲义内容太少无法提取，返回 {"knowledge_nodes": [], "edges": []}。

讲义内容：
"""

EXAM_EXTRACT_PROMPT = """你是一个题目图谱构建助手。请仔细阅读以下文档内容，提取所有题目节点，并标注每道题考察或使用了哪些知识点。

输出严格 JSON 格式，不要任何额外文字：

{
  "problem_nodes": [
    {
      "id": "p_001",
      "name": "题目简短名称（15字以内）",
      "type": "homework|example|exam",
      "content": "题目原文（保留关键数据和公式，100字以内）",
      "solution_brief": "解法要点（30字以内）",
      "difficulty": "easy|medium|hard",
      "page": 页码数字,
      "tests_knowledge": ["知识点名称1", "知识点名称2"]
    }
  ]
}

规则：
- type：作业题为 homework，讲义中示范题为 example，考试原题为 exam。
- tests_knowledge：列出这道题考察/使用的知识点名称（尽量与讲义中出现的术语一致）。
- difficulty：easy=直接套公式，medium=需要推理，hard=综合多知识点。
- page 填页码（整数）。
- 如果文档中没有题目，返回 {"problem_nodes": []}。

文档内容：
"""


# ── Per-document extraction ──────────────────────────────────────────────────

async def extract_graph_for_doc(doc_id: str, filepath: str, doc_type: str,
                                 pages: list[dict], group: str) -> dict | None:
    """Extract graph nodes/edges from a single document using LLM. Caches per-doc result."""
    if not LLM_AVAILABLE:
        return None

    dirs = get_dirs(group)
    cache_path = dirs["index"] / f"{doc_id}_graph.json"
    if cache_path.exists():
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f)

    # Build page-tagged text, chunk if too long for one LLM call
    CHUNK_SIZE = 20000
    OVERLAP = 1000
    raw_text = "\n\n".join(f"[Page {p['page_num']}]\n{p['text']}" for p in pages)
    # Sanitize: PDF text may contain lone surrogates (e.g. \ud835 from math symbols)
    # which crash the JSON encoder later. Replace them with the U+FFFD replacement char.
    text = raw_text.encode("utf-8", errors="replace").decode("utf-8")
    knowledge_types = ("lecture", "material")   # types that extract knowledge nodes
    base_prompt = LECTURE_EXTRACT_PROMPT if doc_type in knowledge_types else EXAM_EXTRACT_PROMPT

    from .llm import get_text_client
    client = get_text_client()

    async def _extract_chunk(chunk_text: str, label: str = "") -> dict:
        prompt = base_prompt + chunk_text
        last_err = None
        for attempt in range(3):
            try:
                stream = await client.chat.completions.create(
                    model=OPENAI_MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2,
                    max_tokens=OPENAI_MAX_TOKENS,
                    stream=True,
                )
                raw = ""
                async for chunk in stream:
                    if not chunk.choices:
                        continue
                    piece = chunk.choices[0].delta.content
                    if piece:
                        raw += piece
                parsed = _parse_json(raw)
                if parsed is None:
                    print(f"\n[图谱提取] JSON 解析失败，原始响应前500字符: {raw[:500]}", file=sys.stderr, flush=True)
                    return {"knowledge_nodes": [], "problem_nodes": [], "edges": []}
                return parsed
            except Exception as e:
                last_err = e
                print(f"\n[图谱提取] LLM 调用失败 (尝试 {attempt + 1}/3): {e}", file=sys.stderr, flush=True)
                if attempt < 2:
                    await asyncio.sleep(2 * (attempt + 1))
                    continue
                traceback.print_exc(file=sys.stderr)
                sys.stderr.flush()
                return {"knowledge_nodes": [], "problem_nodes": [], "edges": []}
        return {"knowledge_nodes": [], "problem_nodes": [], "edges": []}

    if len(text) <= CHUNK_SIZE:
        result = await _extract_chunk(text)
    else:
        # Split into overlapping chunks, max 3 chunks
        chunks = []
        pos = 0
        while pos < len(text) and len(chunks) < 3:
            chunk = text[pos:pos + CHUNK_SIZE]
            chunks.append(chunk)
            pos += CHUNK_SIZE - OVERLAP

        partials = []
        for i, chunk in enumerate(chunks):
            partial = await _extract_chunk(chunk, f"chunk_{i}")
            partials.append(partial)

        # Merge: dedup knowledge nodes by name, edge dedup by from/to/relation
        result = {"knowledge_nodes": [], "problem_nodes": [], "edges": []}
        seen_k = set()
        seen_p = set()
        seen_e = set()
        for partial in partials:
            for node in partial.get("knowledge_nodes", []):
                key = node.get("name", "").strip().lower()
                if key and key not in seen_k:
                    seen_k.add(key)
                    result["knowledge_nodes"].append(node)
            for node in partial.get("problem_nodes", []):
                key = node.get("name", "").strip().lower()
                if key and key not in seen_p:
                    seen_p.add(key)
                    result["problem_nodes"].append(node)
            for edge in partial.get("edges", []):
                key = (edge.get("from", ""), edge.get("to", ""), edge.get("relation", ""))
                if key not in seen_e and edge.get("from") and edge.get("to"):
                    seen_e.add(key)
                    result["edges"].append(edge)

    # Assign real IDs (prefixed with doc_id to avoid collisions)
    k_map = {}
    for i, node in enumerate(result.get("knowledge_nodes", [])):
        real_id = f"k_{doc_id}_{i:03d}"
        k_map[node["id"]] = real_id
        node["id"] = real_id
        node["doc_id"] = doc_id

    p_map = {}
    for i, node in enumerate(result.get("problem_nodes", [])):
        real_id = f"p_{doc_id}_{i:03d}"
        p_map[node["id"]] = real_id
        node["id"] = real_id
        node["doc_id"] = doc_id
        # Map tests_knowledge names — these get resolved at merge time

    # Map edge IDs
    for edge in result.get("edges", []):
        if edge["from"] in k_map:
            edge["from"] = k_map[edge["from"]]
        elif edge["from"] in p_map:
            edge["from"] = p_map[edge["from"]]
        if edge["to"] in k_map:
            edge["to"] = k_map[edge["to"]]
        elif edge["to"] in p_map:
            edge["to"] = p_map[edge["to"]]

    # Resolve problem→knowledge edges by name matching (best-effort, will be merged later)
    for node in result.get("problem_nodes", []):
        for kname in node.pop("tests_knowledge", []):
            # Find closest knowledge node name match within the same doc
            for kn in result.get("knowledge_nodes", []):
                if _name_overlap(kname, kn["name"]):
                    result.setdefault("edges", []).append({
                        "from": node["id"],
                        "to": kn["id"],
                        "relation": "tests" if node["type"] == "exam" else "uses",
                        "note": kname,
                    })

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    return result


# ── Merge all per-doc graphs into group graph ────────────────────────────────

def merge_graph(group: str) -> dict:
    """Merge all per-document graph extracts into a single group graph.
    Deduplicates knowledge nodes by name similarity."""
    dirs = get_dirs(group)
    index_dir = dirs["index"]
    if not index_dir.exists():
        return {"knowledge_nodes": {}, "problem_nodes": {}, "edges": []}

    all_k = {}   # id → node
    all_p = {}   # id → node
    all_edges = []
    k_name_index = {}  # normalized name → id (first occurrence wins)

    for cache_file in sorted(index_dir.glob("*_graph.json")):
        with open(cache_file, "r", encoding="utf-8") as f:
            doc_graph = json.load(f)

        # Map old IDs to possibly-merged IDs
        id_remap = {}

        for node in doc_graph.get("knowledge_nodes", []):
            nid = node["id"]
            norm = _normalize(node["name"])
            if norm in k_name_index:
                # Merge: use existing ID, skip duplicate
                id_remap[nid] = k_name_index[norm]
            else:
                k_name_index[norm] = nid
                id_remap[nid] = nid
                all_k[nid] = node

        for node in doc_graph.get("problem_nodes", []):
            nid = node["id"]
            all_p[nid] = node
            id_remap[nid] = nid

        for edge in doc_graph.get("edges", []):
            remapped = {
                "from": id_remap.get(edge["from"], edge["from"]),
                "to": id_remap.get(edge["to"], edge["to"]),
                "relation": edge["relation"],
                "note": edge.get("note", ""),
            }
            all_edges.append(remapped)

    graph = {
        "knowledge_nodes": all_k,
        "problem_nodes": all_p,
        "edges": all_edges,
    }
    graph_path = dirs["index"].parent / "graph.json"
    with open(graph_path, "w", encoding="utf-8") as f:
        json.dump(graph, f, ensure_ascii=False, indent=2)
    return graph


# ── Query ─────────────────────────────────────────────────────────────────────

def query_graph(query: str, hops: int = 1, group: str = "default") -> dict:
    """Search graph for nodes matching query, return matched + N-hop neighbors."""
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return {"matched": [], "neighbors": [], "hint": "图谱尚未建立，请先上传 PDF"}

    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)

    all_nodes = {**graph.get("knowledge_nodes", {}), **graph.get("problem_nodes", {})}
    edges = graph.get("edges", [])

    # Token-level matching in name, content, and section
    if _has_jieba:
        tokens = [w for w in jieba.cut(query) if len(w) >= 2]
    else:
        tokens = [query]
    if not tokens:
        tokens = [query]

    scored = []
    for nid, node in all_nodes.items():
        search_text = f"{node.get('name','')} {node.get('content','')} {node.get('section','')}".lower()
        score = 0
        for t in tokens:
            if t.lower() in search_text:
                score += 1
        if score > 0:
            scored.append((score, nid, node))

    scored.sort(key=lambda x: x[0], reverse=True)
    matched_ids = set()
    matched_nodes = []
    top_unmatched = []
    for score, nid, node in scored[:10]:
        matched_ids.add(nid)
        matched_nodes.append(node)
    for score, nid, node in scored[10:20]:
        top_unmatched.append(node.get("name", ""))

    if not matched_nodes:
        hint = f"图谱中未找到与 '{query}' 相关的节点"
        if top_unmatched:
            hint += f"。相近节点：{', '.join(top_unmatched[:5])}"
        return {"matched": [], "neighbors": [], "hint": hint}

    # Build adjacency
    adj = {nid: [] for nid in all_nodes}
    for edge in edges:
        f, t = edge["from"], edge["to"]
        if f in adj and t in all_nodes:
            adj[f].append((t, edge))
        if t in adj and f in all_nodes:
            adj[t].append((f, edge))

    # BFS for N hops
    visited = set(matched_ids)
    frontier = set(matched_ids)
    neighbors = []
    for _ in range(max(1, hops)):
        next_frontier = set()
        for nid in frontier:
            for neighbor_id, edge in adj.get(nid, []):
                if neighbor_id not in visited:
                    visited.add(neighbor_id)
                    next_frontier.add(neighbor_id)
                    neighbors.append({
                        "node": all_nodes[neighbor_id],
                        "edge": edge,
                        "source_node_id": nid,
                    })
        frontier = next_frontier
        if not frontier:
            break

    return {
        "matched": matched_nodes,
        "neighbors": neighbors[:30],
    }


# ── Graph summary for system prompt ──────────────────────────────────────────

def get_graph_summary(group: str, top_n: int = 10) -> dict:
    """Return a compact summary: node counts + top-N highest-degree knowledge nodes."""
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return {"exists": False}

    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)

    k_nodes = graph.get("knowledge_nodes", {})
    p_nodes = graph.get("problem_nodes", {})
    edges = graph.get("edges", [])

    if not k_nodes and not p_nodes:
        return {"exists": False}

    # Count degree per knowledge node
    degree: dict[str, int] = {nid: 0 for nid in k_nodes}
    for edge in edges:
        for nid in (edge.get("from"), edge.get("to")):
            if nid in degree:
                degree[nid] += 1

    top_nodes = sorted(degree.items(), key=lambda x: -x[1])[:top_n]
    top_names = [k_nodes[nid]["name"] for nid, _ in top_nodes if nid in k_nodes]

    return {
        "exists": True,
        "knowledge_count": len(k_nodes),
        "problem_count": len(p_nodes),
        "edge_count": len(edges),
        "top_knowledge": top_names,
    }


# ── Graph skeleton for system prompt ─────────────────────────────────────────

def get_graph_skeleton(group: str, max_nodes: int = 300) -> str:
    """Return a compact text outline of the knowledge system: concept names grouped
    by document → section. Names only (no content), so the LLM sees the whole
    structure upfront and can jump straight to read_pages instead of repeatedly
    calling query_graph/search to discover what exists."""
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return ""

    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)

    k_nodes = graph.get("knowledge_nodes", {})
    if not k_nodes:
        return ""

    # Group knowledge node names by doc_id → section, preserving page for navigation
    from .indexer import get_map
    map_data = get_map(group) or []
    doc_names = {d["doc_id"]: d["filename"] for d in map_data}

    grouped: dict[str, dict[str, list[tuple[int, str]]]] = {}
    for node in k_nodes.values():
        did = node.get("doc_id", "?")
        section = node.get("section", "") or "（未分章）"
        page = node.get("page", 0) or 0
        grouped.setdefault(did, {}).setdefault(section, []).append((page, node.get("name", "")))

    lines = []
    count = 0
    truncated = False
    for did, sections in grouped.items():
        if truncated:
            break
        fname = doc_names.get(did, did)
        lines.append(f"《{fname}》")
        for section, items in sections.items():
            items.sort(key=lambda x: x[0])
            names = []
            for page, name in items:
                if count >= max_nodes:
                    truncated = True
                    break
                names.append(f"{name}(p.{page})" if page else name)
                count += 1
            if names:
                lines.append(f"  {section}: " + "、".join(names))
            if truncated:
                break

    skeleton = "\n".join(lines)
    if truncated:
        skeleton += f"\n（知识点过多，仅列出前 {max_nodes} 个，其余用 query_graph 检索）"
    return skeleton


# ── Remove document from graph ───────────────────────────────────────────────

def remove_doc_from_graph(doc_id: str, group: str) -> None:
    dirs = get_dirs(group)
    # Remove per-doc cache
    cache_path = dirs["index"] / f"{doc_id}_graph.json"
    if cache_path.exists():
        cache_path.unlink()
    # Rebuild merged graph
    merge_graph(group)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _parse_json(raw: str) -> dict | None:
    """Parse LLM output, handling ```json fences and trailing commas."""
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        lines = [l for l in lines if not l.startswith("```")]
        raw = "\n".join(lines)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Try to find JSON object
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start:end])
            except json.JSONDecodeError:
                pass
    return None


def _normalize(name: str) -> str:
    """Normalize concept name for dedup."""
    return name.lower().replace(" ", "").replace("-", "").replace("_", "").replace("(", "").replace(")", "")


def _name_overlap(a: str, b: str) -> bool:
    """Check if two concept names likely refer to the same thing."""
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return False
    return na in nb or nb in na or (len(set(na) & set(nb)) / max(len(na), len(nb)) > 0.6)
