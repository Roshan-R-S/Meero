@echo off
powershell.exe -NoProfile -File "%~dp0Start-Meero.ps1"
if errorlevel 1 pause
