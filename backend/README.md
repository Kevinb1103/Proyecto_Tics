# Backend BeepMotion

Un solo proceso levanta las tres piezas del servidor:

| Pieza | Puerto | Archivo |
|---|---|---|
| Recepción de nodos (UDP, 100 Hz) | 5000 | `servidor.py` |
| Telemetría en vivo hacia la web (WebSocket) | 8000 | `servidor.py` |
| API REST (CRUD PostgreSQL) + página web | 8001 | `api_rest.py` (hilo aparte) |

Las consultas SQL están todas en `db/database.py`.

## Cómo iniciarlo (un solo paso)

**Windows (notebook de la feria):** encender el Hotspot y hacer doble clic en `backend/iniciar.bat`.
La primera vez instala las dependencias solo; después abre la página en http://127.0.0.1:8001.

**Linux:** `bash backend/iniciar.sh` (la primera vez crea el entorno virtual `.venv` e instala todo).

Lo único que hay que copiar a mano en cada computador es `db/config_local.py` (la URL de Supabase).
No está en GitHub a propósito, para no publicar la contraseña: se pasa por interno.
Para crearlo: copiar `db/config_local.example.py` como `db/config_local.py` y pegar la URL.

## Filtro de orientación (Madgwick)

Por defecto cada nodo usa el **filtro de Madgwick** (`madgwick.py`): mantiene la orientación como
cuaternión, fusionando giroscopio y acelerómetro. Con eso se calcula:

- **Ángulo de cada nodo:** cuánto se inclinó respecto de la postura calibrada (dirección de la gravedad,
  así el Yaw, que no se puede corregir sin magnetómetro, no influye).
- **Ángulo entre los dos nodos:** `q_rel = q1* ⊗ q2`, comparado con el de la postura calibrada.
- **Calibración:** en los 2 s de reposo también se mide el error propio del giroscopio (bias) y se resta.
  Si el paciente se movió, ese bias no se acepta y la consola pide repetir la calibración.

**Volver al filtro complementario anterior** (si algo se ve raro en la demo):
- Windows: doble clic en `iniciar_complementario.bat`
- Linux: `BEEP_FILTRO=complementario bash iniciar.sh`

## Verificar la base de datos

```bash
python db/probar_conexion.py          # revisa conexión, tablas y etiquetas de cada ejercicio
python db/probar_conexion.py --crear  # SOLO en una base nueva: crea tablas y ejercicios de ejemplo
```

Para probar sin nodos reales, con el servidor encendido: `python simulacion_de_paquetes.py`
(en Windows, sin hotspot, antes de iniciar: `set BEEP_UDP_IP=127.0.0.1`).

## Qué se guarda (persistencia por síntesis de eventos)

- **Iniciar Serie** crea una fila en `sesiones` para el paciente seleccionado.
- **Grabar Repetición Patrón** guarda el patrón en `patrones` (el anterior queda inactivo como historial).
- Cada vez que el paciente vuelve a la posición inicial se guarda **una fila** en `repeticiones`:
  TUT, ángulo máximo del Nodo 1, ángulo máximo del Nodo 2 y si hubo alerta (qué mide cada nodo lo define el ejercicio).
  Una repetición empieza al pasar 25° y termina al volver bajo 15°.
- Las muestras de 100 Hz nunca se escriben en la base: se procesan en memoria.
- Todo guardado corre en otro hilo (`asyncio.to_thread`), así la base de datos no afecta la alerta de 200 ms.
- Si se corta internet a mitad de la serie, las repeticiones quedan en cola y se suben al volver la conexión.
