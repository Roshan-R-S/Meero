@echo off
setlocal
cd /d "%~dp0"
"build\gpu312\Scripts\python.exe" scripts\compare_models.py --stage check %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
