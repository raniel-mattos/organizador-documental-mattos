@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto usar_python
py -3 -m unittest -v test_mattos test_legado test_interface test_conteudo
goto fim
:usar_python
python -m unittest -v test_mattos test_legado test_interface test_conteudo
:fim
pause
endlocal
