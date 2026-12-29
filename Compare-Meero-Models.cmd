@echo off
setlocal
cd /d "%~dp0"
"build\gpu312\Scripts\python.exe" scripts\compare_models.py --resume %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
