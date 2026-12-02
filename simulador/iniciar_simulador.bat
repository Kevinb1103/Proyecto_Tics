@echo off
REM ==========================================================
REM  BeepMotion - Servidor + simulador de nodos (Windows, doble clic)
REM  Abre el servidor en otra ventana, el simulador en esta y
REM  las dos paginas: 8001 (BeepMotion) y 8010 (simulador).
REM ==========================================================
cd /d "%~dp0.."

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")

REM --- Si ya hay un servidor.py abierto, hay que cerrarlo primero ---
%PY% -c "import socket,sys; s=socket.socket(); sys.exit(0 if s.connect_ex(('127.0.0.1', 8000)) == 0 else 1)"
if not errorlevel 1 goto servidor_abierto

REM --- Hotspot encendido? (la IP 192.168.137.1 existe en este PC) ---
%PY% -c "import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).bind(('192.168.137.1', 0))" >nul 2>nul
if errorlevel 1 (set "BEEP_UDP_IP=127.0.0.1") else (set "BEEP_UDP_IP=192.168.137.1")

echo.
echo  ==========================================================
echo   BeepMotion - Servidor + simulador de nodos
echo   Paquetes del simulador hacia %BEEP_UDP_IP%:5000
echo.
echo   IMPORTANTE: apaga los nodos reales mientras usas el
echo   simulador. Usan los mismos numeros de nodo (1 y 2) y el
echo   servidor mezclaria sus datos. Para comparar, prueben
echo   uno y despues el otro.
echo  ==========================================================
echo.

REM --- Servidor en otra ventana (hereda BEEP_UDP_IP) ---
start "BeepMotion - Servidor" /D "%CD%\backend" cmd /k iniciar.bat

REM --- Esperar al servidor y abrir la pagina del simulador ---
timeout /t 4 >nul
start "" cmd /c "timeout /t 2 >nul & start http://127.0.0.1:8010"

echo  Para apagar todo: Ctrl+C aqui y cierra la ventana "BeepMotion - Servidor".
echo.
%PY% simulador\simulador.py
pause
exit /b 0

:servidor_abierto
echo.
echo  [!] Ya hay un servidor.py corriendo en el puerto 8000.
echo      Cierra esa ventana y vuelve a hacer doble clic aqui.
echo.
pause
exit /b 1
