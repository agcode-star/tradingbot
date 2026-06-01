@echo off
setlocal

REM ============================================================
REM run_morning.bat
REM Launches morning_execution.py (trade validation, WAIT
REM monitoring, and the paper-only rebuild gate) at market open.
REM Run manually, or register with Windows Task Scheduler (see
REM the schtasks command in the project notes).
REM ============================================================

set "PROJECT_DIR=D:\Stock\trading_bot"
set "PY=%PROJECT_DIR%\venv\Scripts\python.exe"

cd /d "%PROJECT_DIR%"

if not exist "logs\morning_runs" mkdir "logs\morning_runs"

REM Locale-independent date stamp via PowerShell (avoids %date% format issues)
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set "TODAY=%%i"
set "LOGFILE=logs\morning_runs\morning_%TODAY%.log"

echo ============================================================>> "%LOGFILE%"
echo Morning run started %DATE% %TIME%>> "%LOGFILE%"
echo ============================================================>> "%LOGFILE%"

REM -X utf8 forces UTF-8 stdout so rupee/emoji prints never crash on cp1252
"%PY%" -X utf8 morning_execution.py >> "%LOGFILE%" 2>&1
set "RC=%ERRORLEVEL%"

echo.>> "%LOGFILE%"
echo Morning run finished %DATE% %TIME% (exit %RC%)>> "%LOGFILE%"

endlocal
exit /b %RC%
