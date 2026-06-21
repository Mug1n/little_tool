# 版本历史

## v0.9.3 (2026-06-21)

### 修复
- **超大尺寸扫描件 OCR 静默失败 → 图谱为空**：部分扫描 PDF 的 MediaBox 异常巨大（如 5100×7002 pt，等于扫描图原始像素数当作点数），`backend/ocr.py` `_render_page` 原固定按 `OCR_DPI=200`（scale=200/72≈2.78）渲染，单页达 1.4 万×1.9 万≈2.76 亿像素，超出 Pillow `DecompressionBombError` 上限（约 1.79 亿像素）抛异常；该异常被 `ocr_pdf` 的 `try/except` 吞掉，三页全部退化为空字符串缓存进 `{doc_id}_ocr.json`，下游图谱抽取拿到空文本，既不生成 `{doc_id}_graph.json` 也无任何节点。新增 `OCR_MAX_PIXELS=40_000_000`，`_render_page` 渲染前按页面尺寸夹紧 scale（`scale *= (OCR_MAX_PIXELS/pixels)**0.5`），使输出像素不超上限——既绕开炸弹保护又顺带降采样加速 OCR。已上传的此类文档可在「图谱修复」面板重建以重新 OCR + 抽取。
- **图谱修复未清 OCR 缓存导致修不好**：`backend/main.py` `/api/graph/rebuild` 原只删 `{doc_id}_graph.json`，但 `ocr_pdf` 命中 `{doc_id}_ocr.json` 缓存就直接返回——此前 OCR 失败的文档残留空 `_ocr.json`，重建时仍读到空文本，永远修不出图谱。改为重建前一并删除 `_ocr.json`/`_text.json`，强制重新渲染 + OCR。

## v0.9.2 (2026-06-21)

### 修复
- **大文档图谱抽取被截断（整本书只覆盖前 ~30-60 页）**：`backend/graph.py` `extract_graph_for_doc` 原按字符切块且**硬上限 3 块**（≈ 前 5.8 万字符），200 页书等大文档的后 80%+ 内容根本不进图谱，骨架只反映开头。改为**按页分块、无块数上限**，全文都参与抽取。
- **跨块节点 id 撞车（边接错）**：原多块合并时各块沿用 LLM 局部 id（如 `k_001`），不同块的同名局部 id 在 id 重分配时相互覆盖，导致边连到错误节点。改为按 `(块序号, 局部id)` 命名空间映射到真实 id 后再解析边，并按名称去重知识点、去重边。

### 变更
- **图谱分块对齐 TOC 章节 + 并发抽取**：`backend/graph.py` 新增 `GRAPH_CHUNK_SIZE=20000`、`GRAPH_CHUNK_CONCURRENCY=4`。分块时优先在 TOC 章节起始页（读取 `{doc_id}.json` 缓存的 `toc[].page`）断开，单块再受 `GRAPH_CHUNK_SIZE` 上限约束；无可用 TOC 时退化为纯按大小切（仍无块数上限）。各块用 `asyncio.Semaphore(4)` 限流并发抽取（原为串行），大文档抽取更快。重建路径（`/api/graph/rebuild`）会先删旧图谱缓存 + 重建 TOC，故已上传的大文档可在「图谱修复」面板重建以应用新分块。

### 新增
- **数学公式渲染（KaTeX）**：`frontend/index.html` 引入 KaTeX 0.16.9 CSS/JS（cdnjs CDN）；`frontend/app.js` 新增 `renderMarkdownWithMath()`，在 `marked.parse` **之前**用占位符（`KXMATH{i}MATHKX`）保护 LaTeX 公式，解析完成后再用 `katex.renderToString` 渲染，避免 marked 把公式中的 `_`/`*`/`\\` 当作 markdown 语法破坏。支持 `$...$`、`$$...$$`、`\(...\)`、`\[...\]` 四种分隔符（行内/块级），渲染失败时降级为 `<code>` 原文。聊天气泡（`renderChatBubbleContent` 的正文与思考过程）与笔记预览（`renderMarkdownToPreview`）两处接入。
- **公式溢出样式**：`frontend/style.css` 新增 `.katex-display` 横向滚动，避免块级公式撑破窄栏。
- **笔记防抖自动保存**：`frontend/app.js` 新增 `scheduleAutoSave()`/`flushAutoSave()`/`saveNoteOnExit()` 与 `state.noteDirty`/`state.autoSaveTimer`。编辑器 `input` 事件触发防抖（`AUTOSAVE_DELAY=1500ms`）静默保存，状态栏提示「✓ 已自动保存」。切换笔记（`noteSelector` change）、切换分组（`group-selector` change）、新建笔记（`btn-new-note`）前先 `await flushAutoSave()` 立即落盘当前笔记，避免防抖未触发时丢失刚输入的内容；删除笔记时清除脏标记与定时器，防止挂起的保存把文件重新写回。关闭/刷新页面（`beforeunload`）用 `navigator.sendBeacon` 兜底保存（普通 fetch 在卸载时会被中断）。`saveNote()` 增加 `auto` 参数复用同一保存逻辑并清除脏标记，`loadNote()` 载入后重置脏标记。
- **笔记备份数量上限**：`backend/main.py` 新增 `_prune_note_backups()` 与 `MAX_NOTE_BACKUPS=10`，`write_note` 每次生成 `.bak` 后按 mtime 仅保留该笔记最近 10 份备份，删除更旧的。避免自动保存开启后 `backup/` 无限膨胀（按笔记前缀 glob，不影响其他笔记的备份）。

### 新增
- **题目→知识点语义连边（图谱"联想能力"落地）**：`backend/graph.py` 新增 `link_problems_llm(group, batch_size=12)`，在**完整合并图谱**上分批把"题目 + 全局知识点名清单"交给 LLM，由其判断每道题考察哪些知识点，重建 `tests`（考试题）/`uses`（作业/例题）边。取代此前的同文档名字匹配——原方案下试卷文档只产题目不产知识点，导致 305 个题目节点全部成为孤岛（0 条边）。密码学组实测：289/305 题连上、Top20 全为真考点（LFSR、ElGamal、抗碰撞…），一次性约 18.6 万 token。
- **加权度数重要性排序**：`backend/graph.py` 新增 `EDGE_WEIGHTS` 与 `rank_knowledge(group)`，按边类型加权计算知识点重要性（`tests`=3 最高，`uses`/`precedes`/`derives`=2，`relates`/`contrasts`=1）。考过的概念排序最靠前，解决纯度数下"密钥"等通用词被无差别连边而霸榜的噪声问题。
- **核心概念预装联想（骨架方案 C）**：`get_graph_skeleton()` 新增 `assoc_top_n=50` 参数，对加权排行 Top-N 的核心概念在骨架内联标注 `[考题p.X ↔关联/前置概念]`（考题页码 + precedes/derives/relates 概念名），其余概念仅列名字。模型开局即"认识"核心概念的知识网，约 2.7K token（较纯名字骨架 +30%），避免全量联想（~9.5K token）的长上下文注意力稀释。

### 变更
- **入库/重建自动连边**：`backend/main.py` 上传流程（`_stream`）与 `/api/graph/rebuild` 在 `merge_graph` 后，若图谱含题目节点则自动 await `link_problems_llm`，并 yield `linking` 进度事件。追加讲义后旧题目会重新连上新概念。新增 `_load_graph(group)` 读取连边后的图谱（不能再 `merge_graph`，否则覆盖语义边）。
- **图谱概要口径对齐**：`get_graph_summary` 的 `top_knowledge` 改用 `rank_knowledge` 加权结果，与骨架核心概念判定一致。
- **query_graph 反查考题 + 返回控噪**：`backend/graph.py` `query_graph()` 新增 `node_kind`（all/knowledge/problem）与 `brief` 参数。`node_kind='problem'` 以概念名作种子、顺 `tests`/`uses` 边反查该概念关联的全部考题（题目邻居上限放宽至 100，不再被默认 30 截断），模型一次取回整组带正文的题目，省去逐子词反复查询；`brief=True` 仅返回名称/页码等导航字段、省略题目正文与解法以节省篇幅。BFS 种子仍跨全类型（保证概念命中可达其题目），`node_kind` 只过滤返回。`backend/llm.py` 同步更新 query_graph 工具定义与执行传参。

## v0.8.1 (2026-06-21)

### 修复
- **复杂问题被轮次上限截断（软刹车未生效）**：`backend/llm.py` `chat_stream()` 中 v0.8.0 引入的 `force_answer` 软刹车实为死代码——变量初始化为 `False` 后再无任何位置将其置 `True`，真正限制工具调用的仍是硬轮次上限（问答 10 / 编辑 15）。导致正当需要多步检索的复杂问题撞满轮次、走到「已达到最大工具调用轮次」而无答案输出。
  - 修复：循环每轮工具执行后，当 `duplicate_hits >= 3`（累计重复/全已读调用）才置 `force_answer = True`，下一轮撤掉 tools 强制作答。限制因素由"轮数"改为"重复度"。
  - 配套：`max_turns` 上调为问答 20 / 编辑 30，仅作安全上限；无重复的真实探索不再被截断。system prompt 的「工具调用预算」小节改写为「工具调用约定」，说明复杂问题可多次检索、仅重复查询会被打断。
- **撞满轮次必出回答（兜底作答）**：`chat_stream()` 循环结束处原先只输出"已达到最大工具调用轮次"警告便 `done`，用户拿不到答案。改为：轮次用尽后撤掉 tools 再请求一次 LLM，强制其基于已有工具结果直接作答。同时覆盖 `duplicate_hits` 在最后一轮才达阈值（`force_answer` 已置位但循环已结束）的边界情况。

## v0.8.0 (2026-06-20)

### 修复
- **图谱抽取严重欠抽（根因修复）**：`backend/graph.py` 的 `LECTURE_EXTRACT_PROMPT` 原有"忽略标题、目录、废话段落"规则，导致面对稀疏图片型 PPT（每页仅标题级文字）时，LLM 把"完善保密性""一次一密""唯一解距离"等核心概念页当标题丢弃。改为"逐页提取、页标题即核心概念、宁可多抽不可漏抽"，并明确只跳过目录/致谢/水印页。重跑密码学全部 37 个文档后知识节点 533→812，此前缺失的核心概念全部进入骨架。
  - 现象：用户问"完善保密性 vs 计算安全性、穷举破解一次一密"时，模型扫骨架找不到概念 → 被迫 query_graph → 召回带噪 → 换近义词反复检索 → 撞满轮次无答案。
  - 修复后端到端：同一问题仅 2 次 read_pages 即给出 824 字带来源引用的完整答案。

### 变更
- **检索循环软刹车**：`backend/llm.py` `chat_stream()` 移除"重复 3 次硬中断 return"（会导致模型连答案都来不及输出），改为重复累积到阈值时，下一轮**撤掉 tools 并提示模型立即作答**（force_answer），保证用户始终能拿到回答。
- **已读页面地图注入**：循环每轮把各文档已读页号汇总（`_fmt_page_ranges` 折叠为区间）注入 system prompt 的「本次已读页面」小节，让模型在发起请求前就知道哪些页读过，从源头减少重叠重读。

## v0.7.3 (2026-06-20)

### 新增
- **知识体系骨架预注入**：`backend/graph.py` 新增 `get_graph_skeleton()`，按「文档 → 章节 → 概念名(页码)」聚合全部知识点（仅名称不含 content，默认上限 300 节点，约 5KB），在 `backend/llm.py` `chat_stream()` 中注入 system prompt 的「知识体系骨架」小节。LLM 开局即掌握知识全貌，可直接 `read_pages(doc_id, page)` 钻取原文，不必反复 `query_graph` 试探节点。

### 变更
- **检索流程改为骨架优先**：`SYSTEM_PROMPT` 第 3 条规则重写——骨架命中的概念直接 `read_pages`，仅在骨架未收录、需题目/跨文档关系、或图谱未命中时才 `query_graph`/`search`。
- **图谱概要去除高频节点列表**：`get_graph_summary` 的 `top_knowledge` 不再注入 prompt（已被骨架取代），仅保留节点/边计数。

### 修复
- **`read_pages` 重叠范围重读**：`backend/indexer.py` `read_pages()` 新增 `seen_pages` 参数（按 doc_id 记录本轮对话已返回的页号）。模型渐进加宽窗口（如 `5-15`→`5-20`→`7-30`）时，重叠页不再重复返回正文，仅列新增页并提示"第 X 页此前已读"；整段都已读过则返回"请勿重复读取"提示。`backend/llm.py` 为每个 doc_id 维护 `seen_pages` 集合并传入；`read_pages` 因此移出精确缓存集（改由页级去重接管），其"全部已读"响应计入 `duplicate_hits`。
- **工具调用重复检索**：`backend/llm.py` `chat_stream()` 的循环检测从「整轮签名连续 3 次相同」改为「单次调用(工具名+参数)级缓存去重」。重复的 `search`/`query_graph`/`list_notes` 调用直接返回缓存结果并附提示，不再真正执行；累计重复（含 `read_pages` 全已读）3 次则提前终止。原检测因每轮参数微变而从不触发，导致同一查询执行十余次、逼近轮次上限。

## v0.7.2 (2026-06-20)

### 变更
- **告知 agent 工具调用预算**：`backend/llm.py` `chat_stream()` 将 `max_turns`（问答 10 轮 / 编辑 15 轮）提前计算并注入 system prompt 的「工具调用预算」小节，让模型自行规划检索步骤、减少重复或无效查询；循环内复用同一变量。

## v0.7.1 (2026-06-20)

### 新增
- **资料管理界面**：工具栏新增「📁 资料」按钮，打开独立弹窗集中管理当前分组的全部文档，支持增删改查：
  - **改文件名**：点击文件名重命名（仅改 manifest 显示名，物理文件不动）
  - **改类型**：下拉切换讲义/资料/作业题/试卷；跨阵营（知识⇄试卷）自动删旧图谱缓存并触发重提取，同阵营仅改 manifest
  - **移动分区**：下拉选择目标分组，连同 PDF 与各类缓存迁移
  - **删除**：删除文档及其全部缓存
  - 后端新增 `PATCH /api/documents/{doc_id}`（改名/改类型，跨阵营返回 `need_reextract`）；移动/删除复用 `POST /api/documents/{doc_id}/move`、`DELETE /api/documents/{doc_id}`；重提取复用 `POST /api/graph/rebuild`（SSE）
  - 前端 `app.js` 新增 `loadDocManageList` 及 `moveDoc`/`deleteDoc`/`updateDoc`/`rebuildDocGraph` 等函数
- **文档移动分组**：可把当前文档连同 PDF、分页/TOC 缓存、单文档图谱缓存、OCR 缓存一起迁移到其他分组，并自动重建两边的合并图谱
  - 后端新增 `POST /api/documents/{doc_id}/move`（搬移 `pdfs/{doc_id}.pdf`、`index/{doc_id}.json`、`index/{doc_id}_graph.json`、`index/{doc_id}_ocr.json`，迁移 manifest 条目并更新 `file_path`）
- **删除文档**：删除当前文档及其全部缓存（PDF/索引/图谱/OCR），确认后执行并重建合并图谱
  - 后端新增 `DELETE /api/documents/{doc_id}`

### 变更
- 工具栏临时加的「移动到…」「🗑」按钮已移除，移动/删除功能统一收进「📁 资料」管理弹窗

### 修复
- **API 连接失败**：`.env` 的 `OPENAI_BASE_URL` 补上缺失的 `/v1` 后缀，修复请求打到错误路径导致的连接错误
- **图谱提取断连**：`extract_graph_for_doc._extract_chunk` 改为流式调用（`stream=True`）并累积内容，避免中转代理对长耗时非流式请求 `Server disconnected`；补充 `max_tokens` 限制与最多 3 次退避重试

---

## v0.7.0 (2026-06-17)

### 新增
- **多笔记管理**：笔记从单文件改为下拉选择，支持新建/重命名/删除（删除与重命名前自动备份到 `.backup/`）
  - 后端新增 `GET /api/notes`（列出笔记）、`DELETE /api/notes/{name}`、`PATCH /api/notes/{name}`（重命名）
  - agent 新增 `list_notes` / `read_note` 工具，可参考其他笔记内容；当前打开笔记返回内存版本（含未保存编辑）
- **编辑模式**：对话面板新增"编辑模式"，agent 可直接通过 `edit_note` 工具改写当前笔记，前端实时同步（`note_update` 事件）
- **图谱修复面板**：工具栏新增"🔧 图谱"按钮，弹窗按文档显示图谱状态（正常/空/缺失/损坏），可勾选后流式重建并自动合并
  - 后端新增 `GET /api/graph/status`、`POST /api/graph/rebuild`（SSE 流式）
- **新文档类型**：上传类型新增"资料"（material，参与知识抽取）和"作业题"（homework，参与试卷检索）
- **PDF 翻页增强**：左右点击区翻页 + 滚轮到边界自动翻页
- **截图体验增强**：插入截图改为下拉菜单（剪贴板粘贴 / 最近截图缓存 / 选择文件），支持全页 Ctrl+V 粘贴图片
- **图片灯箱**：笔记预览中点击图片可全屏查看
- **资源服务**：新增 `GET /api/assets/{name}`，预览图片经后端按 group 提供

### 变更
- **分词检索**：`search_keyword` 和 `query_graph` 改为基于 jieba 的 token 级匹配并按命中数打分排序，无结果时返回提示（`requirements.txt` 新增 `jieba`）
- `search_keyword` 返回结构由 list 改为 `{results, hint}`
- agent 工具循环加入重复调用检测（连续 3 轮相同调用自动终止），最大轮次提升（edit 15 / 其他 10）
- `chat_stream` 新增 `note_name` 参数；system prompt 注入当前笔记名与笔记参考说明
- `extract_graph_for_doc` 支持超长文本分块抽取（最多 3 块，重叠 1000 字）并合并去重；失败时打印诊断日志
- `read_pages` 文档不存在时返回可用 doc_id 列表；讲义大纲注入 doc_id
- 新增 `OPENAI_MAX_TOKENS` 配置项（默认 16384）
- `/api/chat` 包裹 `safe_stream`，流式异常转为 `error` 事件返回
- 前端聊天工具调用显示成功/失败状态；请求加 5 分钟超时

### 修复
- **代理密钥泄露**：`.env.example` 中的真实 API key 替换为占位符，并清理 git 历史
- **代理字符崩溃**：PDF 抽取/片段生成对孤立代理字符（如数学符号 `\ud835`）做 `errors="replace"` 清洗，避免后续 JSON 编码崩溃
- 索引/TOC 缓存读取失败（JSON/Unicode 解码错误）时自动删除损坏缓存重建
- 修正 `build_toc_map` 中 `needs_vl` 误用 `pages` 应为 `pages_meta`

---

## v0.6.0 (2026-06-05)

### 变更
- **对话响应速度优化**：精简 system prompt、减少工具调用轮次
- 试卷不再全文注入 system prompt，改为 agent 用 `search()` 按需检索
- L0 地图改为紧凑格式（文档名+页数+顶层章节标题，去掉 snippet）
- 知识图谱摘要（节点数、高频知识点）预注入 system prompt，简单图谱问题无需调工具
- 移除 `get_map` 工具（system prompt 已常驻紧凑地图，减少一轮 round-trip）
- `search` 工具描述更新，明确同时搜讲义和试卷
- `chat_stream` 签名变更：移除 `exam_contexts` 参数，新增 `use_exams` 标志
- `backend/graph.py` 新增 `get_graph_summary()` 函数

---

## v0.5.0 (2026-06-05)

### 新增
- **OCR 文字识别**：上传图片型 PDF（PPT 导出）时自动触发 OCR，基于 PyMuPDF 渲染 + RapidOCR（ONNX Runtime），中文识别效果好
- **VL 视觉分析工具**：`view_page_image` agent 工具实际调用 VL 模型分析页面内容，支持图表/公式/复杂排版理解
- **OCR 缓存**：结果缓存到 `index/{doc_id}_ocr.json`，避免重复识别
- **上传面板关闭按钮**：进度面板右上角新增 × 按钮

### 变更
- `backend/ocr.py` — 新建，OCR 核心模块（PDF→图片渲染 + RapidOCR + 缓存）
- `backend/pdf_utils.py` — 新增 `extract_text_with_ocr()`；修正 `needs_vl` 逻辑（`or` → `and`）
- `backend/indexer.py` — `read_pages`/`search_keyword`/`get_exam_texts` 全部支持 OCR fallback
- `backend/main.py` — 上传流程集成 OCR 步骤 + SSE `ocr` 事件 + `ocr_used` 字段
- `backend/llm.py` — `view_page_image` 改为实际调用 VL 模型；`vision_analyze` 支持 base64 输入
- `frontend/index.html` — 上传面板新增关闭按钮
- `frontend/app.js` — 新增 `ocr` 步骤标签 + 关闭按钮事件
- `frontend/style.css` — 关闭按钮样式
- `requirements.txt` — 新增 `PyMuPDF>=1.25.0`、`rapidocr-onnxruntime>=1.2.0`

---

## v0.4.0 (2026-06-05)

### 新增
- **多文件上传进度显示**：上传多个 PDF 时弹出浮动进度面板，逐文件显示处理阶段（上传→提取文本→构建索引→图谱抽取→完成）
- 后端 `/api/upload` 改为 SSE 流式响应，实时推送每个处理步骤
- 前端使用 `fetch` + `ReadableStream` 解析 SSE 事件流
- 全部文件处理完毕后自动收起面板、刷新文档列表

### 变更
- `backend/main.py` — upload_pdf 端点改为 StreamingResponse（text/event-stream），分步 yield 进度事件
- `frontend/index.html` — 新增上传进度面板容器（#upload-progress-panel）
- `frontend/app.js` — 重写上传逻辑，新增 SSE 流读取、进度面板渲染函数
- `frontend/style.css` — 新增进度面板浮层样式

---

## v0.3.0 (2026-06-02)

### 新增
- **轻量 Graph RAG**：逐文档 LLM 抽取两层图谱（知识节点 + 题目节点），同 group 合并去重，支持 BFS 查询
- **`query_graph` agent 工具**：对话中可查询跨文档概念关联（"XX 被哪些题考过""A 和 B 什么关系"）
- 题目节点分三类：`homework`（作业题）、`example`（例题）、`exam`（考试原题）
- 图谱边类型：precedes/derives/relates/contrasts（知识间）、tests/uses（题目→知识）

### 变更
- `backend/graph.py` — 新建，实体抽取、图谱合并、BFS 查询
- `backend/llm.py` — 新增 `query_graph` tool；系统提示更新
- `backend/main.py` — upload 后自动抽取图谱；新增 `GET /api/graph`
- `frontend/app.js` — 上传状态显示图谱抽取摘要

---

## v0.2.0 (2026-06-02)

### 新增
- **数据分区**：按 group（课程/科目）隔离，`data/{group}/` 各自独立 pdfs/notes/index/manifest
- **渐进式披露补完**：L0 地图常驻 system prompt；TOC 条目附带文本片段；L2 邻接自动扩展
- API：`GET/POST /api/groups` 列出/创建 group；所有 API 加 `?group=` 参数
- 前端 group 选择器 + 新建按钮
- 首次运行自动迁移旧扁平 `data/` 到 `data/default/`

### 变更
- `backend/config.py` — 目录函数化（`get_dirs`/`ensure_dirs`/`list_groups`）
- `backend/indexer.py` — 全部函数加 `group`；`read_pages` 加 `expand` 邻接
- `backend/pdf_utils.py` — `build_toc_map` 参数化；新增 `_enrich_toc_with_snippets`
- `backend/main.py` — 所有路由加 `group` 参数
- `frontend/` — group 选择器 + API 调用全加 group

---

## v0.1.0 (2026-05-29)

### 初始版本
- 后端：FastAPI + pypdf + OpenAI SDK，8 个 API 端点
- PDF 文本抽取 + 三级索引回退（书签→启发式→VL）
- Agent 工具循环（get_map/read_pages/search/view_page_image）
- SSE 流式对话 + DeepSeek reasoning 适配
- 前端三栏布局：PDF.js 渲染 + 划词引用 + 框选截图 + MD 编辑器
- 文本/VL 模型分离配置（支持不同提供商）
- MD 写入自动备份 + diff 确认
