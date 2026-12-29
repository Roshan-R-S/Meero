@echo off
setlocal
cd /d "%~dp0"
"build\gpu312\Scripts\python.exe" scripts\prompt_trials.py %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
