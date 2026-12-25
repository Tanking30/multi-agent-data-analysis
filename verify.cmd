@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".runtime\tmp" mkdir ".runtime\tmp"
set "TMP=%CD%\.runtime\tmp"
set "TEMP=%TMP%"
set "PYTHONUTF8=1"
set "PIP_CACHE_DIR=%CD%\.runtime\pip-cache"
set "npm_config_cache=%CD%\.runtime\npm-cache"
if not exist ".venv\Scripts\python.exe" (
    py -3.11 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import pytest, playwright, psutil, ruff, langgraph.graph, duckdb, fastapi, python_calamine" 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt || goto failed
)
if not exist "web\node_modules\.bin\vite.cmd" call npm.cmd --prefix web ci --no-audit --no-fund
call npm.cmd --prefix web run build || goto failed
".venv\Scripts\python.exe" -m pip check || goto failed
".venv\Scripts\ruff.exe" check studio tests evaluation run.py || goto failed
if not exist "test-results\regression" mkdir "test-results\regression"
for %%i in (1 2 3) do (
    echo 离线回归 第 %%i 轮
    ".venv\Scripts\python.exe" -m pytest --tb=short -q --durations=5 --junitxml=test-results\regression\round-%%i.xml || goto failed
)
echo 三轮离线回归均已通过。结果保存在 test-results\regression。
if "%~1"=="" pause
exit /b 0
:failed
echo 验收未通过。请查看上面的报错。
if "%~1"=="" pause
exit /b 1
