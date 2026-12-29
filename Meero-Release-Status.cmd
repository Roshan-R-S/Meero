@echo off
setlocal
cd /d "%~dp0"
"build\gpu312\Scripts\python.exe" scripts\release_status.py  %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
