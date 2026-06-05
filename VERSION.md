# 版本历史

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
