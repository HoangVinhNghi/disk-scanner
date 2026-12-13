@echo off
rem DiskSpace: tim thu dang chiem cho tren o dia. Vi du: scan.bat   scan.bat E   scan.bat D:\Data
cd /d "%~dp0"
set "T=%~1"
if "%T%"=="" set /p "T=Quet o nao? (Enter = C): "
if "%T%"=="" set "T=C"
python diskspace.py "%T%" %2 %3 %4 %5 %6
pause
