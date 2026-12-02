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
    """Ejercicios con cuántos patrones y series los usan (para saber si se pueden borrar)."""
    return consultar("""
        SELECT e.*,
               (SELECT COUNT(*) FROM patrones pa WHERE pa.ejercicio_id = e.id) AS total_patrones,
               (SELECT COUNT(*) FROM series s WHERE s.ejercicio_id = e.id) AS total_series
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
               (SELECT COUNT(*) FROM sesiones se WHERE se.paciente_id = p.id) AS total_sesiones,
               (SELECT COUNT(*) FROM series s WHERE s.paciente_id = p.id) AS total_series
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
            cur.execute("""DELETE FROM repeticiones WHERE serie_id IN
                           (SELECT id FROM series WHERE paciente_id = %s)""", (paciente_id,))
            cur.execute("DELETE FROM series WHERE paciente_id = %s", (paciente_id,))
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
# SESIONES (agrupan las series de una persona) y SERIES (Iniciar -> Detener)
#
# La numeración que ve el usuario es POR PERSONA y se calcula al consultar:
#   "Sesión 2" = segunda sesión de esa persona;  "Serie 3" = tercera serie de esa sesión.
# Los id de la base no cambian (y no se muestran).
# =============================================================================

# Número de cada sesión dentro de su persona (subconsulta reutilizable)
_SESIONES_NUMERADAS = """
    SELECT se.*,
           ROW_NUMBER() OVER (PARTITION BY se.paciente_id ORDER BY se.fecha_inicio, se.id) AS numero
    FROM sesiones se
"""

# Número de cada serie dentro de su sesión
_SERIES_NUMERADAS = """
    SELECT s.*,
           ROW_NUMBER() OVER (PARTITION BY s.sesion_id ORDER BY s.fecha_hora, s.id) AS numero
    FROM series s
"""


def crear_sesion(paciente_id, observaciones=None):
    """Abre una sesión nueva para la persona. Si tenía otra abierta, se cierra
    (cada persona tiene a lo más una sesión abierta)."""
    con = conectar()
    try:
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""UPDATE sesiones SET estado = 'cerrada', fecha_fin = NOW()
                           WHERE paciente_id = %s AND estado = 'abierta'""", (paciente_id,))
            cur.execute("""INSERT INTO sesiones (paciente_id, observaciones)
                           VALUES (%s, %s) RETURNING id""", (paciente_id, observaciones))
            sesion_id = cur.fetchone()["id"]
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return obtener_sesion(sesion_id)


def obtener_sesion(sesion_id):
    """Sesión con su número por persona y un resumen de sus series."""
    return consultar(f"""
        SELECT se.id, se.paciente_id, se.numero, se.fecha_inicio, se.fecha_fin,
               se.observaciones, se.estado,
               p.nombre AS paciente,
               COUNT(DISTINCT s.id)::INTEGER AS total_series,
               COUNT(r.id)::INTEGER AS total_reps,
               COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS reps_sin_alerta
        FROM ({_SESIONES_NUMERADAS}) se
        JOIN pacientes p ON p.id = se.paciente_id
        LEFT JOIN series s       ON s.sesion_id = se.id
        LEFT JOIN repeticiones r ON r.serie_id = s.id
        WHERE se.id = %s
        GROUP BY se.id, se.paciente_id, se.numero, se.fecha_inicio, se.fecha_fin,
                 se.observaciones, se.estado, p.nombre
    """, (sesion_id,), uno=True)


def sesion_abierta(paciente_id):
    """Id de la sesión abierta de la persona, o None."""
    fila = consultar("""SELECT id FROM sesiones WHERE paciente_id = %s AND estado = 'abierta'
                        ORDER BY fecha_inicio DESC, id DESC LIMIT 1""", (paciente_id,), uno=True)
    return fila["id"] if fila else None


def obtener_o_crear_sesion_abierta(paciente_id):
    """Al iniciar una serie: usa la sesión abierta de la persona o crea una automáticamente."""
    sesion_id = sesion_abierta(paciente_id)
    if sesion_id is not None:
        return obtener_sesion(sesion_id)
    return crear_sesion(paciente_id, None)


def listar_sesiones(paciente_id):
    """Sesiones de una persona (la más reciente primero), cada una con sus series numeradas."""
    sesiones = consultar(f"""
        SELECT se.id, se.numero, se.fecha_inicio, se.fecha_fin, se.observaciones, se.estado,
               COUNT(DISTINCT s.id)::INTEGER AS total_series,
               COUNT(r.id)::INTEGER AS total_reps,
               COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS reps_sin_alerta
        FROM ({_SESIONES_NUMERADAS}) se
        LEFT JOIN series s       ON s.sesion_id = se.id
        LEFT JOIN repeticiones r ON r.serie_id = s.id
        WHERE se.paciente_id = %s
        GROUP BY se.id, se.numero, se.fecha_inicio, se.fecha_fin, se.observaciones, se.estado
        ORDER BY se.fecha_inicio DESC, se.id DESC
    """, (paciente_id,))
    if not sesiones:
        return []
    series = consultar(f"""
        SELECT s.id, s.sesion_id, s.numero, s.fecha_hora,
               e.nombre AS ejercicio,
               COUNT(r.id)::INTEGER AS total_reps,
               COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS reps_sin_alerta,
               ROUND(AVG(r.tiempo_bajo_tension)::numeric, 2) AS tut_promedio
        FROM ({_SERIES_NUMERADAS}) s
        LEFT JOIN patrones pa    ON pa.id = s.patron_id
        LEFT JOIN ejercicios e   ON e.id = COALESCE(s.ejercicio_id, pa.ejercicio_id)
        LEFT JOIN repeticiones r ON r.serie_id = s.id
        WHERE s.paciente_id = %s
        GROUP BY s.id, s.sesion_id, s.numero, s.fecha_hora, e.nombre
        ORDER BY s.fecha_hora, s.id
    """, (paciente_id,))
    por_sesion = {}
    for serie in series:
        por_sesion.setdefault(serie["sesion_id"], []).append(serie)
    for sesion in sesiones:
        sesion["series"] = por_sesion.get(sesion["id"], [])
    return sesiones


def actualizar_sesion(sesion_id, observaciones=None, estado=None):
    """Cambia las notas y/o el estado. Reabrir una sesión cierra la otra abierta de esa persona."""
    con = conectar()
    try:
        with con.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT paciente_id FROM sesiones WHERE id = %s", (sesion_id,))
            fila = cur.fetchone()
            if fila is None:
                return None
            if observaciones is not None:
                cur.execute("UPDATE sesiones SET observaciones = %s WHERE id = %s",
                            (observaciones or None, sesion_id))
            if estado == "cerrada":
                cur.execute("""UPDATE sesiones SET estado = 'cerrada', fecha_fin = COALESCE(fecha_fin, NOW())
                               WHERE id = %s""", (sesion_id,))
            elif estado == "abierta":
                cur.execute("""UPDATE sesiones SET estado = 'cerrada', fecha_fin = NOW()
                               WHERE paciente_id = %s AND estado = 'abierta' AND id <> %s""",
                            (fila["paciente_id"], sesion_id))
                cur.execute("UPDATE sesiones SET estado = 'abierta', fecha_fin = NULL WHERE id = %s",
                            (sesion_id,))
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return obtener_sesion(sesion_id)


def eliminar_sesion(sesion_id):
    """Borra la sesión con todas sus series y repeticiones."""
    con = conectar()
    try:
        with con.cursor() as cur:
            cur.execute("""DELETE FROM repeticiones WHERE serie_id IN
                           (SELECT id FROM series WHERE sesion_id = %s)""", (sesion_id,))
            cur.execute("DELETE FROM series WHERE sesion_id = %s", (sesion_id,))
            cur.execute("DELETE FROM sesiones WHERE id = %s", (sesion_id,))
            borrados = cur.rowcount
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return borrados


def crear_serie(sesion_id, paciente_id, patron_id=None, ejercicio_id=None, duracion_s=0.0):
    """Se llama al DETENER y solo si hubo repeticiones. La fecha es la de inicio de la serie."""
    fila = ejecutar("""
        INSERT INTO series (sesion_id, paciente_id, patron_id, ejercicio_id, fecha_hora)
        VALUES (%s, %s, %s, %s, NOW() - make_interval(secs => %s))
        RETURNING id
    """, (sesion_id, paciente_id, patron_id, ejercicio_id, float(duracion_s)))
    return fila["id"]


def numeros_de_serie(serie_id):
    """{'numero_serie': 3, 'numero_sesion': 2} para mostrar 'Sesión 2 · Serie 3'."""
    return consultar(f"""
        SELECT s.numero AS numero_serie, se.numero AS numero_sesion, se.id AS sesion_id
        FROM ({_SERIES_NUMERADAS}) s
        LEFT JOIN ({_SESIONES_NUMERADAS}) se ON se.id = s.sesion_id
        WHERE s.id = %s
    """, (serie_id,), uno=True)


def eliminar_serie(serie_id):
    con = conectar()
    try:
        with con.cursor() as cur:
            cur.execute("DELETE FROM repeticiones WHERE serie_id = %s", (serie_id,))
            cur.execute("DELETE FROM series WHERE id = %s", (serie_id,))
            borrados = cur.rowcount
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return borrados


def detalle_serie(serie_id):
    """Serie + persona + patrón + sus repeticiones (para la pestaña Resultados)."""
    serie = consultar(f"""
        SELECT s.id, s.fecha_hora, s.observaciones, s.sesion_id,
               s.numero AS numero_serie, se.numero AS numero_sesion,
               p.id AS paciente_id, p.nombre AS paciente, p.rut,
               pa.angulo_principal_ref, pa.umbral_tolerancia,
               e.nombre AS ejercicio,
               e.etiqueta_angulo_1, e.etiqueta_angulo_2, e.etiqueta_angulo_3
        FROM ({_SERIES_NUMERADAS}) s
        LEFT JOIN ({_SESIONES_NUMERADAS}) se ON se.id = s.sesion_id
        JOIN pacientes p        ON p.id = s.paciente_id
        LEFT JOIN patrones pa   ON pa.id = s.patron_id
        LEFT JOIN ejercicios e  ON e.id = COALESCE(s.ejercicio_id, pa.ejercicio_id)
        WHERE s.id = %s
    """, (serie_id,), uno=True)
    if serie is None:
        return None
    serie["repeticiones"] = consultar("""
        SELECT r.*,
               ROUND(ABS(r.angulo_principal_max - pa.angulo_principal_ref)::numeric, 1) AS desviacion_patron
        FROM repeticiones r
        JOIN series s         ON s.id = r.serie_id
        LEFT JOIN patrones pa ON pa.id = s.patron_id
        WHERE r.serie_id = %s
        ORDER BY r.num_repeticion
    """, (serie_id,))
    return serie


def ultima_serie_con_datos(paciente_id=None):
    """Id de la serie más reciente que tenga al menos una repetición."""
    filtro = "WHERE s.paciente_id = %s" if paciente_id else ""
    params = (paciente_id,) if paciente_id else ()
    fila = consultar(f"""
        SELECT s.id FROM series s
        JOIN repeticiones r ON r.serie_id = s.id
        {filtro}
        ORDER BY s.fecha_hora DESC, s.id DESC
        LIMIT 1
    """, params, uno=True)
    return fila["id"] if fila else None


# =============================================================================
# REPETICIONES (persistencia por síntesis de eventos - RNF3)
# =============================================================================

def guardar_repeticion(serie_id, num_repeticion, tiempo_bajo_tension, angulo_principal_max,
                       inclinacion_postural_max, tuvo_alerta, motivo_alerta,
                       desviacion_articular_max=None):
    return ejecutar("""
        INSERT INTO repeticiones (serie_id, num_repeticion, tiempo_bajo_tension,
                                  angulo_principal_max, desviacion_articular_max,
                                  inclinacion_postural_max, tuvo_alerta, motivo_alerta)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
    """, (serie_id, num_repeticion, tiempo_bajo_tension, angulo_principal_max,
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
                # Dato inválido (ej. la serie ya no existe): se descarta para no bloquear la cola
                print(f"[BD] Repetición descartada por error de datos: {e}")
            _pendientes.pop(0)
        return len(_pendientes)

def guardar_repeticiones_lote(lista_reps):
    """Inserta todas las repeticiones de una serie en una sola transacción."""
    if not lista_reps:
        return 0
    filas = [
        (
            r["serie_id"],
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
                    serie_id, num_repeticion, tiempo_bajo_tension,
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
        WITH reps_por_serie AS (
            SELECT
                s.id AS serie_id,
                s.paciente_id,
                s.fecha_hora,
                COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS total_reps
            FROM series s
            JOIN repeticiones r ON r.serie_id = s.id
            GROUP BY s.id, s.paciente_id, s.fecha_hora
        )
        SELECT
            p.id AS paciente_id,
            p.nombre,
            MAX(rs.total_reps) AS max_repeticiones,
            COUNT(rs.serie_id)::INTEGER AS total_series,
            MAX(rs.fecha_hora) AS ultima_sesion
        FROM pacientes p
        JOIN reps_por_serie rs ON rs.paciente_id = p.id
        GROUP BY p.id, p.nombre
        HAVING MAX(rs.total_reps) > 0
        ORDER BY max_repeticiones DESC, ultima_sesion DESC
        LIMIT %s
    """, (limite,))