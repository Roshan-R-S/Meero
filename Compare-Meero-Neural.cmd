@echo off
setlocal
cd /d "%~dp0"
"build\training\Scripts\python.exe" scripts\compare_intents.py --screen %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
