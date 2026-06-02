@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo   考试复习辅助工具
echo ============================================
echo.

REM Check .env
if not exist ".env" (
    echo [警告] 未找到 .env 文件，请复制 .env.example 为 .env 并填入 API key
    echo.
)

REM Check Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请安装 Python 3.11+
    pause
    exit /b 1
)

REM Install dependencies if needed
pip install -r requirements.txt -q 2>nul

echo [启动] 后端服务 http://127.0.0.1:8765
echo [启动] 打开 frontend/index.html 即可使用
echo.
start "" "frontend\index.html"

python -m backend.main
pause
