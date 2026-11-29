@echo off
REM ==========================================================
REM  BeepMotion - Inicio del servidor (Windows, doble clic)
REM  Instala lo necesario la primera vez y abre la pagina web.
REM ==========================================================
cd /d "%~dp0"

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")

if not exist "db\config_local.py" (
    echo.
    echo  [ERROR] Falta el archivo db\config_local.py con la conexion a Supabase.
    echo  Copia db\config_local.example.py como db\config_local.py y pega la URL.
    echo.
    pause
    exit /b 1
)

%PY% -c "import websockets, psycopg2" >nul 2>nul
if errorlevel 1 (
    echo Instalando dependencias por primera vez...
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo  [ERROR] No se pudieron instalar las dependencias. Revisa la conexion a internet.
        pause
        exit /b 1
    )
)

echo.
echo  Recuerda: el Hotspot de Windows debe estar encendido.
echo  La pagina se abrira sola en http://127.0.0.1:8001
echo  Para apagar el servidor cierra esta ventana.
echo.
start "" cmd /c "timeout /t 3 >nul & start http://127.0.0.1:8001"
%PY% servidor.py
pause
