@echo off
setlocal
cd /d "%~dp0"
set "AICS_ROUTER=triage_v5"
if not defined AICS_PYTHON if exist ".venv\Scripts\python.exe" set "AICS_PYTHON=.venv\Scripts\python.exe"
if not defined AICS_PYTHON if exist "..\LiteAgent\.venv\Scripts\python.exe" set "AICS_PYTHON=..\LiteAgent\.venv\Scripts\python.exe"
if not defined AICS_PYTHON set "AICS_PYTHON=python"
"%AICS_PYTHON%" -c "import sys; from importlib.util import find_spec; sys.exit(any(find_spec(m) is None for m in ('torch', 'transformers', 'peft', 'bitsandbytes')))" || (
    echo Missing local inference dependencies. Set AICS_PYTHON to your Python executable or use start.bat.
    pause
    exit /b 1
)
"%AICS_PYTHON%" server.py %*
if errorlevel 1 pause
