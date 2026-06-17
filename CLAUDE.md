# 项目规范

## 版本记录

每次发布变更时，更新 `VERSION.md`：

- 格式：`## vX.Y.Z (YYYY-MM-DD)`
- 小节：`### 新增`（新功能）、`### 变更`（改动已有功能）、`### 修复`
- 描述要具体，列出涉及的文件和函数
- 置于文件顶部（最新版本在前）
- 版本号遵循语义化版本：MAJOR.MINOR.PATCH

## README 维护

`README.md` 需与功能同步更新：

- 新增/删除 API 端点时，更新项目结构说明
- 新增用户可见功能时，更新三大功能或快速开始
- 配置项变更时，更新配置表格
- 项目结构调整时，更新目录树

## Git 仓库维护

每次逻辑节点完成后，提交变更：

- commit message 使用中文，格式：`vX.Y.Z: 简短描述`
- `VERSION.md` 和 `README.md` 随代码一起提交
- 分支命名：`dev/功能描述` 或 `fix/问题描述`
- 主分支 `main`，开发在功能分支上进行
- `.gitignore` 已排除 `.env`、`data/`、`__pycache__/`、`.claude/`
- 禁止 force push 到 `main`，禁止使用 `--no-verify` 跳过钩子

## 代码约束

- 前端无构建系统，仅三个文件：`index.html` / `app.js` / `style.css`
- 后端单入口：`backend/main.py`，模块拆分在 `backend/*.py`
- 笔记存储：`data/{group}/notes/*.md`
- 所有 API 需做路径遍历检查（`resolve()` + `startswith()`）
- 修改后用 `run.bat` 启动验证
