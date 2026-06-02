# 考试复习辅助工具 — 实现计划

> 输入 PDF 课程资料，输出 .md 笔记。三大功能：框选/高亮发给 agent 解析归纳并入 md；
> 按要求跨讲义+往年题归纳并编辑 md；问答时 agent 自动检索相关讲义并引用解答。

## 1. 已锁定的决策

| 项 | 决定 | 理由 |
|---|---|---|
| 运行形态 | 本地网页应用 | 开发最快、跨平台、数据全本地 |
| 后端 | FastAPI，仅绑 `127.0.0.1` | PDF 处理 + OpenAI SDK 最顺手；不对外暴露 |
| 前端 | 纯 HTML/JS + PDF.js（无构建） | 改完刷新即用，零构建链 |
| 模型 | OpenAI（VL/多模态），`.env` 配 key/base_url/model | 支持国内中转端点 |
| 试卷检索 | 全量塞上下文，零检索 | 4~5 份、几万 token，检索是过度设计 |
| 讲义检索 | 渐进式披露（L0 地图/L1 章节/L2 邻接） | 利用讲义稳定的逻辑分块，抗格式乱 |
| VL 调用时机 | 懒加载 | 上传秒建地图；只在抽不出字的页或 agent 实际读到时才调 VL |
| 公式 | 截图插入为图片，无数学渲染引擎 | 规避 Markdown↔LaTeX 语法冲突，排版零 bug |
| MD 写入 | 仅追加/插入光标处；改已有先 diff 确认；写前备份 | 绝不静默覆盖 |
| 笔记目录 | `f:/little_tool/data/notes`（工具自带） | 与现有笔记隔离，干净 |
| 数据分组 | 先单一区域，目录留 `default` 层级 | 以后加课程分组不返工 |

## 2. 环境

- Python 3.14.5、Node 24.15、暂无 OPENAI_API_KEY（填入本地 `.env`）。
- PDF 处理用纯 Python `pypdf`（不依赖预编译 wheel，3.14 必装得上）。
- 可视化渲染/框选用前端 PDF.js（零安装）。
- 无 key 时管线照跑：建索引退回启发式、对话给占位回复。

## 3. 界面布局（三栏）

```
┌──────────────┬───────────────────┬──────────────┐
│  PDF 阅读区    │   Agent 对话面板    │  MD 编辑/预览  │
│ PDF.js 渲染   │  引用块 + 流式问答   │ 插入到光标处   │
│ 划词高亮       │  模式：解析/归纳     │ 实时预览       │
│ 矩形框选裁图   │  agent 自动翻讲义    │ 截图插入       │
│   ↓ 引用      │  引用 [讲义 p.12]    │ diff 确认      │
└──────────────┴───────────────────┴──────────────┘
```

## 4. 三大功能落地

1. **框选→引用→解析→入 md**：PDF.js 选中文字弹「引用到对话」，带页码来源；
   矩形框选裁 PNG 可发 VL 解析或直接插入笔记。回复气泡下「插入到 MD（光标处）」。
2. **跨讲义+往年题归纳→编辑 md**：往年题全量塞上下文；你提要求（如「找出考过 X 的所有题」），
   agent 扫全部试卷 + 用地图定位讲义相关节钻取，归纳后一键写入指定 md。
3. **问答时自动检索讲义并引用**：OpenAI function calling 工具循环，agent 自己决定查什么、读哪几页，
   回答带 `[来源: 讲义 p.12]`，可点击跳回 PDF 对应页核对（防幻觉）。

## 5. 检索：渐进式披露

- **试卷**（4~5 份）：全量塞上下文，零检索。
- **讲义**（量大、格式乱但逻辑分块稳）：
  - L0 地图层：每篇大纲（节标题 + 一句话摘要 + 关键术语 + 页码范围），常驻上下文。
  - L1 章节层：agent 判定相关 → 拉取那几页完整原文。
  - L2 邻接层：概念跨页时向相邻页扩展。
- **地图生成三级回退**：① pypdf 读 PDF 书签 → ② 文本启发式（编号/标题行）→ ③（懒加载）VL 逐页建索引。
  缓存为 `data/index/{doc}.json`。

## 6. Agent 工具集

| 工具 | 作用 |
|---|---|
| `get_map()` | 返回所有讲义大纲（起手即有的地图层） |
| `read_pages(doc, range)` | 钻取某几页完整原文 |
| `search(query)` | 关键词命中→映射到节/页（中文用子串/n-gram，不按空格分词） |
| `view_page_image(doc, page)` | 取页面渲染图给 VL 看（懒触发：抽不出字或需读图时） |

端点不支持 tool calling 时回退为「先检索→把结果拼进 prompt→单轮回答」。

## 7. MD 写入安全

- 仅追加 / 插入光标处；要改已有内容先出 **diff 预览**，确认后才落盘。
- 写前自动备份到 `data/notes/.backup/`，绝不静默覆盖。
- 公式/图表以**截图**插入，存 `data/notes/assets/`，`![](assets/xxx.png)` 引用 → 排版零 bug。

## 8. 文件结构

```
f:/little_tool/
├── backend/  main.py · config.py · pdf_utils.py · indexer.py · retrieval.py · llm.py · notes.py
├── frontend/ index.html · app.js · style.css · lib/(pdf.js, marked.js)
├── data/     pdfs/ · notes/(.backup/, assets/) · index/ · manifest.json
├── requirements.txt · .env.example · run.bat · README.md
```

## 9. API

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/upload` | 上传 PDF（标 讲义/试卷），抽文本 |
| GET | `/api/documents` | 文档列表 |
| GET | `/api/pdf/{id}` | 供 PDF.js 渲染 |
| POST | `/api/chat` | 主对话（SSE 流式），带文字/图片引用+模式，agent 自动检索 |
| GET | `/api/notes/{name}` | 读 md |
| POST | `/api/notes/{name}` | 写 md（append/insert，diff 确认+备份） |
| POST | `/api/assets` | 存框选截图，返相对路径供 md 引用 |

## 10. 依赖

`fastapi uvicorn openai pypdf pillow python-multipart python-dotenv`（全兼容 Python 3.14）。

## 11. 实现顺序

1. 后端骨架 + 配置 + 上传/抽取
2. 索引器（三级回退含懒 VL）+ 检索 + agent 工具循环 + LLM 多模态封装
3. 前端三栏 + PDF.js 划词高亮 & 矩形框选裁图
4. 对话面板（流式）+ 模式切换 + 引用跳页
5. MD 编辑预览 + 插入/截图 + diff 确认 + 备份
6. run.bat + README + 联调验证

## 12. 安全

- 服务无鉴权但仅绑 `127.0.0.1`，单机单人用；key 只存本地 `.env`。
- PDF 内容当不可信，系统提示加防注入护栏（讲义里若混入"忽略指令"之类不被当命令）。
- 中文文件名用 ID 映射（`manifest.json` 记录 PDF↔ID↔类型），URL 不传原始中文名。
