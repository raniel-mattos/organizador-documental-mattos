@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto usar_python
py -3 -m unittest discover -v
goto fim
:usar_python
python -m unittest discover -v
:fim
pause
endlocal
