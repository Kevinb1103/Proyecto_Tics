# Simulador de nodos BeepMotion

Página con el mismo monito del frontend que puedes mover con el mouse (o el dedo, en tablet).
Cada movimiento se convierte en paquetes UDP **idénticos a los del ESP32** (17 bytes,
`<BIhhhhhh`, 100 Hz, puerto 5000), así `servidor.py` los procesa como si fueran los nodos reales:
filtro de Madgwick (o complementario), calibración, patrón, repeticiones, alertas y guardado en la BD.

También se comporta como el firmware con los comandos: los nodos parten en **STANDBY**, empiezan a
transmitir cuando el servidor manda `START` (botón *Iniciar Serie*) y vuelven a STANDBY con `STOP`.

Solo usa la librería estándar de Python: no hay que instalar nada.

## Cómo usarlo

1. **Cierra cualquier `servidor.py` que tengas abierto** (Ctrl+C en su terminal).
2. En una terminal, dentro de la carpeta `Proyecto_Tics`:
   ```bash
   bash simulador/iniciar_simulador.sh
   ```
   Eso inicia el servidor y el simulador, y abre las dos páginas:
   - http://127.0.0.1:8010 → simulador (el monito que mueves)
   - http://127.0.0.1:8001 → página normal de BeepMotion
3. En el simulador, sigue el recuadro **"Pasos para usarlo"**: cada paso se pone verde solo
   y, si algo falla, te dice en rojo qué hacer.
4. En la página normal: **Iniciar Serie** (los nodos simulados pasan a TRANSMITIENDO),
   **Calibrar** con el monito de pie (0°) y **Grabar patrón** moviendo el monito.
5. Para apagar todo: Ctrl+C en la terminal del paso 2.

Si prefieres abrir cada cosa por separado: `bash backend/iniciar.sh` en una terminal y
`python3 simulador/simulador.py` en otra.

### Windows (doble clic)

Doble clic en **`simulador\iniciar_simulador.bat`**. Abre el servidor en otra ventana, el simulador
en la actual y las dos páginas (8001 y 8010). Detecta solo si el Hotspot está encendido
(`192.168.137.1`) y manda los paquetes a esa IP; si no, usa `127.0.0.1`. Para apagar: Ctrl+C en la
ventana del simulador y cerrar la ventana "BeepMotion - Servidor".

> **No usar al mismo tiempo que los nodos reales:** el simulador usa los mismos números de nodo (1 y 2)
> y el servidor mezclaría los datos. Para comparar simulador vs. hardware, probar uno y después el otro.

## Qué se puede hacer en la página

| Control | Qué hace |
|---|---|
| Arrastrar los círculos azules | **Sentadilla:** cadera = Nodo 1 (muslo), cabeza = Nodo 2 (tronco). **Curl:** mano = Nodo 1 (codo), cabeza = Nodo 2 (tronco). |
| Sliders | Fijan el ángulo exacto de cada nodo. |
| Nodo 1 / Nodo 2 encendido | Desmárcalo durante la serie para simular que el nodo se cae: el servidor lo marca TIMEOUT. Al volver a marcarlo parte en STANDBY y el servidor lo reactiva solo (reenvía START cada 2 s), igual que un ESP32 que se reinicia. |
| Estado de cada nodo | APAGADO / STANDBY · esperando START / TRANSMITIENDO · 100 Hz, y el último comando recibido. |
| Ruido del sensor | Agrega el ruido típico de un MPU6050 quieto (la calibración igual lo acepta). |
| Transmitir siempre | Ignora START/STOP y transmite todo el tiempo (como `simulacion_de_paquetes.py`). Úsalo con una versión de `servidor.py` sin el cambio de puerto. |
| Grabar / Reproducir | Graba tu propio movimiento a 50 Hz y lo repite (en bucle si quieres). |
| Guardar / Cargar | Guarda el movimiento en `simulador/movimientos/<nombre>.json` para usarlo después (ej. en la feria). |
| Generador de repeticiones | Crea N repeticiones suaves con la profundidad que elijas (sirve para forzar "Exceso de rango" o "Rango incompleto"). |
| Monito celeste punteado | Es lo que **calculó el servidor** con tus paquetes (llega por `ws://127.0.0.1:8000`). Si coincide con el verde, todo el camino funciona. El monito se pone rojo cuando el servidor marca una alerta. |

Movimientos incluidos: `sentadilla_ejemplo` (5 rep. a 90°), `sentadilla_incompleta` (3 rep. a 50°) y `curl_ejemplo`.

## Cómo funciona

```
Página (index.html + simulador.js)  --HTTP, 25 veces/s-->  simulador.py :5001  --UDP 17 bytes, 100 Hz-->  servidor.py :5000
        ^                                                        ^                                            |
        |                                                        +------------ START / STOP (UDP) ------------+
        +--------------------------------- WebSocket :8000 (ángulos calculados) -----------------------------+
```

- El navegador no puede mandar ni recibir UDP, por eso existe `simulador.py`: recibe los ángulos de la
  página, arma los paquetes en un hilo a 100 Hz y escucha START/STOP en otro hilo.
- **START/STOP:** el ESP32 escucha comandos en el puerto 5000, pero en el mismo PC ese puerto ya lo
  ocupa `servidor.py`. Por eso el simulador manda y escucha desde el **5001**, y `servidor.py` le
  responde al puerto desde el que llegan los paquetes de cada nodo (para un ESP32 es el mismo 5000,
  así que con el hardware real no cambia nada).
- Un ESP32 en standby no manda nada y el servidor lo encuentra por la tabla ARP del hotspot. El
  simulador no aparece en esa tabla, así que al arrancar (y cada vez que el servidor se reinicia)
  manda **un** paquete por nodo para presentarse: el servidor lo muestra en STANDBY.
- Por cada ángulo calcula lo que mediría el MPU6050: `ax = ±sen(θ)`, `az = cos(θ)` (en LSB de ±2 g)
  y `gy = ∓velocidad` (en LSB de ±250 °/s), con la misma convención de signos que
  `backend/simulacion_de_paquetes.py` y que el hardware real.
- El segmento sigue al mouse a máximo 240 °/s, así el giroscopio nunca satura y queda coherente con
  el acelerómetro (lo necesitan Madgwick y el complementario).
Puertos: página 8010 (`BEEP_SIM_PUERTO`), comandos UDP 5001 (`BEEP_SIM_PUERTO_UDP`).
