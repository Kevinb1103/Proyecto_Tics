"""
Simulador interactivo de los 2 nodos de BeepMotion.

Levanta una página web (http://127.0.0.1:8010) con el mismo monito del frontend.
Lo que hagas con el monito (arrastrarlo, sliders, movimientos grabados) se
convierte aquí en paquetes UDP con el MISMO formato que manda el ESP32:

    struct.pack("<BIhhhhhh", nodo, tiempo_ms, ax, ay, az, gx, gy, gz)   # 17 bytes, 100 Hz

y se envían a servidor.py (puerto 5000), que los procesa como si fueran nodos reales.

Igual que el firmware (esp32/codigo_esp.cpp), cada nodo parte en STANDBY y solo
transmite después de recibir "START" del servidor; con "STOP" vuelve a STANDBY.
Los comandos llegan al puerto 5001 de este programa (el 5000 lo ocupa servidor.py),
por eso servidor.py le responde al puerto desde el que llegan los paquetes de cada nodo.

Por qué hace falta este archivo: un navegador no puede mandar ni recibir UDP, así que la
página le manda los ángulos a este programa (HTTP) y este programa habla UDP con el servidor.

Uso (con servidor.py corriendo):
    python simulador.py

Solo usa la librería estándar de Python (no hay que instalar nada).
"""

import json
import math
import os
import random
import re
import socket
import struct
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

# ----------------------------------------------------------------------------
# Configuración
# ----------------------------------------------------------------------------
CARPETA = os.path.dirname(os.path.abspath(__file__))
CARPETA_MOVIMIENTOS = os.path.join(CARPETA, "movimientos")
PUERTO_WEB = int(os.environ.get("BEEP_SIM_PUERTO", "8010"))
PUERTO_NODOS = int(os.environ.get("BEEP_SIM_PUERTO_UDP", "5001"))   # donde llegan START/STOP

# Misma IP donde escucha servidor.py (variable BEEP_UDP_IP, igual que simulacion_de_paquetes.py).
# Linux con iniciar.sh -> 0.0.0.0 (se manda a 127.0.0.1). Windows con hotspot -> 192.168.137.1
IP_SERVIDOR = os.environ.get("BEEP_UDP_IP", "127.0.0.1")
if IP_SERVIDOR == "0.0.0.0":
    IP_SERVIDOR = "127.0.0.1"
DESTINO = (IP_SERVIDOR, 5000)

GYRO_LSB = 131.0        # MPU6050 en ±250 °/s
ACC_LSB = 16384         # MPU6050 en ±2 g
VEL_MAX = 240.0         # °/s: tope de velocidad del segmento (el giroscopio satura en 250 °/s)
PERIODO = 0.01          # 100 Hz, como el ESP32

# Ruido aproximado de un MPU6050 quieto (solo si se activa "Ruido del sensor" en la página)
RUIDO_ACC = 0.004 * ACC_LSB     # ~0,004 g
RUIDO_GYRO = 0.15 * GYRO_LSB    # ~0,15 °/s (la calibración del servidor acepta hasta 2 °/s)


# ----------------------------------------------------------------------------
# Estado compartido entre la página (hilo HTTP), los comandos (hilo UDP) y el envío a 100 Hz
# ----------------------------------------------------------------------------
candado = threading.Lock()
INICIO = time.perf_counter()
estado = {
    "objetivo": {1: 0.0, 2: 0.0},        # ángulo que pide la página
    "angulo": {1: 0.0, 2: 0.0},          # ángulo actual del segmento (sigue al objetivo a ≤ VEL_MAX)
    "encendido": {1: True, 2: True},     # apagado = nodo sin batería / desconectado
    "transmitiendo": {1: False, 2: False},   # lo deciden START / STOP, como el firmware
    "siempre": False,                    # modo antiguo: transmite sin esperar START
    "enviados": {1: 0, 2: 0},
    "ruido": False,
    "error_udp": None,
    "ultimo_comando": None,
    "ultimo_comando_t": 0.0,
}
sock = None   # un solo socket: manda los paquetes y recibe START/STOP (como el ESP32)


def a_int16(valor):
    return int(max(-32768, min(32767, round(valor))))


def tiempo_ms():
    return int((time.perf_counter() - INICIO) * 1000)   # como millis() del ESP32


def armar_paquete(nodo, t_ms, angulo, velocidad, ruido):
    """Convierte un ángulo (°) y su velocidad (°/s) en lo que mediría el MPU6050.

    Misma convención de signos que el hardware real y que simulacion_de_paquetes.py
    (ver signo_nodo en servidor.py):
      Nodo 1: al flexionar, ax es negativo  -> ax = -sen(ángulo), gy = +velocidad
      Nodo 2: al flexionar, ax es positivo  -> ax = +sen(ángulo), gy = -velocidad
    """
    signo = -1.0 if nodo == 1 else 1.0
    rad = math.radians(angulo)
    ax = signo * ACC_LSB * math.sin(rad)
    ay = 0.0
    az = ACC_LSB * math.cos(rad)
    gx = 0.0
    gy = -signo * velocidad * GYRO_LSB
    gz = 0.0
    if ruido:
        ax += random.gauss(0, RUIDO_ACC)
        ay += random.gauss(0, RUIDO_ACC)
        az += random.gauss(0, RUIDO_ACC)
        gx += random.gauss(0, RUIDO_GYRO)
        gy += random.gauss(0, RUIDO_GYRO)
        gz += random.gauss(0, RUIDO_GYRO)
    return struct.pack("<BIhhhhhh", nodo, t_ms & 0xFFFFFFFF,
                       a_int16(ax), a_int16(ay), a_int16(az),
                       a_int16(gx), a_int16(gy), a_int16(gz))


def nodo_envia(nodo):
    """¿Este nodo está mandando datos ahora? (llamar con el candado tomado)"""
    return estado["encendido"][nodo] and (estado["transmitiendo"][nodo] or estado["siempre"])


def enviar(datos):
    try:
        sock.sendto(datos, DESTINO)
        estado["error_udp"] = None
        return True
    except OSError as e:
        estado["error_udp"] = str(e)
        return False


def bucle_udp():
    """Hilo que manda los paquetes de los nodos que están transmitiendo, a 100 Hz."""
    anterior = time.perf_counter()
    siguiente = anterior

    while True:
        ahora = time.perf_counter()
        dt = ahora - anterior
        anterior = ahora
        if dt <= 0 or dt > 0.5:
            dt = PERIODO
        t_ms = tiempo_ms()

        with candado:
            ruido = estado["ruido"]
            for nodo in (1, 2):
                # El segmento se acerca al objetivo sin superar VEL_MAX, así el giroscopio
                # y el acelerómetro quedan coherentes (lo necesitan Madgwick y el complementario)
                diferencia = estado["objetivo"][nodo] - estado["angulo"][nodo]
                paso_max = VEL_MAX * dt
                paso = max(-paso_max, min(paso_max, diferencia))
                estado["angulo"][nodo] += paso
                velocidad = paso / dt

                if nodo_envia(nodo):
                    if enviar(armar_paquete(nodo, t_ms, estado["angulo"][nodo], velocidad, ruido)):
                        estado["enviados"][nodo] += 1

        siguiente += PERIODO
        espera = siguiente - time.perf_counter()
        if espera > 0:
            time.sleep(espera)
        else:
            siguiente = time.perf_counter()   # si nos atrasamos, no intentamos "recuperar" paquetes


def escuchar_comandos():
    """Hilo que recibe "START" / "STOP" de servidor.py, igual que el loop() del firmware."""
    while True:
        try:
            datos, origen = sock.recvfrom(64)
        except ConnectionResetError:
            continue   # Windows: aviso de que un envío anterior no tenía receptor (servidor apagado)
        except OSError:
            time.sleep(0.1)
            continue

        comando = datos.decode("utf-8", "ignore").strip()
        if comando not in ("START", "STOP"):
            continue

        cambiaron = []
        with candado:
            estado["ultimo_comando"] = comando
            estado["ultimo_comando_t"] = time.time()
            for nodo in (1, 2):
                if not estado["encendido"][nodo]:
                    continue   # un nodo apagado no escucha nada
                if comando == "START" and not estado["transmitiendo"][nodo]:
                    estado["transmitiendo"][nodo] = True
                    cambiaron.append(nodo)
                elif comando == "STOP" and estado["transmitiendo"][nodo]:
                    estado["transmitiendo"][nodo] = False
                    cambiaron.append(nodo)

        # El servidor manda cada comando en ráfaga (5 veces): solo informamos cuando algo cambia
        if cambiaron:
            nuevo = "[ACTIVO] transmitiendo a 100 Hz" if comando == "START" else "[STANDBY] esperando START"
            print(f"[SIM] '{comando}' recibido de {origen[0]}:{origen[1]} -> Nodo(s) {cambiaron} {nuevo}")


def anunciar_nodos():
    """Manda 1 paquete por nodo en STANDBY para que servidor.py conozca su IP y puerto.
    (Un ESP32 real lo encuentran por la tabla ARP del hotspot; aquí no existe esa tabla.)"""
    with candado:
        t_ms = tiempo_ms()
        for nodo in (1, 2):
            if estado["encendido"][nodo] and not nodo_envia(nodo):
                enviar(armar_paquete(nodo, t_ms, estado["angulo"][nodo], 0.0, False))


# ----------------------------------------------------------------------------
# Página web + API mínima
# ----------------------------------------------------------------------------
def nombre_seguro(nombre):
    """Deja solo letras, números, guiones y guion bajo (para no escribir fuera de la carpeta)."""
    limpio = re.sub(r"[^A-Za-z0-9_-]+", "_", nombre.strip())[:60].strip("_")
    return limpio or "movimiento"


def resumen_estado():
    with candado:
        hace = time.time() - estado["ultimo_comando_t"] if estado["ultimo_comando"] else None
        return {
            "destino": f"{DESTINO[0]}:{DESTINO[1]}",
            "puerto_comandos": PUERTO_NODOS,
            "angulo": {str(n): round(estado["angulo"][n], 2) for n in (1, 2)},
            "encendido": {str(n): estado["encendido"][n] for n in (1, 2)},
            "transmitiendo": {str(n): nodo_envia(n) for n in (1, 2)},
            "enviados": {str(n): estado["enviados"][n] for n in (1, 2)},
            "siempre": estado["siempre"],
            "ruido": estado["ruido"],
            "ultimo_comando": estado["ultimo_comando"],
            "hace_s": round(hace, 1) if hace is not None else None,
            "error_udp": estado["error_udp"],
        }


class Manejador(SimpleHTTPRequestHandler):

    def log_message(self, formato, *args):
        pass   # sin spam en consola: la página manda el estado muchas veces por segundo

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def responder_json(self, datos, codigo=200):
        cuerpo = json.dumps(datos).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def leer_json(self):
        largo = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(largo) or b"{}")

    def do_GET(self):
        if self.path == "/api/estado":
            return self.responder_json(resumen_estado())
        if self.path == "/api/movimientos":
            archivos = sorted(f[:-5] for f in os.listdir(CARPETA_MOVIMIENTOS) if f.endswith(".json"))
            return self.responder_json(archivos)
        return super().do_GET()   # index.html, simulador.js, simulador.css, movimientos/*.json

    def do_POST(self):
        try:
            datos = self.leer_json()
        except (ValueError, json.JSONDecodeError):
            return self.responder_json({"error": "JSON inválido"}, 400)

        if self.path == "/api/estado":
            with candado:
                for nodo in (1, 2):
                    if isinstance(datos.get(f"n{nodo}"), (int, float)):
                        estado["objetivo"][nodo] = max(-180.0, min(180.0, float(datos[f"n{nodo}"])))
                    encendido = datos.get(f"encendido{nodo}")
                    if isinstance(encendido, bool) and encendido != estado["encendido"][nodo]:
                        estado["encendido"][nodo] = encendido
                        # Al apagarse pierde el estado; al volver arranca en STANDBY (como un reinicio)
                        estado["transmitiendo"][nodo] = False
                        print(f"[SIM] Nodo {nodo} {'encendido (STANDBY)' if encendido else 'APAGADO'}")
                if isinstance(datos.get("ruido"), bool):
                    estado["ruido"] = datos["ruido"]
                if isinstance(datos.get("siempre"), bool):
                    estado["siempre"] = datos["siempre"]
            return self.responder_json(resumen_estado())

        if self.path == "/api/anunciar":
            anunciar_nodos()
            return self.responder_json({"ok": True})

        if self.path == "/api/movimientos":
            muestras = datos.get("muestras")
            if not isinstance(muestras, list) or not muestras:
                return self.responder_json({"error": "El movimiento no tiene muestras"}, 400)
            nombre = nombre_seguro(str(datos.get("nombre", "movimiento")))
            ruta = os.path.join(CARPETA_MOVIMIENTOS, nombre + ".json")
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump({
                    "nombre": nombre,
                    "ejercicio": datos.get("ejercicio", "sentadilla"),
                    "hz": datos.get("hz", 50),
                    "muestras": muestras,
                }, f)
            print(f"[SIM] Movimiento guardado: movimientos/{nombre}.json ({len(muestras)} muestras)")
            return self.responder_json({"ok": True, "nombre": nombre})

        return self.responder_json({"error": "Ruta desconocida"}, 404)


def main():
    global sock
    os.makedirs(CARPETA_MOVIMIENTOS, exist_ok=True)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", PUERTO_NODOS))

    threading.Thread(target=bucle_udp, daemon=True).start()
    threading.Thread(target=escuchar_comandos, daemon=True).start()
    anunciar_nodos()

    servidor_web = ThreadingHTTPServer(("127.0.0.1", PUERTO_WEB), partial(Manejador, directory=CARPETA))
    print("=" * 64)
    print(" BeepMotion - Simulador de nodos")
    print(f" Paquetes UDP (100 Hz, 17 bytes) hacia {DESTINO[0]}:{DESTINO[1]}")
    print(f" Esperando START/STOP en el puerto UDP {PUERTO_NODOS} (nodos en STANDBY)")
    print(f" Abre la página:  http://127.0.0.1:{PUERTO_WEB}")
    print(" Ctrl+C para detener")
    print("=" * 64)
    try:
        servidor_web.serve_forever()
    except KeyboardInterrupt:
        print("\nSimulador detenido.")


if __name__ == "__main__":
    main()
