@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "URL=http://127.0.0.1:8501"
if not exist ".venv\Scripts\python.exe" (
    echo Python environment missing. See README.md.
    pause
    exit /b 1
)

rem Reuse the local Streamlit server if it is already running.
curl.exe --noproxy "*" --silent --fail --max-time 3 "%URL%/_stcore/health" | findstr.exe /x "ok" >nul
if not errorlevel 1 (
    start "" "%URL%"
    exit /b 0
)

echo Keep this window open while using %URL%
".venv\Scripts\python.exe" -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501 --server.headless=false
if errorlevel 1 pause
