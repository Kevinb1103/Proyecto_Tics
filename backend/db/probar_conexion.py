"""
Verifica la conexión con PostgreSQL y que las tablas tengan las columnas esperadas.

Uso (desde la carpeta backend/):
    python db/probar_conexion.py           -> solo revisa
    python db/probar_conexion.py --crear   -> además crea las tablas que falten (schema.sql)
"""

import os
import sys

# Permite ejecutar este archivo directamente desde backend/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import database as db  # noqa: E402

ESPERADO = {
    "ejercicios": ["id", "nombre", "descripcion", "nodos_requeridos",
                   "etiqueta_angulo_1", "etiqueta_angulo_2", "etiqueta_angulo_3"],
    "pacientes": ["id", "nombre", "rut", "estatura_cm", "peso_kg", "notas_clinicas", "fecha_registro"],
    "patrones": ["id", "paciente_id", "ejercicio_id", "angulo_principal_ref", "desv_articular_ref",
                 "inclinacion_postur_ref", "umbral_tolerancia", "activo"],
    "sesiones": ["id", "paciente_id", "fecha_inicio", "fecha_fin", "observaciones", "estado"],
    "series": ["id", "sesion_id", "paciente_id", "patron_id", "ejercicio_id", "fecha_hora", "observaciones"],
    "repeticiones": ["id", "serie_id", "num_repeticion", "tiempo_bajo_tension", "angulo_principal_max",
                     "desviacion_articular_max", "inclinacion_postural_max", "tuvo_alerta", "motivo_alerta"],
}


def main():
    print("Conectando...")
    version = db.consultar("SELECT version()", uno=True)["version"]
    print(f"OK -> {version[:60]}...\n")

    if "--crear" in sys.argv:
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
        with open(ruta, encoding="utf-8") as f:
            db.ejecutar(f.read())
        print("schema.sql ejecutado (tablas creadas si faltaban).\n")

    filas = db.consultar("""
        SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema = 'public'
    """)
    reales = {}
    for f in filas:
        reales.setdefault(f["table_name"], set()).add(f["column_name"])

    todo_ok = True
    for tabla, columnas in ESPERADO.items():
        if tabla not in reales:
            print(f"[FALTA]  tabla '{tabla}'")
            todo_ok = False
            continue
        faltan = [c for c in columnas if c not in reales[tabla]]
        if faltan:
            print(f"[REVISAR] {tabla}: faltan columnas {faltan}")
            print(f"          columnas actuales: {sorted(reales[tabla])}")
            todo_ok = False
        else:
            print(f"[OK]     {tabla}")

    otras = sorted(set(reales) - set(ESPERADO))
    if otras:
        print(f"\nOtras tablas en la BD (no se usan): {otras}")
        if any(t.lower() in ESPERADO for t in otras):
            print("OJO: hay tablas con mayúsculas (ej. \"Pacientes\"). El backend usa nombres en minúscula.")

    if todo_ok:
        ejercicios = db.consultar("SELECT * FROM ejercicios ORDER BY id")
        print(f"\nTodo listo. Ejercicios cargados: {len(ejercicios)}")
        for e in ejercicios:
            nodo2 = e["etiqueta_angulo_3"] or e["etiqueta_angulo_2"]
            print(f"  [{e['id']}] {e['nombre']}: Nodo 1 = {e['etiqueta_angulo_1'] or '(sin etiqueta)'} | "
                  f"Nodo 2 = {nodo2 or '(sin etiqueta)'}")
    else:
        print("\nHay diferencias. Si falta la tabla 'series': ejecuta db/migrar_sesiones_series.sql en el SQL Editor de Supabase.")


if __name__ == "__main__":
    try:
        main()
    except db.ErrorBaseDatos as e:
        print(f"ERROR: {e}")
        sys.exit(1)
