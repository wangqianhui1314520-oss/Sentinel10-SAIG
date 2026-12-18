@echo off
setlocal
cd /d "%~dp0.."
"runtime\python.exe" -I -B -X utf8 tests\test_exercise.py
if errorlevel 1 goto fail
"runtime\python.exe" -I -B -X utf8 tests\check_ai.py
if errorlevel 1 goto fail
echo PASS: isolated tests. No production data was changed.
if /i not "%~1"=="--no-pause" pause
exit /b 0
:fail
echo FAILED: please check the installation and available disk space.
if /i not "%~1"=="--no-pause" pause
exit /b 1
