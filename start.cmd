@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".runtime\tmp" mkdir ".runtime\tmp"
set "TMP=%CD%\.runtime\tmp"
set "TEMP=%TMP%"
set "PIP_CACHE_DIR=%CD%\.runtime\pip-cache"
set "npm_config_cache=%CD%\.runtime\npm-cache"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
    py -3.11 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import duckdb, fastapi, httpx, langgraph.graph, python_calamine, uvicorn, dotenv, tzdata" 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)
if not exist "web\dist\index.html" (
    if not exist "web\node_modules\.bin\vite.cmd" call npm.cmd --prefix web ci --no-audit --no-fund
    call npm.cmd --prefix web run build || goto failed
)
".venv\Scripts\python.exe" run.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo 启动失败。请根据上方提示及 README.md 检查 Python 3.11、依赖和前端构建。
pause
exit /b 1
