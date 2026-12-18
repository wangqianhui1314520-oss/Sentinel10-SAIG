@echo off
setlocal
cd /d "%~dp0"
echo Sentinel 10 - Offline Workbench
echo Keep this window open. Ctrl+C stops the server.
"runtime\python.exe" -I -B -X utf8 start.py %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
