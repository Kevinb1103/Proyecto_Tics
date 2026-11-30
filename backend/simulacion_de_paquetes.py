"""
Simulador de los 2 nodos (respaldo para la demo si falla el hardware).
Manda paquetes con el mismo formato que el ESP32, a 100 Hz, al servidor local.

Uso (con el servidor corriendo):  python simulacion_de_paquetes.py
Si el servidor escucha en el hotspot, iniciarlo antes con BEEP_UDP_IP=127.0.0.1.
"""
import socket
import struct
import time
import math

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
destino = ("127.0.0.1", 5000)   # tu propio PC, puerto 5000

GYRO_LSB = 131.0                # MPU6050 en ±250 °/s
ACC_LSB = 16384                 # MPU6050 en ±2 g


def paquete(nodo, tiempo_ms, angulo, velocidad):
    """Sensor que gira 'angulo' grados alrededor de su eje Y a 'velocidad' °/s.
    El giroscopio va con signo, coherente con el acelerómetro (lo necesita Madgwick)."""
    rad = math.radians(angulo)
    ax = int(ACC_LSB * math.sin(rad))
    az = int(ACC_LSB * math.cos(rad))
    gy = int(max(-32768, min(32767, -velocidad * GYRO_LSB)))
    return struct.pack('<BIhhhhhh', nodo, tiempo_ms, ax, 0, az, 0, gy, 0)


inicio = time.time()
while True:
    t = time.time() - inicio                    # segundos desde que partió
    angulo = 40 - 40 * math.cos(t)              # sube y baja entre 0° y 80°
    velocidad = 40 * math.sin(t)                # derivada del ángulo, en °/s
    tiempo_ms = int(t * 1000)

    sock.sendto(paquete(1, tiempo_ms, angulo, velocidad), destino)              # Nodo 1: ángulo principal
    sock.sendto(paquete(2, tiempo_ms, 0.3 * angulo, 0.3 * velocidad), destino)  # Nodo 2: se inclina menos

    time.sleep(0.01)    # ~100 Hz, como el ESP32
