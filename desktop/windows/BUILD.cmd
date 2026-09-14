@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0\..\.."
rem Developer build entry; end users double-click the generated Setup.exe.
py -3.12 desktop\windows\build.py --bootstrap
if errorlevel 1 echo Build failed. Read the error above. No installed application was changed.
pause
