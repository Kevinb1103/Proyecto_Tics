@echo off
REM Igual que iniciar.bat, pero con el filtro complementario (el anterior a Madgwick).
REM Usar solo si los angulos se ven raros con Madgwick durante la demo.
set "BEEP_FILTRO=complementario"
call "%~dp0iniciar.bat"
