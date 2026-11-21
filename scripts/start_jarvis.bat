@echo off
REM Launches J.A.R.V.I.S. Backend (FastAPI) and Frontend HUD (Next.js) in your interactive Windows desktop session.

set "REPO_ROOT=%~dp0.."
cd /d "%REPO_ROOT%"

start "JARVIS Backend" /D "%REPO_ROOT%" cmd /k .venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
start "JARVIS HUD Frontend" /D "%REPO_ROOT%\hud-frontend" cmd /k npm run dev
