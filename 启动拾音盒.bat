@echo off
setlocal EnableExtensions DisableDelayedExpansion
start "" "%SystemRoot%\System32\wscript.exe" //nologo "%~dpn0.vbs" %*
exit /b %errorlevel%
