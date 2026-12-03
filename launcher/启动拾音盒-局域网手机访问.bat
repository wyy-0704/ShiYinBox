@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0.." || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Please install the project dependencies first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m backend.app --lan
if errorlevel 1 (
    pause
    exit /b 1
)
