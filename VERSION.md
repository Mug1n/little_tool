# 版本历史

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
