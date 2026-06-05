# 考试复习辅助工具

将 PDF 课程资料转化为结构化 Markdown 笔记。

## 三大功能

1. **框选引用 → 解析 → 入笔记**：在 PDF 中划词或框选区域，引用到对话面板让 AI 解析归纳，一键插入笔记。
2. **跨讲义 + 往年题归纳**：上传往年试卷后，AI 自动扫全部试卷并结合讲义相关章节归纳知识点。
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
| OPENAI_API_KEY | API 密钥 | (必填) |
| OPENAI_BASE_URL | API 端点 | https://api.openai.com/v1 |
| OPENAI_MODEL | 文本模型 | gpt-4o |
| OPENAI_VL_MODEL | 多模态模型 | gpt-4o |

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
│   ├── main.py          FastAPI 应用，8 个 API 端点，CORS，manifest 管理
│   ├── config.py        配置加载 (.env)，目录函数化 (get_dirs/ensure_dirs/list_groups)，数据迁移
│   ├── llm.py           OpenAI SDK 封装，SSE 流式对话，Agent 工具循环 (5 个 tool)，VL 视觉分析
│   ├── indexer.py       渐进式检索：L0 地图 / L1 章节钻取 / L2 邻接扩展 / keyword search / 试卷全量载入，OCR fallback
│   ├── pdf_utils.py     pypdf 文本抽取 + OCR fallback，三级 TOC 回退（书签→启发式→VL），TOC 片段生成
│   ├── ocr.py           OCR 核心模块：PyMuPDF 渲染 PDF→图片，RapidOCR（ONNX）识别文字，JSON 缓存
│   └── graph.py         轻量 Graph RAG：逐文档 LLM 实体抽取，两层图谱（知识+题目）合并，BFS 查询
├── frontend/
│   ├── index.html       三栏布局：PDF 阅读区 / Agent 对话面板 / MD 编辑器
│   ├── app.js           核心逻辑：PDF.js 渲染翻页，划词引用，框选截图，SSE 流式聊天，
│   │                    引用跳页，MD 编辑/预览/分屏，diff 确认，group 切换，
│   │                    多文件上传进度面板（SSE 流式读取处理阶段，可关闭）
│   └── style.css        深色主题，三栏自适应，思考块折叠，上传进度浮层，完整 UI 样式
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

## 版本历史

详见 [VERSION.md](VERSION.md)
