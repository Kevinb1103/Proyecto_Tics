"""
API REST de BeepMotion (CRUD sobre PostgreSQL - RF8).

Usa solo la librería estándar de Python (http.server), sin frameworks.
servidor.py la arranca en un hilo aparte, así las consultas a la base de
datos nunca frenan el bucle de 100 Hz ni la alerta de 200 ms.

Además sirve la página web: abrir http://127.0.0.1:8001 en el navegador.

Rutas:
    GET    /api/ejercicios
    POST   /api/ejercicios
    GET    /api/ejercicios/<id>
    PUT    /api/ejercicios/<id>
    DELETE /api/ejercicios/<id>                (solo si ningún patrón lo usa)
    GET    /api/pacientes
    POST   /api/pacientes
    POST   /api/visitantes                    (body: {"nombre": "..."}; RUT automático VISITA-NNN)
    GET    /api/pacientes/<id>
    PUT    /api/pacientes/<id>
    DELETE /api/pacientes/<id>
    GET    /api/pacientes/<id>/sesiones       (sesiones de la persona, cada una con sus series)
    GET    /api/pacientes/<id>/patron?ejercicio_id=<id>
    PUT    /api/patrones/<id>                 (body: {"umbral_tolerancia": 12})
    POST   /api/sesiones                      (body: {"paciente_id": 3, "observaciones": "..."})
    GET    /api/sesiones/<id>
    PUT    /api/sesiones/<id>                 (body: {"observaciones": "...", "estado": "abierta"|"cerrada"})
    DELETE /api/sesiones/<id>                 (borra también sus series y repeticiones)
    GET    /api/series/ultima?paciente_id=<id>
    GET    /api/series/<id>                   (serie con sus repeticiones, para Resultados)
    DELETE /api/series/<id>
"""

import json
import os
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import psycopg2
import psycopg2.errors

from db import database as db

API_HOST = "0.0.0.0"
API_PORT = 8001
CARPETA_FRONTEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")


class ErrorPeticion(Exception):
    """Error de datos enviados por el cliente (responde 400/404/409)."""

    def __init__(self, codigo, mensaje):
        super().__init__(mensaje)
        self.codigo = codigo


def a_json(valor):
    """json.dumps no sabe convertir fechas ni Decimal; esta función le enseña."""
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return float(valor)
    raise TypeError(f"No se puede convertir {type(valor)} a JSON")


def numero_o_none(valor):
    if valor in (None, ""):
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        raise ErrorPeticion(400, f"'{valor}' no es un número válido")


def leer_datos_paciente(cuerpo):
    nombre = (cuerpo.get("nombre") or "").strip()
    rut = (cuerpo.get("rut") or "").strip()
    if not nombre or not rut:
        raise ErrorPeticion(400, "Nombre y RUT son obligatorios")
    return {
        "nombre": nombre,
        "rut": rut,
        "estatura_cm": numero_o_none(cuerpo.get("estatura_cm")),
        "peso_kg": numero_o_none(cuerpo.get("peso_kg")),
        "notas_clinicas": (cuerpo.get("notas_clinicas") or "").strip() or None,
    }


def texto_o_none(valor):
    valor = (valor or "").strip() if isinstance(valor, str) else valor
    return valor or None


def leer_datos_ejercicio(cuerpo):
    nombre = (cuerpo.get("nombre") or "").strip()
    etiqueta_1 = (cuerpo.get("etiqueta_angulo_1") or "").strip()
    if not nombre or not etiqueta_1:
        raise ErrorPeticion(400, "El nombre y lo que mide el Nodo 1 son obligatorios")
    nodos = numero_o_none(cuerpo.get("nodos_requeridos"))
    nodos = int(nodos) if nodos is not None else 2
    if not (1 <= nodos <= 4):
        raise ErrorPeticion(400, "Los nodos requeridos deben estar entre 1 y 4")
    return {
        "nombre": nombre,
        "descripcion": texto_o_none(cuerpo.get("descripcion")),
        "nodos_requeridos": nodos,
        "etiqueta_angulo_1": etiqueta_1,
        "etiqueta_angulo_2": texto_o_none(cuerpo.get("etiqueta_angulo_2")),
        "etiqueta_angulo_3": texto_o_none(cuerpo.get("etiqueta_angulo_3")),
    }


def entero(texto):
    try:
        return int(texto)
    except (TypeError, ValueError):
        raise ErrorPeticion(400, f"'{texto}' no es un id válido")


# -----------------------------------------------------------------------------
# Enrutador: decide qué función de la BD llamar según el método y la URL
# -----------------------------------------------------------------------------

def atender(metodo, partes, query, cuerpo):
    """partes = ruta dividida, ej: /api/pacientes/3/sesiones -> ['pacientes', '3', 'sesiones']"""

    # ---------------- Ejercicios (CRUD - RF8) ----------------
    if partes and partes[0] == "ejercicios":
        if len(partes) == 1:
            if metodo == "GET":
                return 200, db.listar_ejercicios()
            if metodo == "POST":
                return 201, db.crear_ejercicio(**leer_datos_ejercicio(cuerpo))

        if len(partes) == 2:
            ejercicio_id = entero(partes[1])
            if metodo == "GET":
                ejercicio = db.obtener_ejercicio(ejercicio_id)
                if ejercicio is None:
                    raise ErrorPeticion(404, "Ejercicio no encontrado")
                return 200, ejercicio
            if metodo == "PUT":
                ejercicio = db.actualizar_ejercicio(ejercicio_id, **leer_datos_ejercicio(cuerpo))
                if not isinstance(ejercicio, dict):
                    raise ErrorPeticion(404, "Ejercicio no encontrado")
                return 200, ejercicio
            if metodo == "DELETE":
                resultado = db.eliminar_ejercicio(ejercicio_id)
                if resultado == "no_existe":
                    raise ErrorPeticion(404, "Ejercicio no encontrado")
                if resultado == "en_uso":
                    raise ErrorPeticion(409, "No se puede eliminar: hay pacientes con patrones grabados "
                                             "para este ejercicio. Edítelo en vez de borrarlo.")
                return 200, {"ok": True}

    if partes == ["ranking"] and metodo == "GET":
        limite = entero(query.get("limite", [20])[0])
        return 200, db.obtener_ranking_repeticiones(limite)

    # ---------------- Pacientes ----------------
    # ---------------- Visitantes de la feria (registro rápido, solo nombre) ----------------
    if partes == ["visitantes"] and metodo == "POST":
        nombre = (cuerpo.get("nombre") or "").strip()
        if not nombre:
            raise ErrorPeticion(400, "Escriba el nombre del visitante")
        if len(nombre) > 120:
            raise ErrorPeticion(400, "El nombre es demasiado largo (máximo 120 caracteres)")
        return 201, db.crear_visitante(nombre)

    if partes and partes[0] == "pacientes":
        if len(partes) == 1:
            if metodo == "GET":
                return 200, db.listar_pacientes()
            if metodo == "POST":
                return 201, db.crear_paciente(**leer_datos_paciente(cuerpo))

        if len(partes) >= 2:
            paciente_id = entero(partes[1])

            if len(partes) == 2:
                if metodo == "GET":
                    paciente = db.obtener_paciente(paciente_id)
                    if paciente is None:
                        raise ErrorPeticion(404, "Paciente no encontrado")
                    return 200, paciente
                if metodo == "PUT":
                    paciente = db.actualizar_paciente(paciente_id, **leer_datos_paciente(cuerpo))
                    if not isinstance(paciente, dict):
                        raise ErrorPeticion(404, "Paciente no encontrado")
                    return 200, paciente
                if metodo == "DELETE":
                    if db.eliminar_paciente(paciente_id) == 0:
                        raise ErrorPeticion(404, "Paciente no encontrado")
                    return 200, {"ok": True}

            if len(partes) == 3 and partes[2] == "sesiones" and metodo == "GET":
                return 200, db.listar_sesiones(paciente_id)

            if len(partes) == 3 and partes[2] == "patron" and metodo == "GET":
                ejercicio_id = entero(query.get("ejercicio_id", [None])[0])
                return 200, db.patron_activo(paciente_id, ejercicio_id)

    # ---------------- Patrones ----------------
    if len(partes) == 2 and partes[0] == "patrones" and metodo == "PUT":
        tolerancia = numero_o_none(cuerpo.get("umbral_tolerancia"))
        if tolerancia is None or not (1 <= tolerancia <= 45):
            raise ErrorPeticion(400, "La tolerancia debe estar entre 1° y 45°")
        patron = db.actualizar_tolerancia_patron(entero(partes[1]), tolerancia)
        if not isinstance(patron, dict):
            raise ErrorPeticion(404, "Patrón no encontrado")
        return 200, patron

    # ---------------- Sesiones (agrupan series) ----------------
    if partes == ["sesiones"] and metodo == "POST":
        paciente_id = entero(cuerpo.get("paciente_id"))
        if db.obtener_paciente(paciente_id) is None:
            raise ErrorPeticion(404, "Paciente no encontrado")
        return 201, db.crear_sesion(paciente_id, texto_o_none(cuerpo.get("observaciones")))

    if len(partes) == 2 and partes[0] == "sesiones":
        sesion_id = entero(partes[1])
        if metodo == "GET":
            sesion = db.obtener_sesion(sesion_id)
            if sesion is None:
                raise ErrorPeticion(404, "Sesión no encontrada")
            return 200, sesion
        if metodo == "PUT":
            estado = cuerpo.get("estado")
            if estado not in (None, "abierta", "cerrada"):
                raise ErrorPeticion(400, "El estado debe ser 'abierta' o 'cerrada'")
            observaciones = cuerpo.get("observaciones")
            if observaciones is not None:
                observaciones = str(observaciones).strip()
            sesion = db.actualizar_sesion(sesion_id, observaciones, estado)
            if sesion is None:
                raise ErrorPeticion(404, "Sesión no encontrada")
            return 200, sesion
        if metodo == "DELETE":
            if db.eliminar_sesion(sesion_id) == 0:
                raise ErrorPeticion(404, "Sesión no encontrada")
            return 200, {"ok": True}

    # ---------------- Series (Iniciar -> Detener) ----------------
    if partes and partes[0] == "series":
        if partes == ["series", "ultima"] and metodo == "GET":
            pid = query.get("paciente_id", [None])[0]
            serie_id = db.ultima_serie_con_datos(entero(pid) if pid else None)
            return 200, (db.detalle_serie(serie_id) if serie_id else None)

        if len(partes) == 2:
            serie_id = entero(partes[1])
            if metodo == "GET":
                serie = db.detalle_serie(serie_id)
                if serie is None:
                    raise ErrorPeticion(404, "Serie no encontrada")
                return 200, serie
            if metodo == "DELETE":
                if db.eliminar_serie(serie_id) == 0:
                    raise ErrorPeticion(404, "Serie no encontrada")
                return 200, {"ok": True}

    raise ErrorPeticion(404, f"Ruta no encontrada: {metodo} /api/{'/'.join(partes)}")


# -----------------------------------------------------------------------------
# Manejador HTTP
# -----------------------------------------------------------------------------

class ManejadorAPI(SimpleHTTPRequestHandler):

    def _responder(self, codigo, datos):
        cuerpo = json.dumps(datos, default=a_json, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _procesar(self, metodo):
        url = urlparse(self.path)
        partes = [p for p in url.path.split("/") if p][1:]   # quita el "api" inicial
        query = parse_qs(url.query)

        try:
            cuerpo = {}
            largo = int(self.headers.get("Content-Length") or 0)
            if largo > 0:
                cuerpo = json.loads(self.rfile.read(largo).decode("utf-8"))

            codigo, datos = atender(metodo, partes, query, cuerpo)
            self._responder(codigo, datos)

        except ErrorPeticion as e:
            self._responder(e.codigo, {"error": str(e)})
        except json.JSONDecodeError:
            self._responder(400, {"error": "El cuerpo no es JSON válido"})
        except psycopg2.errors.UniqueViolation:
            self._responder(409, {"error": "Ya existe un paciente con ese RUT"})
        except (db.ErrorBaseDatos, psycopg2.OperationalError) as e:
            print(f"[API] Sin conexión a la BD: {e}")
            self._responder(503, {"error": "No hay conexión con la base de datos"})
        except Exception as e:
            print(f"[API] Error inesperado en {metodo} {self.path}: {e!r}")
            self._responder(500, {"error": f"Error interno: {e}"})

    def end_headers(self):
        # Que el navegador no use una copia vieja del HTML/CSS/JS después de actualizar el código
        if not self._es_api():
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _es_api(self):
        return self.path == "/api" or self.path.startswith("/api/")

    def do_GET(self):
        if self._es_api():
            self._procesar("GET")
        else:
            super().do_GET()   # archivos de la carpeta frontend (index.html, js, css)

    def do_POST(self):
        self._procesar("POST")

    def do_PUT(self):
        self._procesar("PUT")

    def do_DELETE(self):
        self._procesar("DELETE")

    def do_OPTIONS(self):
        # "Preflight" CORS: el navegador pregunta antes de un POST/PUT/DELETE con JSON
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def log_message(self, formato, *args):
        # Solo mostramos las llamadas a la API, no cada archivo estático
        if self._es_api():
            print(f"[API] {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")


def iniciar_api():
    manejador = partial(ManejadorAPI, directory=os.path.abspath(CARPETA_FRONTEND))
    servidor = ThreadingHTTPServer((API_HOST, API_PORT), manejador)
    print(f"API REST + página web en http://127.0.0.1:{API_PORT}")
    servidor.serve_forever()


if __name__ == "__main__":
    # Se puede correr sola para probar el CRUD sin los nodos
    iniciar_api()
