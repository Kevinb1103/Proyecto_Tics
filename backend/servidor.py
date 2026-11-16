import asyncio
import socket
import struct
import json
import math
import time
import websockets

clientes = set()          # navegadores conectados
ANGULO_PATRON = 45.0      # provisorio
ENVIAR_CADA = 5           # 100 Hz / 5 = 20 Hz hacia el navegador

UDP_BROADCAST_IP = "192.168.137.255"
UDP_PORT = 5000

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
sock.bind(("0.0.0.0", UDP_PORT))
sock.setblocking(False)

serie_activa = False

# Estado independiente para el Nodo 1 y el Nodo 2
estado_nodos = {
    1: {"angulo": 0.0, "ultimo_rx": 0.0, "ip": None, "visto": False},
    2: {"angulo": 0.0, "ultimo_rx": 0.0, "ip": None, "visto": False}
}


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
            "angulo": round(info["angulo"], 1)
        }
    return resumen, nodo_timeout


def enviar_comando_udp(comando: str):
    """Envía START o STOP por difusión (Broadcast) a todos los ESP32."""
    global serie_activa
    serie_activa = (comando == "START")
    mensaje = comando.encode("utf-8")
    sock.sendto(mensaje, (UDP_BROADCAST_IP, UDP_PORT))
    print(f"[UDP Broadcast] Comando '{comando}' enviado a {UDP_BROADCAST_IP}:{UDP_PORT}")


async def manejar_web(websocket):
    """Atiende la conexión WebSocket y recibe órdenes (START/STOP) desde la web."""
    clientes.add(websocket)
    print("Página web conectada")
    try:
        async for mensaje in websocket:
            try:
                datos_msg = json.loads(mensaje)
                accion = datos_msg.get("accion")
                if accion in ("START", "STOP"):
                    enviar_comando_udp(accion)
            except json.JSONDecodeError:
                pass
    finally:
        clientes.discard(websocket)
        print("Página web desconectada")


async def monitorear_nodos():
    """Actualiza el estado de conexión de los nodos en la web cada 0.5 s incluso sin tráfico UDP."""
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
    loop = asyncio.get_running_loop()
    print(f"Escuchando UDP en el puerto {UDP_PORT} (Broadcast habilitado)...")

    contador = 0
    while True:
        data, addr = await loop.sock_recvfrom(sock, 1024)
        if len(data) != 17:
            continue

        nodo, t, ax, ay, az, gx, gy, gz = struct.unpack("<BIhhhhhh", data)
        if nodo not in estado_nodos:
            continue

        ahora = time.time()
        if estado_nodos[nodo]["ip"] != addr[0]:
            estado_nodos[nodo]["ip"] = addr[0]
            print(f"[Red UDP] Nodo {nodo} detectado en {addr[0]}:{addr[1]}")

        angulo_nodo = math.degrees(math.atan2(ax, az))
        estado_nodos[nodo]["angulo"] = angulo_nodo
        estado_nodos[nodo]["ultimo_rx"] = ahora
        estado_nodos[nodo]["visto"] = True

        contador += 1
        if contador % ENVIAR_CADA != 0:
            continue

        nodos_info, nodo_timeout = armar_estado_nodos(ahora)
        n1_activo = nodos_info["1"]["online"]
        n2_activo = nodos_info["2"]["online"]

        if n1_activo and n2_activo:
            angulo_final = abs(estado_nodos[1]["angulo"] - estado_nodos[2]["angulo"])
        elif n1_activo:
            angulo_final = estado_nodos[1]["angulo"]
        else:
            angulo_final = estado_nodos[2]["angulo"]

        payload = {
            "angulo_actual": round(angulo_final, 2),
            "angulo_patron": ANGULO_PATRON,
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