@echo off
setlocal EnableExtensions DisableDelayedExpansion
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -B -X utf8 "%~dp0launcher\tray_launcher.py" --stop
) else (
    py -3 -B -X utf8 "%~dp0launcher\tray_launcher.py" --stop
)
if not errorlevel 1 exit /b 0
pause
exit /b 1
