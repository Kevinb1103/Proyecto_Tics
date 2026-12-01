"""
Simulador de los 2 nodos (respaldo para la demo si falla el hardware).
Manda paquetes con el mismo formato que el ESP32, a 100 Hz, al servidor local.

Uso (con el servidor corriendo):  python simulacion_de_paquetes.py
Manda a la misma IP donde escucha el servidor (variable BEEP_UDP_IP, por defecto el hotspot).

Convención de signos igual al hardware real (ver servidor.py, signo_nodo):
  Nodo 1: al flexionar, ax es negativo  -> ax = -sen(ángulo), gy = +velocidad
  Nodo 2: al flexionar, ax es positivo  -> ax = +sen(ángulo), gy = -velocidad
El giroscopio va con signo y coherente con el acelerómetro (lo necesitan ambos filtros).
"""
import os
import socket
import struct
import time
import math

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
# Misma IP donde escucha servidor.py (por defecto la del Hotspot de Windows),
# así el plan B funciona sin tocar nada aunque el hotspot esté encendido.
ip_servidor = os.environ.get("BEEP_UDP_IP", "192.168.137.1")
if ip_servidor == "0.0.0.0":
    ip_servidor = "127.0.0.1"
destino = (ip_servidor, 5000)
print(f"Simulando 2 nodos hacia {destino[0]}:{destino[1]} (Ctrl+C para detener)")

GYRO_LSB = 131.0                # MPU6050 en ±250 °/s
ACC_LSB = 16384                 # MPU6050 en ±2 g


def paquete(nodo, tiempo_ms, angulo, velocidad):
    signo = -1.0 if nodo == 1 else 1.0
    rad = math.radians(angulo)
    ax = int(signo * ACC_LSB * math.sin(rad))
    az = int(ACC_LSB * math.cos(rad))
    gy = int(max(-32768, min(32767, -signo * velocidad * GYRO_LSB)))
    return struct.pack('<BIhhhhhh', nodo, tiempo_ms, ax, 0, az, 0, gy, 0)


inicio = time.time()
while True:
    t = time.time() - inicio                    # segundos desde que partió
    angulo = 45 + 35 * math.sin(t)              # sube y baja entre 10° y 80°
    velocidad = 35 * math.cos(t)                # derivada del ángulo, en °/s
    tiempo_ms = int(t * 1000)

    sock.sendto(paquete(1, tiempo_ms, angulo, velocidad), destino)              # Nodo 1: ángulo principal
    sock.sendto(paquete(2, tiempo_ms, 0.3 * angulo, 0.3 * velocidad), destino)  # Nodo 2: se inclina menos

    time.sleep(0.01)    # ~100 Hz, como el ESP32
