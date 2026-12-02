#!/usr/bin/env bash
# ==========================================================
#  BeepMotion - Servidor + simulador de nodos (Linux)
#  Uso, desde cualquier carpeta:  bash simulador/iniciar_simulador.sh
#  Abre las dos páginas. Ctrl+C apaga las dos cosas.
# ==========================================================
cd "$(dirname "$0")/.." || exit 1

# Si ya hay un servidor.py abierto, sería la versión vieja (sin START/STOP para el simulador)
if python3 -c "import socket,sys; s=socket.socket(); sys.exit(0 if s.connect_ex(('127.0.0.1', 8000)) == 0 else 1)"; then
    echo "[!] Ya hay un servidor.py corriendo (puerto 8000)."
    echo "    Ciérralo con Ctrl+C en su terminal y vuelve a ejecutar este script."
    exit 1
fi

bash backend/iniciar.sh &          # servidor.py (abre http://127.0.0.1:8001)
PID_SERVIDOR=$!
trap 'kill $PID_SERVIDOR 2>/dev/null' EXIT INT TERM

sleep 3
(sleep 2; xdg-open http://127.0.0.1:8010 >/dev/null 2>&1) &
python3 simulador/simulador.py
