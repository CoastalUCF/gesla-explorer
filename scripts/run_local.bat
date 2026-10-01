@echo off
rem Start GESLA Explorer locally. Double-click this file, or run it from a
rem command prompt with the same options as run_local.ps1, for example:
rem     scripts\run_local.bat -Setup
rem     scripts\run_local.bat -Port 5050 -Python C:\ProgramData\anaconda3\python.exe
rem The execution policy is bypassed for this one call only; nothing is changed
rem on the computer. Close the window or press Ctrl+C to stop the server.

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_local.ps1" %*
if errorlevel 1 pause
