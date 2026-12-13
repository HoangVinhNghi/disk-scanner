@echo off
rem DiskSpace voi quyen admin: do duoc ca thu muc he thong va diem khoi phuc (System Restore).
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
  exit /b
)
call "%~dp0scan.bat" %*
