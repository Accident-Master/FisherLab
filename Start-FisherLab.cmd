@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
    python -c "import sys; sys.exit(sys.version_info < (3, 10))" || goto missing
    python -m venv .venv || goto fail
)
if not exist ".venv\.fisherlab-ready" (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto fail
    echo installed >".venv\.fisherlab-ready"
)
".venv\Scripts\python.exe" -B run.py
if errorlevel 1 goto fail
exit /b 0
:missing
echo Please install Python 3.10 or newer and include it in PATH.
:fail
pause
exit /b 1
