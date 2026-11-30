@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto usar_python
py -3 "%~dp0organizador_documental.py" %*
goto verificar
:usar_python
python "%~dp0organizador_documental.py" %*
:verificar
if not errorlevel 1 goto fim
echo.
echo Não foi possível iniciar. Requer Python 3.10 ou superior com Tcl/Tk.
echo Confira a mensagem acima e consulte LEIA_PRIMEIRO.txt.
pause
endlocal
exit /b 1
:fim
endlocal
exit /b 0
