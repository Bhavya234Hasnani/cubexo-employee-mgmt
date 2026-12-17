@echo off
REM Build employee-ops-system.exe on Windows (must run on a Windows PC).
REM Output: dist\employee-ops-system.exe

cd /d "%~dp0"

where py >nul 2>&1
if errorlevel 1 (
  echo Python launcher not found. Install Python 3.11+ from https://www.python.org/downloads/
  echo Check "Add python.exe to PATH" during install, then re-run this file.
  pause
  exit /b 1
)

echo Creating venv...
py -3.11 -m venv .venv-win 2>nul
if errorlevel 1 py -3 -m venv .venv-win
if errorlevel 1 (
  echo Failed to create venv. Install Python 3.11+ and try again.
  pause
  exit /b 1
)

call .venv-win\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install pyinstaller

echo Building exe...
pyinstaller --noconfirm --clean build.spec

if exist "dist\employee-ops-system.exe" (
  echo.
  echo Done: %cd%\dist\employee-ops-system.exe
  echo Copy that file to Documents\OpsSystem\ and double-click to run.
) else (
  echo Build failed. Scroll up for errors.
)

pause
