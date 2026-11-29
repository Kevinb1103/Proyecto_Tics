#!/usr/bin/env bash
# ==========================================================
#  BeepMotion - Inicio del servidor (Linux)
#  Uso: bash iniciar.sh
#  La primera vez crea el entorno virtual e instala todo solo.
# ==========================================================
cd "$(dirname "$0")" || exit 1

if [ ! -f db/config_local.py ]; then
    echo "[ERROR] Falta db/config_local.py con la conexión a Supabase."
    echo "Copia db/config_local.example.py como db/config_local.py y pega la URL."
    exit 1
fi

if [ ! -x .venv/bin/python ]; then
    echo "Creando entorno virtual (solo la primera vez)..."
    if ! python3 -m venv .venv; then
        echo "[ERROR] Falta venv. Instálalo con: sudo apt install python3-venv"
        exit 1
    fi
    .venv/bin/pip install -r requirements.txt || { rm -rf .venv; echo "[ERROR] Falló la instalación."; exit 1; }
fi

# Sin el Hotspot de Windows, escucha en todas las interfaces de este PC
export BEEP_UDP_IP="${BEEP_UDP_IP:-0.0.0.0}"

echo "La página se abrirá en http://127.0.0.1:8001  (Ctrl+C para apagar)"
(sleep 3; xdg-open http://127.0.0.1:8001 >/dev/null 2>&1) &
exec .venv/bin/python servidor.py
