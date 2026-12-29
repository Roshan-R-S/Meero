@echo off
setlocal
cd /d "%~dp0"
"build\dev312\Scripts\python.exe" scripts\validate_project.py --profile windows-release --interactive --endurance %*
set "result=%ERRORLEVEL%"
pause
exit /b %result%
