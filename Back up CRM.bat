@echo off
cd /d "%~dp0"
if not exist "instance\crm.db" (
  echo  No CRM data found yet.
  pause
  exit /b
)
if not exist backups mkdir backups
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HHmm"') do set "STAMP=%%i"
copy /y "instance\crm.db" "backups\crm-%STAMP%.db" >nul
echo  Backup saved to backups\crm-%STAMP%.db
echo  For extra safety, copy the backups folder to OneDrive, Google Drive or a USB drive.
pause
