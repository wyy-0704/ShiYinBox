@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "result=1"
if exist ".venv\Scripts\python.exe" goto install
echo Creating .venv ...
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto create_with_py
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 goto no_python
python -m venv ".venv"
if errorlevel 1 goto create_failed
goto install

:create_with_py
py -3 -m venv ".venv"
if errorlevel 1 goto create_failed

:install
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 goto bad_venv
if not exist ".venv\Scripts\pythonw.exe" goto bad_venv
".venv\Scripts\python.exe" "launcher\install_dependencies.py"
set "result=%errorlevel%"
goto finish

:no_python
echo Python 3.10 or newer is required. Install Python for Windows, then run this file again.
goto finish

:bad_venv
echo The existing .venv needs a working Python 3.10+ and pythonw.exe.
echo Rename .venv to keep a backup, then run this file again.
goto finish

:create_failed
echo Failed to create the virtual environment. See the Python error above.

:finish
popd
if /i not "%~1"=="--no-pause" pause
exit /b %result%
