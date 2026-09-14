@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0\..\.."
py -3.12 desktop\windows\build.py --bootstrap --output-root D:\Apps\WenxianqiaoBuild
if errorlevel 1 echo Build failed. Read the error above. No installed application was changed.
pause
