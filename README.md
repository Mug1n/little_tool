# 考试复习辅助工具

将 PDF 课程资料转化为结构化 Markdown 笔记。

## 三大功能

1. **框选引用 → 解析 → 入笔记**：在 PDF 中划词或框选区域，引用到对话面板让 AI 解析归纳，一键插入笔记。
2. **跨讲义 + 往年题归纳**：上传往年试卷后，图谱自动用 LLM 把每道题语义连边到所考知识点，AI 据此归纳"某知识点考过哪些题"、"某考点关联哪些概念"，回答带精确试卷来源。
3. **问答自动检索讲义**：AI 用工具自动检索讲义，回答带 `[来源: 讲义 p.12]` 引用，可点击跳回 PDF 核对。

## 快速开始

1. 复制 `.env.example` 为 `.env`，填入 API key
2. 双击 `run.bat`
3. 上传 PDF 讲义/试卷
4. 选中 PDF 中的文字或区域，引用到对话面板
5. 问答或归纳后一键插入笔记

## 环境要求

- Python 3.11+ (推荐 3.14)
- 浏览器 (Chrome/Firefox/Edge)

## 手动运行

```bash
# 安装依赖
pip install -r requirements.txt

# 启动后端 (http://127.0.0.1:8765)
python -m backend.main

# 在浏览器中打开 frontend/index.html
```

## 配置 (.env)

| 变量 | 说明 | 默认 |
|---|---|---|
| OPENAI_API_KEY | 文本模型密钥 | (必填) |
| OPENAI_BASE_URL | 文本模型端点 | https://api.openai.com/v1 |
| OPENAI_MODEL | 文本模型 | gpt-4o |
| OPENAI_VL_API_KEY | 视觉模型密钥 | (复用文本 key) |
| OPENAI_VL_BASE_URL | 视觉模型端点 | (复用文本 url) |
| OPENAI_VL_MODEL | 视觉模型 | gpt-4o |
| OPENAI_MAX_TOKENS | 单次回复最大 token | 16384 |

支持国内中转端点 (如阿里云百炼等)，将 `OPENAI_BASE_URL` 和 `OPENAI_MODEL` 改为对应值即可。

## 安全

- 服务仅绑定 `127.0.0.1`，不对外暴露
- Key 仅存本地 `.env` 文件
- PDF 内容当不可信数据，系统提示含防注入护栏
- 笔记写入前自动备份到 `data/{group}/notes/.backup/`

## 项目结构详解

```
little_tool/
├── backend/
│   ├── main.py          FastAPI 应用，20 个 API 端点，CORS，manifest 管理，文档增删改查（移动/删除/改名改类型），图谱状态/重建
│   ├── config.py        配置加载 (.env)，目录函数化 (get_dirs/ensure_dirs/list_groups)，数据迁移
│   ├── llm.py           OpenAI SDK 封装，SSE 流式对话，Agent 工具循环 (7 个 tool)，重复调用检测，VL 视觉分析
│   ├── indexer.py       渐进式检索：L0 地图 / L1 章节钻取 / L2 邻接扩展 / jieba 分词 search / 试卷全量载入，OCR fallback
│   ├── pdf_utils.py     pypdf 文本抽取 + OCR fallback，三级 TOC 回退（书签→启发式→VL），TOC 片段生成，代理字符清洗
│   ├── ocr.py           OCR 核心模块：PyMuPDF 渲染 PDF→图片，RapidOCR（ONNX）识别文字，JSON 缓存
│   └── graph.py         轻量 Graph RAG：逐文档 LLM 实体抽取（页标题即核心概念，按 TOC 章节分块 + 并发抽取 + 全文覆盖无块数上限），两层图谱（知识+题目）合并，LLM 语义连边（题目→知识点 tests/uses），加权度数重要性排序，jieba 打分 BFS 查询（node_kind 反查概念全部考题 / brief 精简返回），知识体系骨架预注入（核心概念附考题/前置联想）
├── frontend/
│   ├── index.html       三栏布局：PDF 阅读区 / Agent 对话面板 / MD 编辑器，图谱修复弹窗，资料管理弹窗
│   ├── app.js           核心逻辑：PDF.js 渲染翻页（点击区/滚轮翻页），划词引用，框选截图，SSE 流式聊天，
│   │                    引用跳页，MD 编辑/预览/分屏/图片灯箱，多笔记管理，diff 确认，group 切换，
│   │                    资料管理（改名/改类型/移动/删除），截图下拉（剪贴板/缓存/文件），图谱修复面板，上传进度面板
│   └── style.css        深色主题，三栏自适应，思考块折叠，上传进度浮层，图谱修复/灯箱/截图下拉，完整 UI 样式
├── data/
│   └── {group}/          按课程/科目分区，各自独立
│       ├── pdfs/          上传的 PDF 文件
│       ├── notes/         笔记 .md 文件 + .backup/ 备份 + assets/ 截图
│       ├── index/         索引缓存 (*.json, *_graph.json, *_ocr.json)
│       ├── manifest.json  文档清单 (ID↔文件名)
│       └── graph.json     合并后的知识图谱
├── requirements.txt
├── .env.example
├── VERSION.md           版本历史
├── run.bat              一键启动脚本
├── plan.md              原始设计文档
└── README.md
```

## 笔记编辑器 (Markdown)

笔记编辑器基于 [marked.js](https://github.com/markedjs/marked) v14.1.4，支持标准 GFM (GitHub Flavored Markdown) 语法，并通过 [KaTeX](https://katex.org/) v0.16.9 渲染 LaTeX 数学公式。

### 支持的语法

| 语法 | 示例 |
|---|---|
| 标题 | `# H1` ~ `###### H6` |
| 加粗 | `**文字**` |
| 斜体 | `*文字*` |
| 删除线 | `~~文字~~` |
| 行内代码 | `` `code` `` |
| 代码块 | ` ```语言 ... ``` ` |
| 无序列表 | `- 项目` 或 `* 项目` |
| 有序列表 | `1. 项目` |
| 任务列表 | `- [x] 已完成` / `- [ ] 待办` |
| 表格 | `\| 列1 \| 列2 \|` + 分隔行 |
| 引用 | `> 引用文字` |
| 链接 | `[文字](url)` |
| 图片 | `![alt](path)` |
| 分割线 | `---` |
| 行内公式 | `$E=mc^2$` 或 `\(E=mc^2\)` |
| 块级公式 | `$$\int_a^b f(x)\,dx$$` 或 `\[...\]` |

> 公式在 markdown 解析前以占位符保护，避免下划线/星号/反斜杠被当作 markdown 语法破坏；聊天回答与笔记预览均支持。

### 项目特有用法

- **引用来源**：AI 回答自动生成 `[来源: 讲义文件名 p.页码]` 格式，可点击跳回 PDF
- **截图插入**：在 PDF 中框选区域后点击"插入截图"，自动插入 `![](assets/xxx.png)`
- **引用插入**：在 PDF 中划词后点击"直接插入笔记"，以引用块格式插入：
  ```
  > 引用自 讲义文件名 p.12
  > 选中的文字内容...
  ```
- **AI 归纳插入**：AI 生成的结构化笔记可一键插入到编辑器光标处；编辑模式下 AI 还可直接改写当前笔记（实时同步）
- **自动保存**：停止输入约 1.5 秒后静默保存（状态栏提示「✓ 已自动保存」）；切换笔记/分组、新建笔记前自动落盘当前内容，关闭页面时用 `sendBeacon` 兜底保存，无需手动点保存（`Ctrl+S` 仍可手动保存）。每次保存生成 `.bak` 备份，每个笔记仅保留最近 10 份

### 编辑器视图模式

- **编辑**：纯文本编辑
- **预览**：渲染后的 Markdown 预览
- **分屏**：左侧编辑 + 右侧实时预览

## 版本历史

详见 [VERSION.md](VERSION.md)
