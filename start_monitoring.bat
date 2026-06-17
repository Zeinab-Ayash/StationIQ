@echo off
:: StationIQ Monitoring System Starter

echo ========================================
echo Starting StationIQ Monitoring System
echo ========================================

:: Project directory is the folder containing this script.
set "PROJECT_DIR=%~dp0"
:: Optional: set VENV_DIR to a virtual environment to use its Python instead.
set "VENV_DIR="

:: Change to project directory FIRST
cd /d "%PROJECT_DIR%"

:: Resolve the Python interpreter (venv if set, otherwise system python)
if defined VENV_DIR (
    echo Activating virtual environment...
    call "%VENV_DIR%\Scripts\activate.bat"
    set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)

:: Start the main tracking system
echo Starting Vehicle Tracking System...
start "Vehicle Tracking" cmd /k ""%PYTHON_EXE%" "%PROJECT_DIR%main.py""

:: Wait 5 seconds
timeout /t 5 /nobreak >nul

:: Start the dashboard
echo Starting Dashboard...
start "Dashboard" cmd /k ""%PYTHON_EXE%" "%PROJECT_DIR%dashboard.py""

:: Wait 5 seconds
timeout /t 5 /nobreak >nul

:: Open browser
echo Opening Dashboard in Browser...
start http://localhost:5000

echo ========================================
echo System Started Successfully!
echo ========================================

:: Keep window open for 5 seconds then close
timeout /t 5 /nobreak >nul
exit