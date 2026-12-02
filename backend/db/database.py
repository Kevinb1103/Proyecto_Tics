"""
Capa de acceso a datos de BeepMotion (PostgreSQL).

Todas las consultas SQL del proyecto viven aquí. El resto del backend
(servidor.py y api_rest.py) solo llama a estas funciones.

Cada función abre una conexión, hace su trabajo y la cierra. Es lo más
simple y seguro cuando se llama desde varios hilos a la vez (la API REST
y el servidor en tiempo real), y como guardamos solo un resumen por
repetición, son pocas conexiones por minuto.
"""

import os
import threading

import psycopg2
import psycopg2.errors
import psycopg2.extras

# --- Credenciales -----------------------------------------------------------
# La URL de conexión se lee de backend/db/config_local.py (NO se sube a GitHub)
# o de la variable de entorno DATABASE_URL.
try:
    from db.config_local import DATABASE_URL
except ImportError:
    DATABASE_URL = os.environ.get("DATABASE_URL")


class ErrorBaseDatos(Exception):
    """Error al conectarse o consultar la base de datos."""


def conectar():
    if not DATABASE_URL:
        raise ErrorBaseDatos(
            "Falta DATABASE_URL. Crea backend/db/config_local.py a partir de config_local.example.py"
        )
    try:
        return psycopg2.connect(DATABASE_URL, connect_timeout=5)
    except psycopg2.OperationalError as e:
        raise ErrorBaseDatos(f"No hay conexión con la base de datos: {e}") from e


def consultar(sql, params=(), uno=False):
    """Ejecuta un SELECT y devuelve una lista de diccionarios (o uno solo si uno=True)."""
    con = conectar()
    try:
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            filas = cur.fetchall()
        con.commit()
    finally:
        con.close()
    filas = [dict(f) for f in filas]
    if uno:
        return filas[0] if filas else None
    return filas


def ejecutar(sql, params=()):
    """Ejecuta un INSERT/UPDATE/DELETE. Si la consulta tiene RETURNING, devuelve esa fila."""
    con = conectar()
    try:
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            fila = cur.fetchone() if cur.description else None
            filas_afectadas = cur.rowcount
        con.commit()
    finally:
        con.close()
    return dict(fila) if fila else filas_afectadas


# =============================================================================
# EJERCICIOS
# =============================================================================

def listar_ejercicios():
    """Ejercicios con cuántos patrones y sesiones los usan (para saber si se pueden borrar)."""
    return consultar("""
        SELECT e.*,
               (SELECT COUNT(*) FROM patrones pa WHERE pa.ejercicio_id = e.id) AS total_patrones,
               (SELECT COUNT(*) FROM sesiones s
                  JOIN patrones pa ON pa.id = s.patron_id
                 WHERE pa.ejercicio_id = e.id) AS total_sesiones
        FROM ejercicios e
        ORDER BY e.id
    """)


def obtener_ejercicio(ejercicio_id):
    return consultar("SELECT * FROM ejercicios WHERE id = %s", (ejercicio_id,), uno=True)


def crear_ejercicio(nombre, descripcion=None, nodos_requeridos=2,
                    etiqueta_angulo_1=None, etiqueta_angulo_2=None, etiqueta_angulo_3=None):
    return ejecutar("""
        INSERT INTO ejercicios (nombre, descripcion, nodos_requeridos,
                                etiqueta_angulo_1, etiqueta_angulo_2, etiqueta_angulo_3)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
    """, (nombre, descripcion, nodos_requeridos, etiqueta_angulo_1, etiqueta_angulo_2, etiqueta_angulo_3))


def actualizar_ejercicio(ejercicio_id, nombre, descripcion=None, nodos_requeridos=2,
                         etiqueta_angulo_1=None, etiqueta_angulo_2=None, etiqueta_angulo_3=None):
    return ejecutar("""
        UPDATE ejercicios
        SET nombre = %s, descripcion = %s, nodos_requeridos = %s,
            etiqueta_angulo_1 = %s, etiqueta_angulo_2 = %s, etiqueta_angulo_3 = %s
        WHERE id = %s
        RETURNING *
    """, (nombre, descripcion, nodos_requeridos, etiqueta_angulo_1, etiqueta_angulo_2,
          etiqueta_angulo_3, ejercicio_id))


def eliminar_ejercicio(ejercicio_id):
    """Solo se borra si ningún patrón lo usa: así nunca se pierde el historial de un paciente.
    Devuelve 'borrado', 'no_existe' o 'en_uso'."""
    en_uso = consultar("SELECT COUNT(*) AS n FROM patrones WHERE ejercicio_id = %s",
                       (ejercicio_id,), uno=True)["n"]
    if en_uso > 0:
        return "en_uso"
    borrados = ejecutar("DELETE FROM ejercicios WHERE id = %s", (ejercicio_id,))
    return "borrado" if borrados else "no_existe"


# =============================================================================
# PACIENTES (CRUD completo - RF8)
# =============================================================================

def listar_pacientes():
    """Pacientes con su patrón activo más reciente (si tienen uno)."""
    return consultar("""
        SELECT p.*,
               pa.id                AS patron_id,
               pa.angulo_principal_ref,
               pa.umbral_tolerancia,
               e.nombre             AS ejercicio_patron,
               (SELECT COUNT(*) FROM sesiones s WHERE s.paciente_id = p.id) AS total_sesiones
        FROM pacientes p
        LEFT JOIN LATERAL (
            SELECT * FROM patrones
            WHERE paciente_id = p.id AND activo
            ORDER BY id DESC LIMIT 1
        ) pa ON TRUE
        LEFT JOIN ejercicios e ON e.id = pa.ejercicio_id
        ORDER BY p.nombre
    """)


def obtener_paciente(paciente_id):
    return consultar("SELECT * FROM pacientes WHERE id = %s", (paciente_id,), uno=True)


def crear_paciente(nombre, rut, estatura_cm=None, peso_kg=None, notas_clinicas=None):
    return ejecutar("""
        INSERT INTO pacientes (nombre, rut, estatura_cm, peso_kg, notas_clinicas)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING *
    """, (nombre, rut, estatura_cm, peso_kg, notas_clinicas))


def crear_visitante(nombre):
    """Registro rápido para la feria: solo el nombre. El RUT (obligatorio y único en la tabla)
    se reemplaza por un identificador correlativo VISITA-001, VISITA-002, ..."""
    for _ in range(5):   # por si dos computadores registran al mismo tiempo
        ultimo = consultar("""
            SELECT COALESCE(MAX(CAST(SUBSTRING(rut FROM 8) AS INTEGER)), 0) AS n
            FROM pacientes WHERE rut ~ '^VISITA-[0-9]+$'
        """, uno=True)["n"]
        identificador = f"VISITA-{ultimo + 1:03d}"
        try:
            return crear_paciente(nombre, identificador, None, None, "Visitante de la Feria de Proyectos")
        except psycopg2.errors.UniqueViolation:
            continue
    raise ErrorBaseDatos("No se pudo generar un identificador de visitante, intente de nuevo")


def actualizar_paciente(paciente_id, nombre, rut, estatura_cm=None, peso_kg=None, notas_clinicas=None):
    return ejecutar("""
        UPDATE pacientes
        SET nombre = %s, rut = %s, estatura_cm = %s, peso_kg = %s, notas_clinicas = %s
        WHERE id = %s
        RETURNING *
    """, (nombre, rut, estatura_cm, peso_kg, notas_clinicas, paciente_id))


def eliminar_paciente(paciente_id):
    """Borra al paciente y todo su historial, en orden y en una sola transacción.
    Así funciona aunque las claves foráneas no tengan ON DELETE CASCADE."""
    con = conectar()
    try:
        with con.cursor() as cur:
            cur.execute("""DELETE FROM repeticiones WHERE sesion_id IN
                           (SELECT id FROM sesiones WHERE paciente_id = %s)""", (paciente_id,))
            cur.execute("DELETE FROM sesiones WHERE paciente_id = %s", (paciente_id,))
            cur.execute("DELETE FROM patrones WHERE paciente_id = %s", (paciente_id,))
            cur.execute("DELETE FROM pacientes WHERE id = %s", (paciente_id,))
            borrados = cur.rowcount
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return borrados


# =============================================================================
# PATRONES (RF4)
# =============================================================================

def patron_activo(paciente_id, ejercicio_id):
    return consultar("""
        SELECT * FROM patrones
        WHERE paciente_id = %s AND ejercicio_id = %s AND activo
        ORDER BY id DESC LIMIT 1
    """, (paciente_id, ejercicio_id), uno=True)


def guardar_patron(paciente_id, ejercicio_id, angulo_ref, inclinacion_ref, tolerancia):
    """Desactiva el patrón anterior (se conserva como historial) y crea uno nuevo activo."""
    con = conectar()
    try:
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""UPDATE patrones SET activo = FALSE
                           WHERE paciente_id = %s AND ejercicio_id = %s""",
                        (paciente_id, ejercicio_id))
            cur.execute("""
                INSERT INTO patrones (paciente_id, ejercicio_id, angulo_principal_ref,
                                      inclinacion_postur_ref, umbral_tolerancia, activo)
                VALUES (%s, %s, %s, %s, %s, TRUE)
                RETURNING *
            """, (paciente_id, ejercicio_id, angulo_ref, inclinacion_ref, tolerancia))
            patron = dict(cur.fetchone())
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return patron


def actualizar_tolerancia_patron(patron_id, tolerancia):
    return ejecutar("UPDATE patrones SET umbral_tolerancia = %s WHERE id = %s RETURNING *",
                    (tolerancia, patron_id))


# =============================================================================
# SESIONES
# =============================================================================

def crear_sesion(paciente_id, patron_id=None, observaciones=None):
    fila = ejecutar("""
        INSERT INTO sesiones (paciente_id, patron_id, fecha_hora, observaciones)
        VALUES (%s, %s, NOW(), %s)
        RETURNING id
    """, (paciente_id, patron_id, observaciones))
    return fila["id"]


def asignar_patron_a_sesion(sesion_id, patron_id):
    return ejecutar("UPDATE sesiones SET patron_id = %s WHERE id = %s", (patron_id, sesion_id))


def actualizar_observaciones_sesion(sesion_id, observaciones):
    return ejecutar("UPDATE sesiones SET observaciones = %s WHERE id = %s RETURNING *",
                    (observaciones, sesion_id))


def eliminar_sesion(sesion_id):
    con = conectar()
    try:
        with con.cursor() as cur:
            cur.execute("DELETE FROM repeticiones WHERE sesion_id = %s", (sesion_id,))
            cur.execute("DELETE FROM sesiones WHERE id = %s", (sesion_id,))
            borrados = cur.rowcount
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return borrados


def listar_sesiones(paciente_id):
    """Historial de sesiones de un paciente con un resumen de cada una."""
    return consultar("""
        SELECT s.id, s.fecha_hora, s.observaciones, s.patron_id,
               e.nombre AS ejercicio,
               COUNT(r.id)                          AS total_reps,
               COUNT(r.id) FILTER (WHERE r.tuvo_alerta) AS reps_con_alerta,
               ROUND(AVG(r.tiempo_bajo_tension)::numeric, 2) AS tut_promedio
        FROM sesiones s
        LEFT JOIN patrones pa   ON pa.id = s.patron_id
        LEFT JOIN ejercicios e  ON e.id = pa.ejercicio_id
        LEFT JOIN repeticiones r ON r.sesion_id = s.id
        WHERE s.paciente_id = %s
        GROUP BY s.id, e.nombre
        ORDER BY s.fecha_hora DESC
    """, (paciente_id,))


def detalle_sesion(sesion_id):
    """Sesión + paciente + patrón + todas sus repeticiones (para Análisis Post-Serie)."""
    sesion = consultar("""
        SELECT s.id, s.fecha_hora, s.observaciones,
               p.id AS paciente_id, p.nombre AS paciente, p.rut,
               pa.angulo_principal_ref, pa.umbral_tolerancia,
               e.nombre AS ejercicio,
               e.etiqueta_angulo_1, e.etiqueta_angulo_2, e.etiqueta_angulo_3
        FROM sesiones s
        JOIN pacientes p        ON p.id = s.paciente_id
        LEFT JOIN patrones pa   ON pa.id = s.patron_id
        LEFT JOIN ejercicios e  ON e.id = pa.ejercicio_id
        WHERE s.id = %s
    """, (sesion_id,), uno=True)
    if sesion is None:
        return None
    sesion["repeticiones"] = consultar("""
        SELECT r.*,
               ROUND(ABS(r.angulo_principal_max - pa.angulo_principal_ref)::numeric, 1) AS desviacion_patron
        FROM repeticiones r
        JOIN sesiones s       ON s.id = r.sesion_id
        LEFT JOIN patrones pa ON pa.id = s.patron_id
        WHERE r.sesion_id = %s
        ORDER BY r.num_repeticion
    """, (sesion_id,))
    return sesion


def ultima_sesion_con_datos(paciente_id=None):
    """Id de la sesión más reciente que tenga al menos una repetición."""
    filtro = "WHERE s.paciente_id = %s" if paciente_id else ""
    params = (paciente_id,) if paciente_id else ()
    fila = consultar(f"""
        SELECT s.id FROM sesiones s
        JOIN repeticiones r ON r.sesion_id = s.id
        {filtro}
        ORDER BY s.fecha_hora DESC, s.id DESC
        LIMIT 1
    """, params, uno=True)
    return fila["id"] if fila else None


# =============================================================================
# REPETICIONES (persistencia por síntesis de eventos - RNF3)
# =============================================================================

def guardar_repeticion(sesion_id, num_repeticion, tiempo_bajo_tension, angulo_principal_max,
                       inclinacion_postural_max, tuvo_alerta, motivo_alerta,
                       desviacion_articular_max=None):
    return ejecutar("""
        INSERT INTO repeticiones (sesion_id, num_repeticion, tiempo_bajo_tension,
                                  angulo_principal_max, desviacion_articular_max,
                                  inclinacion_postural_max, tuvo_alerta, motivo_alerta)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (sesion_id, num_repeticion, tiempo_bajo_tension, angulo_principal_max,
          desviacion_articular_max, inclinacion_postural_max, tuvo_alerta, motivo_alerta))


# Cola de respaldo: si se corta internet a mitad de la serie, las repeticiones
# quedan aquí y se suben apenas vuelva la conexión (tratamiento de pérdida de conexión).
_pendientes = []
_lock_pendientes = threading.Lock()


def guardar_repeticion_con_respaldo(datos_rep):
    """datos_rep es un dict con las mismas claves que los parámetros de guardar_repeticion.
    Devuelve cuántas repeticiones quedaron pendientes por subir."""
    with _lock_pendientes:
        _pendientes.append(datos_rep)
        while _pendientes:
            try:
                guardar_repeticion(**_pendientes[0])
            except (ErrorBaseDatos, psycopg2.OperationalError) as e:
                # Problema de red: se deja en la cola y se reintenta en la próxima repetición
                print(f"[BD] Sin conexión, {len(_pendientes)} repetición(es) en espera: {e}")
                break
            except psycopg2.Error as e:
                # Dato inválido (ej. la sesión ya no existe): se descarta para no bloquear la cola
                print(f"[BD] Repetición descartada por error de datos: {e}")
            _pendientes.pop(0)
        return len(_pendientes)

def guardar_repeticiones_lote(lista_reps):
    """Inserta todas las repeticiones de una serie en una sola transacción."""
    if not lista_reps:
        return 0
    filas = [
        (
            r["sesion_id"],
            r["num_repeticion"],
            r["tiempo_bajo_tension"],
            r["angulo_principal_max"],
            r.get("desviacion_articular_max"),
            r.get("inclinacion_postural_max"),
            r.get("tuvo_alerta", False),
            r.get("motivo_alerta"),
        )
        for r in lista_reps
    ]
    con = conectar()
    try:
        with con.cursor() as cur:
            psycopg2.extras.execute_values(
                cur,
                """
                INSERT INTO repeticiones (
                    sesion_id, num_repeticion, tiempo_bajo_tension,
                    angulo_principal_max, desviacion_articular_max,
                    inclinacion_postural_max, tuvo_alerta, motivo_alerta
                ) VALUES %s
                """,
                filas,
            )
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return len(filas)


def guardar_repeticiones_lote_con_respaldo(lista_reps):
    """Encola las repeticiones de la serie y las sube juntas en STOP.
    Devuelve cuántas quedaron pendientes si se cortó internet."""
    with _lock_pendientes:
        _pendientes.extend(lista_reps)
        if not _pendientes:
            return 0
        try:
            guardar_repeticiones_lote(_pendientes)
            _pendientes.clear()
        except (ErrorBaseDatos, psycopg2.OperationalError) as e:
            print(f"[BD] Sin conexión, {len(_pendientes)} repetición(es) en espera: {e}")
        except psycopg2.Error as e:
            print(f"[BD] Error de datos en lote ({e}); reintentando fila por fila...")
            restantes = []
            for rep in _pendientes:
                try:
                    guardar_repeticion(**rep)
                except (ErrorBaseDatos, psycopg2.OperationalError):
                    restantes.append(rep)
                except psycopg2.Error as err_fila:
                    print(f"[BD] Repetición descartada por error de datos: {err_fila}")
            _pendientes[:] = restantes
        return len(_pendientes)


# =============================================================================
# RANKING DE REPETICIONES (Top por paciente para feria / landing)
# =============================================================================

def obtener_ranking_repeticiones(limite=20):
    """Mejor serie de cada participante contando SOLO las repeticiones sin alerta
    (sin exceso, rango completo y Nodo 2 dentro de lo permitido), de mayor a menor."""
    return consultar("""
        WITH reps_por_sesion AS (
            SELECT
                s.id AS sesion_id,
                s.paciente_id,
                s.fecha_hora,
                COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS total_reps
            FROM sesiones s
            JOIN repeticiones r ON r.sesion_id = s.id
            GROUP BY s.id, s.paciente_id, s.fecha_hora
        )
        SELECT
            p.id AS paciente_id,
            p.nombre,
            MAX(rs.total_reps) AS max_repeticiones,
            COUNT(rs.sesion_id)::INTEGER AS total_series,
            MAX(rs.fecha_hora) AS ultima_sesion
        FROM pacientes p
        JOIN reps_por_sesion rs ON rs.paciente_id = p.id
        GROUP BY p.id, p.nombre
        HAVING MAX(rs.total_reps) > 0
        ORDER BY max_repeticiones DESC, ultima_sesion DESC
        LIMIT %s
    """, (limite,))