@echo off
chcp 65001 >nul
title Cài DocuHub lên file server
set "DH_SELF=%~f0"
net session >nul 2>&1
if errorlevel 1 (
  echo Đang xin quyền Administrator...
  powershell -NoProfile -Command "Start-Process -FilePath $env:ComSpec -ArgumentList '/c',('\"\"{0}\"\"' -f $env:DH_SELF) -Verb RunAs" 2>nul
  if errorlevel 1 echo Chưa được cấp quyền Administrator.& pause
  exit /b
)
set "PY="
for /d %%d in ("%ProgramFiles%\Python3*") do if exist "%%d\python.exe" set "PY=%%d\python.exe"
if not defined PY (
  echo Chưa thấy Python trong "%ProgramFiles%".
  echo Tải Python 3.12 trở lên ở python.org, chọn "Customize installation", rồi "Install Python for all users".
  pause
  exit /b 1
)
"%PY%" -c "import sys; sys.exit(sys.version_info < (3, 12))"
if errorlevel 1 (
  echo Cần Python 3.12 trở lên. Đang có: "%PY%"
  pause
  exit /b 1
)
"%PY%" -E -s -B "%~dp0server.py" --install
echo.
pause
