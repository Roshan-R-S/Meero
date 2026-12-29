@echo off
setlocal
cd /d "%~dp0"
"build\dev312\Scripts\python.exe" scripts\collect_intents.py --training %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
