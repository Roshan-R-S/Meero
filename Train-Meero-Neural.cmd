@echo off
setlocal
cd /d "%~dp0"
"build\training\Scripts\python.exe" scripts\train_v4.py  %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
