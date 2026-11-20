import asyncio
import socket
import struct
import json
import math
import time
import websockets
import subprocess
import re

clientes = set()          # navegadores conectados
angulo_patron = 85.0      # se actualizará automáticamente al grabar el patrón
ENVIAR_CADA = 5           # 100 Hz / 5 = 20 Hz hacia el navegador

UDP_BROADCAST_IP = "192.168.137.255"
UDP_PORT = 5000

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
#sock.bind(("0.0.0.0", UDP_PORT))
sock.bind(("192.168.137.1", UDP_PORT))
sock.setblocking(False)

serie_activa = False
calibrando_hasta = 0.0

# Variables de estado para la Opción A (Grabación de Patrón y Evaluación de Profundidad)
grabando_patron = False
pico_patron_actual = 0.0
patron_guardado_hasta = 0.0
tolerancia_actual = 10.0

# Seguimiento de movimiento durante la serie (para detectar rango incompleto sin pitar de pie)
en_movimiento = False
pico_repeticion_actual = 0.0
alerta_incompleta_hasta = 0.0
ultimo_pico_fallido = 0.0

estado_nodos = {
    1: {
        "angulo_filtrado": 0.0,
        "angulo_calibrado": 0.0,
        "offset": 0.0,
        "muestras_cal": [],
        "ultimo_t_ms": None,
        "ultimo_rx": 0.0,
        "ip": None,
        "visto": False
    },
    2: {
        "angulo_filtrado": 0.0,
        "angulo_calibrado": 0.0,
        "offset": 0.0,
        "muestras_cal": [],
        "ultimo_t_ms": None,
        "ultimo_rx": 0.0,
        "ip": None,
        "visto": False
    }
}


def calcular_inclinacion_3d(ax: int, ay: int, az: int) -> float:
    """Calcula el ángulo absoluto respecto a la gravedad usando los 3 ejes (0° a 180°)."""
    magnitud = math.sqrt(ax * ax + ay * ay + az * az)
    if magnitud == 0:
        return 0.0
    cos_theta = max(-1.0, min(1.0, az / magnitud))
    return math.degrees(math.acos(cos_theta))


def armar_estado_nodos(ahora: float):
    """Construye el resumen en vivo de los Nodos 1 y 2 para la interfaz web."""
    resumen = {}
    nodo_timeout = None
    for nid in (1, 2):
        info = estado_nodos[nid]
        activo = (ahora - info["ultimo_rx"]) <= 1.0
        if activo:
            estado_txt = "ONLINE"
        elif info["visto"] and not serie_activa:
            estado_txt = "STANDBY"
        elif info["visto"] and serie_activa:
            estado_txt = "TIMEOUT"
            nodo_timeout = nid
        else:
            estado_txt = "OFFLINE"

        resumen[str(nid)] = {
            "online": activo,
            "estado": estado_txt,
            "ip": info["ip"] or "Sin conexión",
            "angulo": round(info["angulo_calibrado"], 1)
        }
    return resumen, nodo_timeout


def obtener_ips_hotspot():
    """Lee la tabla ARP de Windows y devuelve todas las IPs activas en 192.168.137.x."""
    ips = set()
    try:
        salida = subprocess.check_output(["arp", "-a"], text=True, encoding="latin-1", errors="ignore")
        for ip in re.findall(r"192\.168\.137\.\d+", salida):
            if ip not in ("192.168.137.1", "192.168.137.255"):
                ips.add(ip)
    except Exception as e:
        print(f"[ARP] No se pudo leer la tabla ARP: {e}")
    return ips


async def enviar_comando_udp(comando: str):
    """Envía START o STOP en ráfaga por Unicast a todas las IPs del Hotspot y por Broadcast."""
    global serie_activa, en_movimiento, pico_repeticion_actual
    serie_activa = (comando == "START")
    en_movimiento = False
    pico_repeticion_actual = 0.0

    # Juntamos las IPs ya registradas + las que Windows ve conectadas en el Hotspot
    destinos = obtener_ips_hotspot()
    for nid, info in estado_nodos.items():
        if info["ip"] is not None:
            destinos.add(info["ip"])

    mensaje = comando.encode("utf-8")
    for _ in range(5):
        sock.sendto(mensaje, (UDP_BROADCAST_IP, UDP_PORT))
        for ip_destino in destinos:
            sock.sendto(mensaje, (ip_destino, UDP_PORT))
        await asyncio.sleep(0.05)

    print(f"[UDP] Ráfaga '{comando}' enviada por Unicast a: {sorted(destinos)}")

def iniciar_calibracion_zeroing():
    """Activa una ventana de 2 segundos para fijar la postura actual como 0°."""
    global calibrando_hasta
    calibrando_hasta = time.time() + 2.0
    for nid in (1, 2):
        estado_nodos[nid]["muestras_cal"] = []
    print("[CALIBRACIÓN] Iniciando Zeroing de 2 segundos. Mantenga postura inicial...")


def iniciar_grabacion_patron():
    """Prepara el servidor para capturar el ángulo máximo de 1 repetición correcta."""
    global grabando_patron, pico_patron_actual
    grabando_patron = True
    pico_patron_actual = 0.0
    print("[PATRÓN] Orden recibida desde la web. Esperando repetición (>30° y regreso <15°)...")

async def manejar_web(websocket):
    """Atiende la conexión WebSocket y recibe órdenes desde la web."""
    global tolerancia_actual
    clientes.add(websocket)
    print("Página web conectada")
    try:
        async for mensaje in websocket:
            try:
                datos_msg = json.loads(mensaje)
                accion = datos_msg.get("accion")
                if accion in ("START", "STOP"):
                    await enviar_comando_udp(accion)
                elif accion == "CALIBRAR":
                    iniciar_calibracion_zeroing()
                elif accion == "GRABAR_PATRON":
                    iniciar_grabacion_patron()
                elif accion == "SET_TOLERANCIA":
                    tolerancia_actual = float(datos_msg.get("valor", 10.0))
            except json.JSONDecodeError:
                pass
    finally:
        clientes.discard(websocket)
        print("Página web desconectada")


async def monitorear_nodos():
    """Actualiza el estado de conexión de los nodos en la web cada 0.5 s."""
    while True:
        await asyncio.sleep(0.5)
        if not clientes:
            continue
        ahora = time.time()
        nodos_info, nodo_timeout = armar_estado_nodos(ahora)
        payload = {
            "tipo": "estado_nodos",
            "nodos": nodos_info,
            "nodo_timeout": nodo_timeout
        }
        websockets.broadcast(clientes, json.dumps(payload))


async def recibir_udp():
    global grabando_patron, pico_patron_actual, angulo_patron, patron_guardado_hasta
    global en_movimiento, pico_repeticion_actual, alerta_incompleta_hasta, ultimo_pico_fallido

    loop = asyncio.get_running_loop()
    print(f"Escuchando UDP en el puerto {UDP_PORT} (Broadcast habilitado)...")

    contador = 0
    alpha = 0.96

    while True:
        data, addr = await loop.sock_recvfrom(sock, 1024)
        if len(data) != 17:
            continue

        nodo, t, ax, ay, az, gx, gy, gz = struct.unpack("<BIhhhhhh", data)
        if nodo not in estado_nodos:
            continue

        ahora = time.time()
        info = estado_nodos[nodo]

        if info["ip"] != addr[0]:
            info["ip"] = addr[0]
            print(f"[Red UDP] Nodo {nodo} detectado en {addr[0]}:{addr[1]}")

        ang_acel = calcular_inclinacion_3d(ax, ay, az)

        if info["ultimo_t_ms"] is None:
            info["angulo_filtrado"] = ang_acel
        else:
            dt = (t - info["ultimo_t_ms"]) / 1000.0
            if dt <= 0 or dt > 0.5:
                dt = 0.01
            vel_gyro = math.sqrt(gx * gx + gy * gy) / 131.0
            signo = 1.0 if ang_acel >= info["angulo_filtrado"] else -1.0
            prediccion = info["angulo_filtrado"] + signo * vel_gyro * dt
            info["angulo_filtrado"] = alpha * prediccion + (1.0 - alpha) * ang_acel

        info["ultimo_t_ms"] = t
        info["ultimo_rx"] = ahora
        info["visto"] = True

        # Calibración Zeroing (2 segundos)
        if ahora < calibrando_hasta:
            info["muestras_cal"].append(info["angulo_filtrado"])
        elif len(info["muestras_cal"]) > 0:
            info["offset"] = sum(info["muestras_cal"]) / len(info["muestras_cal"])
            info["muestras_cal"] = []
            print(f"[CALIBRACIÓN] Nodo {nodo} calibrado! Offset fijado en {info['offset']:.1f}°")

        info["angulo_calibrado"] = abs(info["angulo_filtrado"] - info["offset"])

        contador += 1
        if contador % ENVIAR_CADA != 0:
            continue

        nodos_info, nodo_timeout = armar_estado_nodos(ahora)
        n1_activo = nodos_info["1"]["online"]
        n2_activo = nodos_info["2"]["online"]

        # Separación independiente: Nodo 1 = Muslo (rodilla) | Nodo 2 = Lumbar (espalda)
        ang_muslo = estado_nodos[1]["angulo_calibrado"] if n1_activo else 0.0
        ang_espalda = estado_nodos[2]["angulo_calibrado"] if n2_activo else 0.0
        angulo_final = ang_muslo if n1_activo else ang_espalda

        # --- LÓGICA OPCIÓN A: GRABACIÓN DE PATRÓN Y EVALUACIÓN DE PROFUNDIDAD ---
        estado_eval = "OK"
        mensaje_eval = "En posición inicial. Listo para ejecutar."

        if grabando_patron:
            estado_eval = "GRABANDO"
            if angulo_final > pico_patron_actual:
                pico_patron_actual = angulo_final
            mensaje_eval = f"Grabando patrón... Máximo actual: {pico_patron_actual:.1f}° (Vuelve a 0° para guardar)"

            if pico_patron_actual > 30.0 and angulo_final < 15.0:
                angulo_patron = round(pico_patron_actual, 1)
                grabando_patron = False
                patron_guardado_hasta = ahora + 2.0
                estado_eval = "PATRON_GUARDADO"
                mensaje_eval = f"¡Patrón guardado en {angulo_patron}°!"
                print(f"[PATRÓN] ¡Guardado con éxito en {angulo_patron}°!")
        elif ahora < patron_guardado_hasta:
            estado_eval = "PATRON_GUARDADO"
            mensaje_eval = f"¡Patrón guardado en {angulo_patron}°!"
        else:
            limite_min = max(15.0, angulo_patron - tolerancia_actual)
            limite_max = angulo_patron + tolerancia_actual

            if angulo_final > 25.0:
                en_movimiento = True
                if angulo_final > pico_repeticion_actual:
                    pico_repeticion_actual = angulo_final
            elif en_movimiento and angulo_final < 15.0:
                if pico_repeticion_actual < limite_min:
                    alerta_incompleta_hasta = ahora + 2.0
                    ultimo_pico_fallido = pico_repeticion_actual
                en_movimiento = False
                pico_repeticion_actual = 0.0

            if angulo_final > limite_max:
                estado_eval = "EXCESO"
                mensaje_eval = f"¡Exceso de rango! {angulo_final:.1f}° supera el máximo de {limite_max:.1f}°."
            elif ahora < alerta_incompleta_hasta:
                estado_eval = "INCOMPLETO"
                mensaje_eval = f"¡Rango incompleto! Llegaste a {ultimo_pico_fallido:.1f}° (Meta mín: {limite_min:.1f}°)."
            elif angulo_final >= limite_min:
                estado_eval = "META_OK"
                mensaje_eval = f"¡Profundidad óptima alcanzada! ({angulo_final:.1f}° / Meta {angulo_patron:.1f}°)."
            elif en_movimiento:
                estado_eval = "MOVIMIENTO"
                mensaje_eval = f"Descendiendo... ({angulo_final:.1f}° / Meta {angulo_patron:.1f}°)."

        payload = {
            "angulo_actual": round(angulo_final, 2),
            "angulo_muslo": round(ang_muslo, 2),
            "angulo_espalda": round(ang_espalda, 2),
            "angulo_patron": angulo_patron,
            "estado_eval": estado_eval,
            "mensaje_eval": mensaje_eval,
            "nodos": nodos_info,
            "nodo_timeout": nodo_timeout
        }

        websockets.broadcast(clientes, json.dumps(payload))


async def main():
    async with websockets.serve(manejar_web, "127.0.0.1", 8000):
        print("WebSocket en ws://127.0.0.1:8000")
        await asyncio.gather(recibir_udp(), monitorear_nodos())


if __name__ == "__main__":
    asyncio.run(main())