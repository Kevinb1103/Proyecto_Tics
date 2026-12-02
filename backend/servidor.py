import asyncio
import socket
import struct
import json
import math
import time
import websockets
import subprocess
import re
import os
import threading

from db import database as db    # consultas a PostgreSQL
import api_rest                  # API REST (CRUD) + página web en el puerto 8001
import madgwick as mg            # filtro de Madgwick con cuaterniones

# Filtro de orientación: "madgwick" (por defecto) o "complementario".
# Para volver al complementario sin tocar código: iniciar_complementario.bat
FILTRO = os.environ.get("BEEP_FILTRO", "madgwick").strip().lower()
MADGWICK_BETA = float(os.environ.get("BEEP_BETA", "0.1"))
VERTICAL = (0.0, 0.0, 1.0)   # referencia antes de calibrar: inclinación respecto de la vertical

clientes = set()          # navegadores conectados
angulo_patron = 85.0      # se actualizará automáticamente al grabar el patrón
inclinacion_patron = None # inclinación más extrema del Nodo 2 en el patrón, con signo (None = sin referencia)
ENVIAR_CADA = 5           # 100 Hz / 5 = 20 Hz hacia el navegador

UDP_BROADCAST_IP = "192.168.137.255"
UDP_PORT = 5000

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
#sock.bind(("0.0.0.0", UDP_PORT))
# IP del Hotspot de Windows. Para probar sin hotspot: set BEEP_UDP_IP=0.0.0.0
UDP_BIND_IP = os.environ.get("BEEP_UDP_IP", "192.168.137.1")
sock.bind((UDP_BIND_IP, UDP_PORT))
sock.setblocking(False)

serie_activa = False
ultimo_reenvio_start = 0.0
INTERVALO_REENVIO_START = 2.0   # s entre reintentos de START a nodos caídos
calibrando_hasta = 0.0

# Variables de estado para la grabación del patrón y la evaluación de rango (depende del ejercicio)
grabando_patron = False
pico_patron_actual = 0.0
patron_guardado_hasta = 0.0
tolerancia_actual = 10.0

# Seguimiento de movimiento durante la serie (para detectar rango incompleto sin pitar de pie)
en_movimiento = False
pico_repeticion_actual = 0.0
alerta_incompleta_hasta = 0.0
ultimo_pico_fallido = 0.0

# Umbrales de detección de ciclo (histéresis para evitar contar temblores)
UMBRAL_BAJADA = 30.0        # Supera este ángulo -> comienza la repetición
UMBRAL_SUBIDA = 15.0        # Regresa bajo este ángulo -> cierra y suma +1 repetición

# Acumulador en RAM durante la serie (se vuelca a PostgreSQL al pulsar STOP)
repeticiones_serie = []

# --- Persistencia en PostgreSQL (un resumen por repetición, RNF3) ---
paciente_id_actual = None   # lo elige el kinesiólogo en la web
ejercicio_id_actual = None
patron_id_actual = None     # patrón activo cargado desde la BD
sesion_id_actual = None     # sesión abierta de la persona (se crea sola si no tiene)
numero_sesion_actual = None # número de esa sesión para la persona (Sesión 1, 2, ...)
inicio_serie = 0.0          # cuándo se presionó "Iniciar Serie" (fecha de la serie)
num_repeticion = 0
rep_inicio = 0.0            # momento en que empezó la repetición (para el TUT)
rep_tuvo_exceso = False
rep_tuvo_tronco = False      # el Nodo 2 superó su referencia durante la repetición
rep_aviso_incompleto = False # ya se avisó "incompleto" en esta repetición
MARGEN_REGRESO = 8.0         # si baja este margen desde su máximo sin llegar a la meta -> "incompleto"
rep_max_nodo2 = 0.0
pico_nodo2_patron = 0.0
tareas_bd = set()           # guardados en curso (evita que Python los borre antes de terminar)

estado_nodos = {
    1: {
        "angulo_filtrado": 0.0,
        "angulo_calibrado": 0.0,
        "offset": 0.0,
        "muestras_cal": [],
        "ultimo_t_ms": None,
        "ultimo_rx": 0.0,
        "ip": None,
        "puerto": None,   # puerto desde el que manda el nodo (ESP32 = 5000; simulador = otro)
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
        "puerto": None,
        "visto": False
    }
}


# Datos extra que necesita Madgwick en cada nodo
for _info in estado_nodos.values():
    _info["filtro"] = mg.FiltroMadgwick(beta=MADGWICK_BETA)
    _info["bias_gyro"] = (0.0, 0.0, 0.0)  # error propio del giroscopio, medido al calibrar
    _info["gyro_cal"] = []                # muestras crudas durante la calibración
    _info["g_ref"] = VERTICAL             # dirección de la gravedad en la postura calibrada
    _info["q_ref"] = None                 # orientación en la postura calibrada


def angulo_madgwick_con_signo(info, nodo):
    """Ángulo del segmento respecto de la postura calibrada, con la misma convención de
    signo que el filtro complementario (el Nodo 1 va invertido por cómo está montado)."""
    g_ref = info["g_ref"]
    g_ahora = mg.gravedad_en_sensor(info["filtro"].q)
    magnitud = mg.angulo_entre(g_ref, g_ahora)
    # Sentido del giro alrededor del eje Y del sensor (componente Y de g_ref x g_ahora)
    giro_y = g_ref[2] * g_ahora[0] - g_ref[0] * g_ahora[2]
    signo_nodo = -1.0 if nodo == 1 else 1.0
    return signo_nodo * math.copysign(magnitud, giro_y if abs(giro_y) > 1e-6 else signo_nodo)


def mas_extremo(actual: float, nuevo: float) -> float:
    """Se queda con el ángulo más alejado de 0°, conservando el signo
    (positivo = hacia adelante, negativo = hacia atrás)."""
    return nuevo if abs(nuevo) > abs(actual) else actual


def rango_permitido_nodo2(referencia: float, tolerancia: float):
    """El Nodo 2 parte en 0° (postura calibrada) y en el patrón llegó hasta 'referencia'.
    Se permite todo lo que hay entre 0° y la referencia, más la tolerancia hacia ambos lados.
    Ej. curl (patrón 2°, tol 10°): de -10° a 12° -> inclinarse hacia atrás para trampear alerta.
    Ej. sentadilla (patrón 30°, tol 10°): de -10° a 40°."""
    return min(0.0, referencia) - tolerancia, max(0.0, referencia) + tolerancia


def calcular_inclinacion_3d(ax: int, ay: int, az: int) -> float:
    """Calcula el ángulo continuo con signo (-180° a +180°) sin rebote al pasar los 90°."""
    # Combinamos el plano horizontal (ay, az) frente al eje vertical del sensor (ax)
    plano_horiz = math.sqrt(ay * ay + az * az)
    # Si az se vuelve negativo (sobrepasó los 90° de flexión), conservamos el signo
    signo_z = -1.0 if az < 0 else 1.0
    return math.degrees(math.atan2(ax, signo_z * plano_horiz))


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


def direcciones_de_nodos():
    """(ip, puerto) de los nodos ya vistos. Se manda al puerto 5000 (donde escucha el ESP32)
    y también al puerto desde el que llegaron sus paquetes: para un ESP32 es el mismo 5000,
    pero el simulador (simulador/simulador.py) usa otro porque el 5000 lo ocupa este servidor."""
    direcciones = set()
    for info in estado_nodos.values():
        if info["ip"] is not None:
            direcciones.add((info["ip"], UDP_PORT))
            if info["puerto"] is not None:
                direcciones.add((info["ip"], info["puerto"]))
    return direcciones


async def enviar_comando_udp(comando: str):
    """Envía START o STOP en ráfaga por Unicast a todas las IPs del Hotspot y por Broadcast."""
    global serie_activa, en_movimiento, pico_repeticion_actual
    serie_activa = (comando == "START")
    en_movimiento = False
    pico_repeticion_actual = 0.0

    # Juntamos los nodos ya registrados + las IPs que Windows ve conectadas en el Hotspot
    destinos = {(ip, UDP_PORT) for ip in obtener_ips_hotspot()}
    destinos |= direcciones_de_nodos()
    destinos.add((UDP_BROADCAST_IP, UDP_PORT))

    mensaje = comando.encode("utf-8")
    for _ in range(5):
        for destino in destinos:
            try:
                sock.sendto(mensaje, destino)
            except OSError as e:   # ej. hotspot apagado: no botamos la conexión con la web
                print(f"[UDP] No se pudo enviar '{comando}' a {destino[0]}:{destino[1]}: {e}")
        await asyncio.sleep(0.05)

    print(f"[UDP] Ráfaga '{comando}' enviada a: {sorted(f'{ip}:{p}' for ip, p in destinos)}")

def iniciar_calibracion_zeroing():
    """Activa una ventana de 2 segundos para fijar la postura actual como 0°."""
    global calibrando_hasta
    calibrando_hasta = time.time() + 2.0
    for nid in (1, 2):
        estado_nodos[nid]["muestras_cal"] = []
        estado_nodos[nid]["gyro_cal"] = []
        estado_nodos[nid]["resultado_cal"] = None
    print("[CALIBRACIÓN] Iniciando Zeroing de 2 segundos. Mantenga postura inicial...")
    asyncio.create_task(reportar_calibracion())


async def reportar_calibracion():
    """Al terminar la ventana de 2 s, le avisa a la web el resultado real de cada nodo:
    'ok', 'movimiento' (el paciente se movió) o 'sin_datos' (el nodo no estaba transmitiendo)."""
    await asyncio.sleep(2.5)   # 2 s de ventana + margen para que llegue un paquete posterior
    resultado = {str(nid): (estado_nodos[nid].get("resultado_cal") or "sin_datos") for nid in (1, 2)}
    print(f"[CALIBRACIÓN] Resultado enviado a la web: {resultado}")
    websockets.broadcast(clientes, json.dumps({"tipo": "calibracion", "nodos": resultado}))


def iniciar_grabacion_patron():
    """Prepara el servidor para capturar el ángulo máximo de 1 repetición correcta."""
    global grabando_patron, pico_patron_actual, pico_nodo2_patron
    grabando_patron = True
    pico_patron_actual = 0.0
    pico_nodo2_patron = 0.0
    print("[PATRÓN] Orden recibida desde la web. Esperando repetición (>30° y regreso <15°)...")


# =============================================================================
# BASE DE DATOS: todo se ejecuta en un hilo aparte con asyncio.to_thread,
# así una consulta lenta (o sin internet) nunca congela el bucle de 100 Hz.
# =============================================================================

async def en_hilo(funcion, *args):
    """Ejecuta una función de la BD en otro hilo. Si falla, avisa y devuelve None."""
    try:
        return await asyncio.to_thread(funcion, *args)
    except Exception as e:
        print(f"[BD] Error en {funcion.__name__}: {e}")
        return None


def en_segundo_plano(corrutina):
    """Lanza un guardado sin esperar a que termine (no bloquea la recepción UDP)."""
    tarea = asyncio.create_task(corrutina)
    tareas_bd.add(tarea)
    tarea.add_done_callback(tareas_bd.discard)


async def cargar_patron_desde_bd():
    """Busca el patrón activo del paciente y ejercicio elegidos y lo deja como referencia."""
    global angulo_patron, tolerancia_actual, patron_id_actual, inclinacion_patron
    patron_id_actual = None
    inclinacion_patron = None
    if paciente_id_actual is None or ejercicio_id_actual is None:
        return None
    patron = await en_hilo(db.patron_activo, paciente_id_actual, ejercicio_id_actual)
    if patron:
        patron_id_actual = patron["id"]
        angulo_patron = float(patron["angulo_principal_ref"])
        tolerancia_actual = float(patron["umbral_tolerancia"])
        if patron.get("inclinacion_postur_ref") is not None:
            inclinacion_patron = float(patron["inclinacion_postur_ref"])
        print(f"[BD] Patrón #{patron_id_actual} cargado: {angulo_patron}° ± {tolerancia_actual}°")
    else:
        print("[BD] Este paciente aún no tiene patrón para este ejercicio. Grábelo antes de la serie.")
    return patron


async def guardar_patron_bd(angulo_ref, inclinacion_ref, tolerancia):
    global patron_id_actual
    if paciente_id_actual is None or ejercicio_id_actual is None:
        print("[BD] Patrón no guardado: no hay paciente/ejercicio seleccionado en la web.")
        return
    patron = await en_hilo(db.guardar_patron, paciente_id_actual, ejercicio_id_actual,
                           angulo_ref, inclinacion_ref, tolerancia)
    if patron:
        patron_id_actual = patron["id"]
        print(f"[BD] Patrón #{patron_id_actual} guardado en PostgreSQL")


tarea_tolerancia = None


def programar_guardado_tolerancia():
    """El slider manda muchos valores seguidos; guardamos solo el último (1 s después)."""
    global tarea_tolerancia
    if patron_id_actual is None:
        return
    if tarea_tolerancia is not None:
        tarea_tolerancia.cancel()

    async def guardar_despues():
        await asyncio.sleep(1.0)
        await en_hilo(db.actualizar_tolerancia_patron, patron_id_actual, tolerancia_actual)

    tarea_tolerancia = asyncio.create_task(guardar_despues())


def registrar_repeticion_en_memoria(ahora, pico, incompleta):
    """Se llama al volver bajo UMBRAL_SUBIDA: suma +1 rep y la acumula en RAM hasta STOP."""
    global num_repeticion
    num_repeticion += 1

    motivos = []
    if rep_tuvo_exceso:
        motivos.append("Exceso de rango")
    if incompleta:
        motivos.append("Rango incompleto")
    if rep_tuvo_tronco:
        motivos.append("Inclinación excesiva (Nodo 2)")

    datos_rep = {
        "num_repeticion": num_repeticion,
        "tiempo_bajo_tension": round(ahora - rep_inicio, 2),
        "angulo_principal_max": round(pico, 1),
        "inclinacion_postural_max": round(rep_max_nodo2, 1) if estado_nodos[2]["visto"] else None,
        "tuvo_alerta": bool(motivos),
        "motivo_alerta": " + ".join(motivos) or None,
    }
    repeticiones_serie.append(datos_rep)
    print(f"[REP {num_repeticion}] TUT {datos_rep['tiempo_bajo_tension']} s | "
          f"peak {datos_rep['angulo_principal_max']}° | alerta: {datos_rep['motivo_alerta'] or 'no'}")

async def manejar_web(websocket):
    """Atiende la conexión WebSocket y recibe órdenes desde la web."""
    global tolerancia_actual, paciente_id_actual, ejercicio_id_actual
    global sesion_id_actual, numero_sesion_actual, inicio_serie, num_repeticion, alerta_incompleta_hasta
    clientes.add(websocket)
    print("Página web conectada")
    try:
        async for mensaje in websocket:
            try:
                datos_msg = json.loads(mensaje)
                accion = datos_msg.get("accion")

                if accion == "SELECCIONAR":
                    # El kinesiólogo eligió paciente/ejercicio: cargamos su patrón desde la BD
                    paciente_id_actual = datos_msg.get("paciente_id")
                    ejercicio_id_actual = datos_msg.get("ejercicio_id")
                    patron = await cargar_patron_desde_bd()
                    await websocket.send(json.dumps({
                        "tipo": "patron",
                        "existe": patron is not None,
                        "angulo_patron": angulo_patron,
                        "tolerancia": tolerancia_actual
                    }))

                elif accion == "START":
                    num_repeticion = 0
                    repeticiones_serie.clear()
                    alerta_incompleta_hasta = 0.0
                    inicio_serie = time.time()
                    await enviar_comando_udp("START")   # despierta nodos y resetea en_movimiento
                    if "paciente_id" in datos_msg:
                        paciente_id_actual = datos_msg.get("paciente_id")
                        ejercicio_id_actual = datos_msg.get("ejercicio_id")
                        await cargar_patron_desde_bd()
                    # La SERIE recién se guarda al detener (y solo si tuvo repeticiones).
                    # Aquí solo se asegura la SESIÓN: la abierta de la persona o una nueva.
                    sesion_id_actual = numero_sesion_actual = None
                    if paciente_id_actual is not None:
                        sesion = await en_hilo(db.obtener_o_crear_sesion_abierta, paciente_id_actual)
                        if sesion:
                            sesion_id_actual = sesion["id"]
                            numero_sesion_actual = sesion["numero"]
                    if sesion_id_actual:
                        print(f"[BD] Serie dentro de la sesión {numero_sesion_actual} "
                              f"(id {sesion_id_actual}) del paciente {paciente_id_actual}")
                    else:
                        print("[BD] La serie corre SIN guardar (no hay paciente o no hay conexión a la BD)")
                    websockets.broadcast(clientes, json.dumps({
                        "tipo": "serie_iniciada",
                        "sesion_id": sesion_id_actual,
                        "numero_sesion": numero_sesion_actual,
                        "guardando": paciente_id_actual is not None,
                        "repeticiones": 0
                    }))

                elif accion == "STOP":
                    await enviar_comando_udp("STOP")
                    total_reps = num_repeticion
                    reps_a_guardar = list(repeticiones_serie)
                    repeticiones_serie.clear()
                    duracion = max(0.0, time.time() - inicio_serie) if inicio_serie else 0.0

                    serie_id = None
                    numeros = None
                    guardadas = False
                    if paciente_id_actual is not None and reps_a_guardar:
                        # Respaldo: si al iniciar no se pudo abrir la sesión, se reintenta ahora
                        if sesion_id_actual is None:
                            sesion = await en_hilo(db.obtener_o_crear_sesion_abierta, paciente_id_actual)
                            sesion_id_actual = sesion["id"] if sesion else None
                        serie_id = await en_hilo(db.crear_serie, sesion_id_actual, paciente_id_actual,
                                                 patron_id_actual, ejercicio_id_actual, duracion)
                    if serie_id is not None:
                        for rep in reps_a_guardar:
                            rep["serie_id"] = serie_id
                        pendientes = await en_hilo(db.guardar_repeticiones_lote_con_respaldo, reps_a_guardar)
                        guardadas = (pendientes == 0)
                        numeros = await en_hilo(db.numeros_de_serie, serie_id)
                        etiqueta = (f"Serie {numeros['numero_serie']} de la sesión {numeros['numero_sesion']}"
                                    if numeros else f"Serie id {serie_id}")
                        print(f"[BD] {etiqueta} guardada: {len(reps_a_guardar)} rep(s) "
                              f"(pendientes en cola: {pendientes})")
                    elif paciente_id_actual is not None:
                        print("[BD] Serie con 0 repeticiones: no se guarda (calibración / patrón).")

                    if tareas_bd:
                        await asyncio.wait(list(tareas_bd), timeout=5)

                    websockets.broadcast(clientes, json.dumps({
                        "tipo": "serie_cerrada",
                        "serie_id": serie_id,
                        "sesion_id": numeros["sesion_id"] if numeros else sesion_id_actual,
                        "numero_serie": numeros["numero_serie"] if numeros else None,
                        "numero_sesion": numeros["numero_sesion"] if numeros else numero_sesion_actual,
                        "repeticiones": total_reps,
                        "guardadas": guardadas
                    }))

                elif accion == "CALIBRAR":
                    iniciar_calibracion_zeroing()
                elif accion == "GRABAR_PATRON":
                    iniciar_grabacion_patron()
                elif accion == "SET_TOLERANCIA":
                    tolerancia_actual = float(datos_msg.get("valor", 10.0))
                    programar_guardado_tolerancia()
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
    finally:
        clientes.discard(websocket)
        print("Página web desconectada")


def reenviar_start_a_nodos_caidos(ahora: float):
    """RNF6 - Reconexión automática: si un nodo se reinicia o pierde el WiFi durante la serie,
    al volver queda en Standby esperando START. Mientras la serie siga activa, se lo
    reenviamos (el firmware ignora START si ya está transmitiendo, así que no afecta a los demás)."""
    global ultimo_reenvio_start
    if not serie_activa or ahora - ultimo_reenvio_start < INTERVALO_REENVIO_START:
        return
    caidos = [nid for nid, info in estado_nodos.items() if ahora - info["ultimo_rx"] > 1.0]
    if not caidos:
        return
    ultimo_reenvio_start = ahora
    destinos = {(UDP_BROADCAST_IP, UDP_PORT)} | direcciones_de_nodos()
    for destino in destinos:
        try:
            sock.sendto(b"START", destino)
        except OSError:
            pass   # hotspot apagado: se reintenta en el próximo ciclo


async def monitorear_nodos():
    """Actualiza el estado de conexión de los nodos en la web cada 0.5 s
    y reactiva los nodos que se reconectan durante una serie."""
    while True:
        await asyncio.sleep(0.5)
        reenviar_start_a_nodos_caidos(time.time())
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
    global rep_inicio, rep_tuvo_exceso, rep_max_nodo2, pico_nodo2_patron
    global rep_tuvo_tronco, inclinacion_patron, rep_aviso_incompleto

    loop = asyncio.get_running_loop()
    print(f"Escuchando UDP en el puerto {UDP_PORT} (Broadcast habilitado)...")

    contador = 0
    alpha = 0.96
    print(f"[FILTRO] Usando filtro {'de Madgwick (beta=' + str(MADGWICK_BETA) + ')' if FILTRO == 'madgwick' else 'complementario'}")

    while True:
        try:
            data, addr = await loop.sock_recvfrom(sock, 1024)
        except ConnectionResetError:
            # Windows: si mandamos START/STOP a un puerto donde ya nadie escucha (ej. se cerró el
            # simulador), la siguiente lectura lanza este error. No es grave: seguimos escuchando.
            continue
        if len(data) != 17:
            continue

        nodo, t, ax, ay, az, gx, gy, gz = struct.unpack("<BIhhhhhh", data)
        if nodo not in estado_nodos:
            continue

        ahora = time.time()
        info = estado_nodos[nodo]

        if info["ip"] != addr[0] or info["puerto"] != addr[1]:
            info["ip"], info["puerto"] = addr[0], addr[1]
            print(f"[Red UDP] Nodo {nodo} detectado en {addr[0]}:{addr[1]}")

        if info["ultimo_t_ms"] is None:
            dt = 0.01
        else:
            dt = (t - info["ultimo_t_ms"]) / 1000.0
            if dt <= 0 or dt > 0.5:
                dt = 0.01

        if FILTRO == "madgwick":
            # Giroscopio: se resta el error medido al calibrar y se pasa a rad/s
            bx, by, bz = info["bias_gyro"]
            k = math.radians(1.0 / mg.GYRO_LSB_POR_GRADO)
            info["filtro"].actualizar((gx - bx) * k, (gy - by) * k, (gz - bz) * k, ax, ay, az, dt)
        else:
            ang_acel = calcular_inclinacion_3d(ax, ay, az)
            if info["ultimo_t_ms"] is None:
                info["angulo_filtrado"] = ang_acel
            else:
                vel_gyro = -gy / 131.0
                prediccion = info["angulo_filtrado"] + vel_gyro * dt
                info["angulo_filtrado"] = alpha * prediccion + (1.0 - alpha) * ang_acel

        info["ultimo_t_ms"] = t
        info["ultimo_rx"] = ahora
        info["visto"] = True

        # Calibración Zeroing (2 segundos): la postura actual pasa a ser 0°
        if ahora < calibrando_hasta:
            info["muestras_cal"].append(info["angulo_filtrado"])
            info["gyro_cal"].append((gx, gy, gz, ax, ay, az))
        elif info["muestras_cal"] or info["gyro_cal"]:
            # Mismo criterio de "quieto" para ambos filtros, así la web puede avisar si hubo movimiento
            bias, quieto = mg.estimar_bias_giroscopio(info["gyro_cal"])
            info["resultado_cal"] = "ok" if quieto else "movimiento"
            if FILTRO == "madgwick":
                if quieto:
                    info["bias_gyro"] = bias
                    print(f"[CALIBRACIÓN] Nodo {nodo} calibrado (Madgwick). Bias giroscopio: "
                          f"{tuple(round(v, 1) for v in bias)}")
                else:
                    # Si el paciente se movió, ese movimiento NO se toma como error del giroscopio
                    print(f"[CALIBRACIÓN] Nodo {nodo}: hubo movimiento durante la calibración. "
                          f"Se mantiene el bias anterior; repita la calibración con el paciente quieto.")
                info["q_ref"] = info["filtro"].q
                info["g_ref"] = mg.gravedad_en_sensor(info["filtro"].q)
            else:
                info["offset"] = sum(info["muestras_cal"]) / len(info["muestras_cal"])
                print(f"[CALIBRACIÓN] Nodo {nodo} calibrado! Offset fijado en {info['offset']:.1f}°")
            info["muestras_cal"] = []
            info["gyro_cal"] = []

        if FILTRO == "madgwick":
            # Se compara la dirección de la gravedad, así el Yaw (que no se puede corregir) no influye
            info["angulo_calibrado"] = angulo_madgwick_con_signo(info, nodo)
        else:
            signo_nodo = -1.0 if nodo == 1 else 1.0
            info["angulo_calibrado"] = signo_nodo * (info["angulo_filtrado"] - info["offset"])

        contador += 1
        if contador % ENVIAR_CADA != 0:
            continue

        nodos_info, nodo_timeout = armar_estado_nodos(ahora)
        n1_activo = nodos_info["1"]["online"]
        n2_activo = nodos_info["2"]["online"]

        # Qué segmento mide cada nodo lo define el ejercicio (tabla ejercicios).
        # Nodo 1 = ángulo principal (se compara con el patrón) | Nodo 2 = segmento secundario
        ang_nodo1 = estado_nodos[1]["angulo_calibrado"] if n1_activo else 0.0
        ang_nodo2 = estado_nodos[2]["angulo_calibrado"] if n2_activo else 0.0
        angulo_final = ang_nodo1 if n1_activo else ang_nodo2

        # Ángulo entre los dos nodos con cuaterniones: q_rel = q1* ⊗ q2, comparado con el de
        # la postura calibrada. Solo con Madgwick y los 2 nodos conectados (informativo).
        angulo_articular = None
        if FILTRO == "madgwick" and n1_activo and n2_activo:
            q1, q2 = estado_nodos[1]["filtro"].q, estado_nodos[2]["filtro"].q
            rel_ahora = mg.multiplicar(mg.conjugado(q1), q2)
            r1, r2 = estado_nodos[1]["q_ref"], estado_nodos[2]["q_ref"]
            if r1 is not None and r2 is not None:
                rel_ref = mg.multiplicar(mg.conjugado(r1), r2)
                angulo_articular = mg.angulo_de_rotacion(mg.multiplicar(mg.conjugado(rel_ref), rel_ahora))
            else:
                angulo_articular = mg.angulo_de_rotacion(rel_ahora)

        # --- GRABACIÓN DE PATRÓN Y EVALUACIÓN DEL RANGO DE MOVIMIENTO ---
        estado_eval = "OK"
        mensaje_eval = "En posición inicial. Listo para ejecutar."

        if grabando_patron:
            estado_eval = "GRABANDO"
            if angulo_final > pico_patron_actual:
                pico_patron_actual = angulo_final
            pico_nodo2_patron = mas_extremo(pico_nodo2_patron, ang_nodo2)
            mensaje_eval = f"Grabando patrón... Máximo actual: {pico_patron_actual:.1f}° (Vuelve a 0° para guardar)"

            if pico_patron_actual > 30.0 and angulo_final < 15.0:
                angulo_patron = round(pico_patron_actual, 1)
                grabando_patron = False
                patron_guardado_hasta = ahora + 2.0
                estado_eval = "PATRON_GUARDADO"
                mensaje_eval = f"¡Patrón guardado en {angulo_patron}°!"
                print(f"[PATRÓN] ¡Guardado con éxito en {angulo_patron}°!")
                incl_ref = round(pico_nodo2_patron, 1) if n2_activo else None
                inclinacion_patron = incl_ref
                en_segundo_plano(guardar_patron_bd(angulo_patron, incl_ref, tolerancia_actual))
        elif ahora < patron_guardado_hasta:
            estado_eval = "PATRON_GUARDADO"
            mensaje_eval = f"¡Patrón guardado en {angulo_patron}°!"
        else:
            limite_min = max(UMBRAL_SUBIDA, angulo_patron - tolerancia_actual)
            limite_max = angulo_patron + tolerancia_actual
            # Umbral para considerar que empezó una repetición: 30° en movimientos amplios,
            # pero proporcional al patrón en ejercicios de poco recorrido (nunca bajo 20°)
            umbral_inicio = max(UMBRAL_SUBIDA + 5.0, min(UMBRAL_BAJADA, 0.4 * angulo_patron))
            # Nodo 2: alerta si sale del rango del patrón (+ tolerancia), hacia adelante O hacia atrás
            exceso_nodo2 = False
            if inclinacion_patron is not None and n2_activo:
                nodo2_min, nodo2_max = rango_permitido_nodo2(inclinacion_patron, tolerancia_actual)
                exceso_nodo2 = ang_nodo2 > nodo2_max or ang_nodo2 < nodo2_min

            # Solo contamos ciclos mientras la serie esté activa (START -> STOP)
            if serie_activa:
                if angulo_final > umbral_inicio or (en_movimiento and angulo_final >= UMBRAL_SUBIDA):
                    if not en_movimiento:
                        en_movimiento = True
                        rep_inicio = ahora
                        rep_tuvo_exceso = False
                        rep_tuvo_tronco = False
                        rep_aviso_incompleto = False
                        rep_max_nodo2 = 0.0
                    if angulo_final > pico_repeticion_actual:
                        pico_repeticion_actual = angulo_final
                    rep_max_nodo2 = mas_extremo(rep_max_nodo2, ang_nodo2)
                    if exceso_nodo2:
                        rep_tuvo_tronco = True
                    # Rango incompleto EN EL MOMENTO: empezó a volver sin haber llegado a la meta
                    if (pico_repeticion_actual < limite_min and
                            angulo_final < pico_repeticion_actual - MARGEN_REGRESO and
                            not rep_aviso_incompleto):
                        rep_aviso_incompleto = True
                        alerta_incompleta_hasta = ahora + 2.0
                        ultimo_pico_fallido = pico_repeticion_actual
                elif en_movimiento and angulo_final < UMBRAL_SUBIDA:
                    incompleta = pico_repeticion_actual < limite_min
                    if incompleta and not rep_aviso_incompleto:
                        # Respaldo: repetición tan corta que volvió sin pasar por la detección en movimiento
                        alerta_incompleta_hasta = ahora + 2.0
                        ultimo_pico_fallido = pico_repeticion_actual
                    registrar_repeticion_en_memoria(ahora, pico_repeticion_actual, incompleta)
                    en_movimiento = False
                    pico_repeticion_actual = 0.0

            if angulo_final > limite_max:
                estado_eval = "EXCESO"
                if en_movimiento:
                    rep_tuvo_exceso = True
                mensaje_eval = f"¡Exceso de rango! {angulo_final:.1f}° supera el máximo de {limite_max:.1f}°."
            elif serie_activa and exceso_nodo2:
                estado_eval = "TRONCO"
                sentido = "hacia adelante" if ang_nodo2 > nodo2_max else "hacia atrás"
                mensaje_eval = (f"Nodo 2 inclinado {sentido}: {ang_nodo2:.1f}° fuera del rango permitido "
                                f"({nodo2_min:.1f}° a {nodo2_max:.1f}°, patrón {inclinacion_patron:.1f}° ± {tolerancia_actual:.0f}°).")
            elif ahora < alerta_incompleta_hasta:
                estado_eval = "INCOMPLETO"
                mensaje_eval = f"¡Rango incompleto! Llegaste a {ultimo_pico_fallido:.1f}° (Meta mín: {limite_min:.1f}°)."
            elif angulo_final >= limite_min:
                estado_eval = "META_OK"
                mensaje_eval = f"¡Rango objetivo alcanzado! ({angulo_final:.1f}° / Meta {angulo_patron:.1f}°)."
            elif en_movimiento:
                estado_eval = "MOVIMIENTO"
                mensaje_eval = f"En movimiento... ({angulo_final:.1f}° / Meta {angulo_patron:.1f}°)."

        payload = {
            "angulo_actual": round(angulo_final, 2),
            "angulo_nodo1": round(ang_nodo1, 2),
            "angulo_nodo2": round(ang_nodo2, 2),
            "angulo_articular": round(angulo_articular, 1) if angulo_articular is not None else None,
            "filtro": FILTRO,
            "angulo_patron": angulo_patron,
            "repeticiones": num_repeticion,
            "serie_activa": serie_activa,
            "estado_eval": estado_eval,
            "mensaje_eval": mensaje_eval,
            "nodos": nodos_info,
            "nodo_timeout": nodo_timeout
        }

        websockets.broadcast(clientes, json.dumps(payload))


async def main():
    # La API REST corre en su propio hilo (daemon: se cierra junto con el servidor)
    threading.Thread(target=api_rest.iniciar_api, daemon=True).start()

    async with websockets.serve(manejar_web, "127.0.0.1", 8000):
        print("WebSocket en ws://127.0.0.1:8000")
        await asyncio.gather(recibir_udp(), monitorear_nodos())


if __name__ == "__main__":
    asyncio.run(main())