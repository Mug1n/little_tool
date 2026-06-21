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


# Per-document graph extraction chunking. No cap on chunk count (whole book is
# processed); each chunk is bounded by size and aligned to TOC section starts.
GRAPH_CHUNK_SIZE = 20000
GRAPH_CHUNK_CONCURRENCY = 4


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

    # ── Chunk pages: align to TOC section starts, cap each chunk by size ─────────
    # No limit on chunk count — the whole document is processed, not just the head.
    boundaries: set[int] = set()
    toc_cache = dirs["index"] / f"{doc_id}.json"
    if toc_cache.exists():
        try:
            with open(toc_cache, "r", encoding="utf-8") as f:
                toc_data = json.load(f)
            boundaries = {
                e["page"] for e in toc_data.get("toc", [])
                if isinstance(e.get("page"), int)
            }
        except (json.JSONDecodeError, OSError):
            boundaries = set()

    ordered = sorted(pages, key=lambda p: p["page_num"])
    chunks_pages: list[list[dict]] = []
    cur: list[dict] = []
    cur_chars = 0
    for p in ordered:
        # Start a new chunk at a section boundary, or when the size cap is hit.
        if cur and (p["page_num"] in boundaries or cur_chars + p["char_count"] > GRAPH_CHUNK_SIZE):
            chunks_pages.append(cur)
            cur, cur_chars = [], 0
        cur.append(p)
        cur_chars += p["char_count"]
    if cur:
        chunks_pages.append(cur)
    if not chunks_pages:
        chunks_pages = [ordered]

    def _chunk_text(chunk_pages: list[dict]) -> str:
        raw = "\n\n".join(f"[Page {p['page_num']}]\n{p['text']}" for p in chunk_pages)
        # Sanitize lone surrogates (e.g. \ud835 from math symbols) that crash json later
        return raw.encode("utf-8", errors="replace").decode("utf-8")

    knowledge_types = ("lecture", "material")   # types that extract knowledge nodes
    base_prompt = LECTURE_EXTRACT_PROMPT if doc_type in knowledge_types else EXAM_EXTRACT_PROMPT

    from .llm import get_text_client
    client = get_text_client()

    async def _extract_chunk(chunk_text: str) -> dict:
        prompt = base_prompt + chunk_text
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
                print(f"\n[图谱提取] LLM 调用失败 (尝试 {attempt + 1}/3): {e}", file=sys.stderr, flush=True)
                if attempt < 2:
                    await asyncio.sleep(2 * (attempt + 1))
                    continue
                traceback.print_exc(file=sys.stderr)
                sys.stderr.flush()
                return {"knowledge_nodes": [], "problem_nodes": [], "edges": []}
        return {"knowledge_nodes": [], "problem_nodes": [], "edges": []}

    # Extract all chunks with bounded concurrency
    sem = asyncio.Semaphore(GRAPH_CHUNK_CONCURRENCY)

    async def _guarded(text: str) -> dict:
        async with sem:
            return await _extract_chunk(text)

    partials = await asyncio.gather(*(_guarded(_chunk_text(cp)) for cp in chunks_pages))

    # ── Merge partials ──────────────────────────────────────────────────────────
    # Each chunk's node ids are LLM-local (e.g. "k_001") and collide across chunks,
    # so namespace them by (chunk_index, local_id) → real id before resolving edges.
    result = {"knowledge_nodes": [], "problem_nodes": [], "edges": []}
    k_name_to_id: dict[str, str] = {}        # normalized name → real knowledge id (dedup)
    local_to_final: dict[tuple[int, object], str] = {}
    k_counter = 0
    p_counter = 0

    for ci, partial in enumerate(partials):
        for node in partial.get("knowledge_nodes", []):
            name = node.get("name", "").strip()
            if not name:
                continue
            local = node.get("id")
            norm = name.lower()
            if norm in k_name_to_id:
                if local is not None:
                    local_to_final[(ci, local)] = k_name_to_id[norm]
                continue
            real_id = f"k_{doc_id}_{k_counter:03d}"
            k_counter += 1
            node["id"] = real_id
            node["doc_id"] = doc_id
            k_name_to_id[norm] = real_id
            if local is not None:
                local_to_final[(ci, local)] = real_id
            result["knowledge_nodes"].append(node)

        for node in partial.get("problem_nodes", []):
            local = node.get("id")
            real_id = f"p_{doc_id}_{p_counter:03d}"
            p_counter += 1
            node["id"] = real_id
            node["doc_id"] = doc_id
            if local is not None:
                local_to_final[(ci, local)] = real_id
            result["problem_nodes"].append(node)

    seen_e = set()
    for ci, partial in enumerate(partials):
        for edge in partial.get("edges", []):
            f_id = local_to_final.get((ci, edge.get("from")))
            t_id = local_to_final.get((ci, edge.get("to")))
            if not f_id or not t_id:
                continue
            key = (f_id, t_id, edge.get("relation", ""))
            if key in seen_e:
                continue
            seen_e.add(key)
            result["edges"].append({**edge, "from": f_id, "to": t_id})

    # Resolve problem→knowledge edges by name matching (best-effort, merged later)
    for node in result.get("problem_nodes", []):
        for kname in node.pop("tests_knowledge", []):
            for kn in result.get("knowledge_nodes", []):
                if _name_overlap(kname, kn["name"]):
                    result["edges"].append({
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

def query_graph(query: str, hops: int = 1, group: str = "default",
                node_kind: str = "all", brief: bool = False) -> dict:
    """Search graph for nodes matching query, return matched + N-hop neighbors.

    node_kind filters the returned nodes: "all" (default), "knowledge" (concepts only),
    or "problem" (problems only). The BFS seed always uses all node types — a query like
    "数字签名" matches the *concept*, and problems are reached via its tests/uses edges —
    so node_kind="problem" means "give me every problem connected to this concept" and
    raises the neighbor cap so a concept's full exam set comes back in one call.

    brief=True strips heavy fields (content/solution_brief) from returned nodes, leaving
    name/type/page/doc_id/section — use it when only navigation pointers are needed."""
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return {"matched": [], "neighbors": [], "hint": "图谱尚未建立，请先上传 PDF"}

    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)

    k_nodes = graph.get("knowledge_nodes", {})
    p_nodes = graph.get("problem_nodes", {})
    all_nodes = {**k_nodes, **p_nodes}
    edges = graph.get("edges", [])

    def _want(nid: str) -> bool:
        if node_kind == "knowledge":
            return nid in k_nodes
        if node_kind == "problem":
            return nid in p_nodes
        return True

    _BRIEF_KEEP = ("id", "name", "type", "page", "doc_id", "section")

    def _project(node: dict) -> dict:
        if not brief:
            return node
        return {k: node[k] for k in _BRIEF_KEEP if k in node}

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
    # BFS seed always spans all node types so concept hits can reach their problems;
    # node_kind only filters what's *returned*, below.
    matched_ids = set()
    matched_nodes = []
    top_unmatched = []
    for score, nid, node in scored[:10]:
        matched_ids.add(nid)
        if _want(nid):
            matched_nodes.append(_project(node))
    for score, nid, node in scored[10:20]:
        top_unmatched.append(node.get("name", ""))

    if not matched_ids:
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
                    if _want(neighbor_id):
                        neighbors.append({
                            "node": _project(all_nodes[neighbor_id]),
                            "edge": edge,
                            "source_node_id": nid,
                        })
        frontier = next_frontier
        if not frontier:
            break

    # Reverse lookup (node_kind="problem") returns a concept's full exam set, so don't
    # clip it to the default 30 the way a mixed neighborhood is clipped.
    nb_limit = 100 if node_kind == "problem" else 30
    return {
        "matched": matched_nodes,
        "neighbors": neighbors[:nb_limit],
    }


# ── LLM-based problem→knowledge linking (semantic, runs on the full graph) ────

LINK_PROMPT = """你是知识图谱连边助手。下面给你一份【知识点清单】和一批【题目】。
请判断每道题考察了清单中的哪些知识点。

严格输出 JSON，不要任何额外文字：
{
  "links": [
    {"problem_id": "题目ID", "knowledge": ["知识点名称", ...]}
  ]
}

规则：
- knowledge 里的名称必须严格来自【知识点清单】，逐字照抄，不要自创或改写。
- 只选这道题真正考察/直接用到的核心知识点，通常 1-4 个；宁缺毋滥，不要把题目里偶然出现的词都列上。
- 像"密钥""算法"这类过于宽泛、几乎每题都涉及的词，只有当它确实是这道题的考察重点时才选。
- 题目若无明确考点（如纯客观题答案串），links 里可不包含它。

【知识点清单】
{KNOWLEDGE_LIST}

【题目】
{PROBLEMS}
"""


async def link_problems_llm(group: str, batch_size: int = 12) -> dict:
    """Semantic problem→knowledge linking over the FULL group graph. Replaces text-
    containment matching: feeds the LLM each problem plus the global concept-name list
    and lets it judge what each problem tests. Returns stats incl. token usage."""
    if not LLM_AVAILABLE:
        return {"ok": False, "reason": "LLM 不可用"}

    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return {"ok": False, "reason": "图谱未建立"}

    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)
    k_nodes = graph.get("knowledge_nodes", {})
    p_nodes = graph.get("problem_nodes", {})
    if not k_nodes or not p_nodes:
        return {"ok": False, "reason": "缺少知识点或题目节点"}

    # name → knowledge id (first occurrence wins, mirrors merge dedup)
    name_to_id: dict[str, str] = {}
    for kid, kn in k_nodes.items():
        nm = kn.get("name", "").strip()
        if nm and nm not in name_to_id:
            name_to_id[nm] = kid
    knowledge_list = "、".join(name_to_id.keys())

    from .llm import get_text_client
    client = get_text_client()

    plist = list(p_nodes.items())
    new_edges: list[dict] = []
    prompt_tok = 0
    completion_tok = 0
    matched_problems = 0

    for start in range(0, len(plist), batch_size):
        batch = plist[start:start + batch_size]
        prob_text = "\n".join(
            f"[{pid}] {pn.get('name','')}：{pn.get('content','')[:120]}"
            for pid, pn in batch
        )
        prompt = (LINK_PROMPT
                  .replace("{KNOWLEDGE_LIST}", knowledge_list)
                  .replace("{PROBLEMS}", prob_text))
        try:
            resp = await client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=OPENAI_MAX_TOKENS,
            )
        except Exception as e:
            print(f"[连边] 批次 {start} 失败: {e}", file=sys.stderr, flush=True)
            continue

        if resp.usage:
            prompt_tok += resp.usage.prompt_tokens or 0
            completion_tok += resp.usage.completion_tokens or 0
        parsed = _parse_json(resp.choices[0].message.content or "")
        if not parsed:
            continue

        valid_pids = {pid for pid, _ in batch}
        for link in parsed.get("links", []):
            pid = link.get("problem_id", "")
            if pid not in valid_pids:
                continue
            rel = "tests" if p_nodes[pid].get("type") == "exam" else "uses"
            hit = False
            for kname in link.get("knowledge", []):
                kid = name_to_id.get(kname.strip())
                if kid:
                    new_edges.append({"from": pid, "to": kid, "relation": rel, "note": kname})
                    hit = True
            if hit:
                matched_problems += 1

    # Replace any existing problem-edge with the LLM verdict
    pid_set = set(p_nodes)
    kept = [e for e in graph.get("edges", [])
            if not (e["from"] in pid_set or e["to"] in pid_set)]
    graph["edges"] = kept + new_edges

    with open(graph_path, "w", encoding="utf-8") as f:
        json.dump(graph, f, ensure_ascii=False, indent=2)

    return {
        "ok": True,
        "problems": len(p_nodes),
        "matched_problems": matched_problems,
        "new_edges": len(new_edges),
        "prompt_tokens": prompt_tok,
        "completion_tokens": completion_tok,
        "total_tokens": prompt_tok + completion_tok,
    }


# ── Importance ranking ────────────────────────────────────────────────────────

# Edge-type weights for knowledge-node importance. Exam linkage dominates: a concept
# that has been tested is what a student should recall first. Prerequisite/derivation
# edges (structural backbone) come next; generic relatedness counts least.
EDGE_WEIGHTS = {
    "tests": 3.0,      # exam problem → knowledge (highest: it was on a test)
    "uses": 2.0,       # example/homework → knowledge
    "precedes": 2.0,   # prerequisite chain
    "derives": 2.0,    # derivation chain
    "relates": 1.0,    # generic association
    "contrasts": 1.0,  # easily-confused pair
}


def rank_knowledge(group: str) -> list[tuple[str, float]]:
    """Rank knowledge nodes by weighted degree. Returns [(node_id, score)] desc."""
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return []
    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)

    k_nodes = graph.get("knowledge_nodes", {})
    score: dict[str, float] = {nid: 0.0 for nid in k_nodes}
    for edge in graph.get("edges", []):
        w = EDGE_WEIGHTS.get(edge.get("relation", ""), 1.0)
        for nid in (edge.get("from"), edge.get("to")):
            if nid in score:
                score[nid] += w
    return sorted(score.items(), key=lambda x: -x[1])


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

    # Top knowledge by weighted degree (exam linkage weighted highest), same ranking
    # the skeleton uses, so 概要 and 骨架 agree on what counts as "core".
    ranked = rank_knowledge(group)
    top_names = [k_nodes[nid]["name"] for nid, _ in ranked[:top_n] if nid in k_nodes]

    return {
        "exists": True,
        "knowledge_count": len(k_nodes),
        "problem_count": len(p_nodes),
        "edge_count": len(edges),
        "top_knowledge": top_names,
    }


# ── Graph skeleton for system prompt ─────────────────────────────────────────

def get_graph_skeleton(group: str, max_nodes: int = 300, assoc_top_n: int = 50) -> str:
    """Return a compact text outline of the knowledge system: concept names grouped
    by document → section. Names only (no content), so the LLM sees the whole
    structure upfront and can jump straight to read_pages instead of repeatedly
    calling query_graph/search to discover what exists.

    For the top `assoc_top_n` concepts (by weighted degree), append their associations
    inline — related exam-problem pages and prerequisite/related concept names — so the
    model can "recall" the knowledge web for core concepts without any tool call. This
    is the pre-loaded associative layer; non-core concepts stay as bare names to bound
    token cost (option C)."""
    dirs = get_dirs(group)
    graph_path = dirs["index"].parent / "graph.json"
    if not graph_path.exists():
        return ""

    with open(graph_path, "r", encoding="utf-8") as f:
        graph = json.load(f)

    k_nodes = graph.get("knowledge_nodes", {})
    if not k_nodes:
        return ""
    p_nodes = graph.get("problem_nodes", {})
    edges = graph.get("edges", [])

    # Top-N core concepts get inline associations; build their adjacency only.
    assoc_ids = {nid for nid, _ in rank_knowledge(group)[:assoc_top_n]}
    exam_pages: dict[str, set[int]] = {nid: set() for nid in assoc_ids}
    related: dict[str, list[str]] = {nid: [] for nid in assoc_ids}
    if assoc_ids:
        for edge in edges:
            rel = edge.get("relation", "")
            f_, t_ = edge.get("from"), edge.get("to")
            for nid, other in ((f_, t_), (t_, f_)):
                if nid not in assoc_ids:
                    continue
                if rel in ("tests", "uses") and other in p_nodes:
                    pg = p_nodes[other].get("page", 0) or 0
                    if pg:
                        exam_pages[nid].add(pg)
                elif rel in ("precedes", "derives", "relates") and other in k_nodes:
                    nm = k_nodes[other].get("name", "")
                    if nm and nm not in related[nid]:
                        related[nid].append(nm)

    def _assoc_suffix(nid: str) -> str:
        if nid not in assoc_ids:
            return ""
        parts = []
        pages = sorted(exam_pages.get(nid, set()))[:6]
        if pages:
            parts.append("考题p." + ",".join(str(p) for p in pages))
        rel_names = related.get(nid, [])[:5]
        if rel_names:
            parts.append("↔" + "、".join(rel_names))
        return "[" + " ".join(parts) + "]" if parts else ""

    # Group knowledge node names by doc_id → section, preserving page for navigation
    from .indexer import get_map
    map_data = get_map(group) or []
    doc_names = {d["doc_id"]: d["filename"] for d in map_data}

    grouped: dict[str, dict[str, list[tuple[int, str, str]]]] = {}
    for nid, node in k_nodes.items():
        did = node.get("doc_id", "?")
        section = node.get("section", "") or "（未分章）"
        page = node.get("page", 0) or 0
        grouped.setdefault(did, {}).setdefault(section, []).append((page, node.get("name", ""), nid))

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
            for page, name, nid in items:
                if count >= max_nodes:
                    truncated = True
                    break
                label = f"{name}(p.{page})" if page else name
                suffix = _assoc_suffix(nid)
                if suffix:
                    label += " " + suffix
                names.append(label)
                count += 1
            if names:
                lines.append(f"  {section}: " + "、".join(names))
            if truncated:
                break

    header = ("（核心概念后用 [考题p.X=相关考题页码 ↔关联/前置概念] 标注，"
              "可据此直接联想，无需检索）\n")
    skeleton = header + "\n".join(lines)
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
