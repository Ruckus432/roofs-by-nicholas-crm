@echo off
title Roofs by Nicholas CRM
cd /d "%~dp0"

rem ---- Make sure the whole folder was unzipped --------------------------
if not exist "run_local.py" goto :notunzipped
if not exist "requirements.txt" goto :notunzipped

rem ---- Find Python ------------------------------------------------------
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python isn't installed yet. Installing it now...
  echo.
  where winget >nul 2>nul
  if errorlevel 1 goto :notunzipped
echo.
echo  The CRM files aren't next to this script.
echo  This usually means it was opened from inside the zip file.
echo.
echo  To fix it:
echo    1. Close this window.
echo    2. Right-click the CRM zip file and choose "Extract All...".
echo    3. Extract it to your Documents folder.
echo    4. Open the new CRM folder and double-click "Start CRM".
echo.
pause
exit /b

:nopython
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  echo.
  echo  Python is installed. Close this window and double-click "Start CRM" again.
  pause
  exit /b
)

rem ---- First run: create a private Python environment and install the app --
if not exist ".venv\Scripts\python.exe" (
  echo  Setting up the CRM for the first time. This takes a minute...
  %PY% -m venv .venv || goto :fail
)
fc /b requirements.txt ".venv\installed.txt" >nul 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
  copy /y requirements.txt ".venv\installed.txt" >nul
)

rem ---- Run ---------------------------------------------------------------
".venv\Scripts\python.exe" run_local.py
if errorlevel 1 goto :fail
exit /b

:nopython
echo  Please install Python 3.12 from https://www.python.org/downloads/
echo  On the first screen of the installer, check "Add python.exe to PATH".
echo  Then double-click "Start CRM" again.
pause
exit /b

:fail
echo.
echo  Something went wrong. Take a screenshot of this window and send it to Claude.
pause
