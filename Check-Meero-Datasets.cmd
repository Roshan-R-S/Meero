@echo off
setlocal
cd /d "%~dp0"
"build\dev312\Scripts\python.exe" scripts\dataset_status.py %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
