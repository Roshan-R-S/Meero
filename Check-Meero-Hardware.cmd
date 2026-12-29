@echo off
setlocal
cd /d "%~dp0"
echo Open Start-Meero.cmd separately and read docs\WINDOWS.md before testing.
echo This checklist only records counts. It does not activate devices or close apps.
echo Enter a blank line for an incomplete group or q to stop.
"build\win312\Scripts\python.exe" scripts\validate_project.py --profile hardware --interactive %*
set "result=%ERRORLEVEL%"
if not "%result%"=="0" echo Some trials failed or remain blocked. Review the summary above.
pause
exit /b %result%
