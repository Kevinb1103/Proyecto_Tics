# BeepMotion — Sistema IoT de Monitoreo Biomecánico en Tiempo Real

Sistema IoT multinodo de bajo costo diseñado para capturar, procesar y evaluar variables biomecánicas durante ejercicios de fuerza y rehabilitación física. Entrega retroalimentación sonora preventiva de baja latencia (< 200 ms) al deportista y métricas objetivas de Tiempo Bajo Tensión (TUT), desviación angular e índice de fatiga al profesional.

> **Proyecto en TICs I** — Escuela de Informática y Telecomunicaciones, Universidad Diego Portales (UDP).  
> **Equipo:** Kevin Bello · Ignacio Meneses · Martín Urizar | **Profesor Guía:** Jorge Elliott

---

## Arquitectura del Sistema

El ecosistema opera en una red local inalámbrica (WLAN / Hotspot dedicado) dividida en tres capas:

1. **Capa de Captura (Hardware / Firmware):** Nodos inalámbricos basados en **ESP32-C3 Super Mini** y sensores inerciales **MPU6050** (6 ejes vía bus I2C) alimentados por baterías LiPo de 3,7 V. Muestrean a ~100 Hz y envían datagramas binarios compactos mediante **UDP**.
2. **Capa de Procesamiento (Backend):** Servidor asíncrono en **Python** (`asyncio` + **WebSockets** + API REST con `http.server`) que fusiona los datos inerciales, fusiona giroscopio y acelerómetro con el **filtro de Madgwick**, calcula rotaciones relativas mediante cuaterniones, detecta desviaciones respecto a una repetición patrón y persiste la síntesis de sesiones en **PostgreSQL**.
3. **Capa de Visualización (Frontend):** Interfaz web ligera (**HTML5, CSS3, JavaScript, Chart.js y Web Audio API**) con gráficas en tiempo real, simulación postural 2D, alertas sonoras inmediatas (880 Hz) y exportación de fichas clínicas en PDF y CSV.

---

## Estructura del Repositorio

```text
Proyecto_Tics/
├── esp32/
│   └── codigo_esp.cpp               # Firmware C/C++ para ESP32-C3 + MPU6050 (I2C y envío UDP a 100 Hz)
├── backend/
│   ├── servidor.py                  # Receptor UDP asíncrono, procesamiento biomecánico y WebSocket
│   ├── api_rest.py                  # API REST (http.server) para gestión clínica + sirve la página web
│   ├── madgwick.py                  # Filtro de Madgwick (cuaterniones) para la orientación de cada nodo
│   ├── simulacion_de_paquetes.py    # Emulador de tramas UDP para pruebas sin hardware físico
│   ├── iniciar.bat / iniciar.sh     # Scripts de arranque rápido (Windows y Linux/macOS)
│   ├── requirements.txt             # Dependencias de Python
│   └── db/
│       ├── schema.sql               # Esquema relacional de PostgreSQL (pacientes, patrones, sesiones)
│       ├── database.py              # Capa de conexión y consultas CRUD
│       └── probar_conexion.py       # Script de verificación de base de datos
├── frontend/
│   ├── index.html                   # Dashboard clínico (monitoreo en vivo, post-serie y pacientes)
│   ├── css/styles.css               # Estilos de la aplicación web
│   └── js/script.js                 # Lógica WebSocket, Chart.js, Web Audio API y reportes PDF/CSV
├── landing/
│   ├── index.html                   # Landing page informativa del proyecto (desplegada en Vercel)
│   └── styles.css                   # Estilos de la landing page
└── docs/
    ├── Carcasa_tics_final.stl       # Modelo 3D listo para impresión (filamento PLA)
    └── Poster de Tics (1).png       # Póster técnico de presentación
```

---

## Requisitos Previos e Instalación

### 1. Hardware (por nodo)
* Microcontrolador **ESP32-C3 Super Mini**
* Sensor inercial **MPU6050** (Conexión I2C: `SDA -> GPIO 8`, `SCL -> GPIO 9`, `VCC -> 3.3V`, `GND -> GND`)
* Batería LiPo 3,7 V con módulo de carga/interruptor, carcasa impresa en 3D y banda elástica de neopreno.

### 2. Base de Datos (PostgreSQL)
1. Crear una base de datos en PostgreSQL para el proyecto.
2. Ejecutar el script `backend/db/schema.sql` para generar las tablas (`pacientes`, `ejercicios`, `patrones`, `sesiones`, `repeticiones`).
3. Verificar la conexión ejecutando:
   ```bash
   python backend/db/probar_conexion.py
   ```

### 3. Servidor Backend (Python)
1. Entrar a la carpeta `backend/` e instalar las dependencias:
   ```bash
   cd backend
   pip install -r requirements.txt
   ```
2. Iniciar el servidor central (o usar `iniciar.bat` en Windows / `iniciar.sh` en Linux/macOS):
   ```bash
   python servidor.py
   ```

### 4. Firmware ESP32-C3
1. Abrir `esp32/codigo_esp.cpp` en Arduino IDE o PlatformIO.
2. Configurar el `SSID`, `PASSWORD` de la red Wi-Fi local (Hotspot), la dirección IPv4 del computador servidor y el identificador del nodo.
3. Compilar y cargar en cada placa ESP32-C3.

### 5. Interfaz Web
* Con el servidor corriendo, abrir **http://127.0.0.1:8001** en un navegador moderno (Chrome o Edge) y verificar que el indicador superior cambie a estado conectado. `iniciar.bat` la abre sola.
* Para pruebas sin sensores físicos conectados, ejecutar `python backend/simulacion_de_paquetes.py` en una terminal paralela.
