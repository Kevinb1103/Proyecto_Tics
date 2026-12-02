/**
 * ============================================================================
 * LÓGICA DE INTERFAZ Y CLIENTE DE TELEMETRÍA BIOMECÁNICA IOT (UDP)
 * ============================================================================
 * Arquitectura del Frontend:
 * 1. Configuración de Red y Endpoints (Integración con Backend FastAPI).
 * 2. Cliente WebSocket en Tiempo Real (Recepción de ángulos y estado de nodos).
 * 3. Motor de Alertas Auditivas de Baja Latencia (< 200 ms vía Web Audio API).
 * 4. Inicialización y Renderizado de Gráficos (Chart.js).
 * 5. Evaluación Biomecánica de Desviaciones y Registro de Eventos.
 * 6. Simulador Local de Respaldo (Pruebas sin hardware conectado).
 * 7. Operaciones CRUD de Pacientes, Patrones y Exportación de Reportes.
 * ============================================================================
 */

/* ============================================================================
 * 1. CONFIGURACIÓN DEL SERVIDOR Y VARIABLES GLOBALES DE ESTADO
 * ============================================================================ */

/**
 * Dirección del servidor central en Python (FastAPI) desarrollado por Ignacio.
 * Cambiar la IP si el servidor corre en otra máquina dentro de la red Hotspot.
 */
const BACKEND_CONFIG = {
    API_BASE_URL: "http://127.0.0.1:8001/api",   // API REST (CRUD PostgreSQL) - api_rest.py
    WS_URL: "ws://127.0.0.1:8000"                // Telemetría en vivo - servidor.py
};

let websocketCliente = null;
let simulacionActiva = false;
let intervalSim = null;
let alertaActivaEnProgreso = false;
let totalAlertasContador = 0;
let chartPatronBase = null;

/**
 * Simulación local (modo demo sin hardware). No depende de ningún ejercicio:
 * genera un ángulo principal que sube y baja alrededor de un patrón.
 */
/**
 * Demo sin servidor: genera en el navegador un movimiento suave de repeticiones.
 * No pasa por servidor.py ni guarda nada en la base de datos (para eso está el simulador
 * de nodos, simulador/). Cada repetición dura 4 s; el ciclo muestra dos correctas,
 * una con exceso de rango, una correcta y una incompleta.
 */
const DEMO = {
    duracionRep: 4.0,                       // segundos por repetición
    picoPatron: 80,                         // grados del patrón de referencia
    picosReps: [80, 78, 97, 81, 55],        // grados que alcanza cada repetición del ciclo
    proporcionNodo2: 0.3                    // el Nodo 2 se inclina 30% de lo que se mueve el Nodo 1
};
let tiempoDemo = 0;
let ruidoDemo = 0;

/* ============================================================================
 * 2. COMUNICACIÓN CON BACKEND (WEBSOCKET Y API REST FASTAPI)
 * ============================================================================ */

/**
 * Inicia la conexión WebSocket con el servidor FastAPI para recibir el ángulo
 * articular ya procesado por el Filtro de Madgwick/Complementario.
 *
 * Estructura JSON esperada desde el servidor de Ignacio:
 * {
 *   "angulo_actual": 62.4,
 *   "angulo_patron": 58.0,
 *   "nodo_timeout": null // o el ID del nodo desconectado (>1s sin paquetes UDP)
 * }
 */
function conectarWebSocketServidor() {
    try {
        websocketCliente = new WebSocket(BACKEND_CONFIG.WS_URL);

        websocketCliente.onopen = () => {
            actualizarEstadoConexionUI(true, "Servidor Conectado (Standby 0 Hz)");
            seleccionarPacienteEjercicio();   // el servidor carga el patrón del paciente elegido
        };

        websocketCliente.onmessage = (event) => {
            const payload = JSON.parse(event.data);
            if (payload.tipo === "calibracion") {
                mostrarResultadoCalibracion(payload.nodos);
                return;
            }
            if (payload.tipo === "patron" || payload.tipo === "serie_iniciada" || payload.tipo === "serie_cerrada") {
                manejarMensajeSesion(payload);
                return;
            }
            if (payload.nodos) {
                actualizarTarjetasNodos(payload.nodos, payload.nodo_timeout);
            }
            if (typeof payload.angulo_actual === "number" && typeof payload.angulo_patron === "number") {
                const anguloNodo2 = (typeof payload.angulo_nodo2 === "number") ? payload.angulo_nodo2 : null;
                const articular = document.getElementById("infoArticularLive");
                if (articular) {
                    articular.innerText = (typeof payload.angulo_articular === "number")
                        ? `Ángulo entre nodos (cuaterniones, Madgwick): ${payload.angulo_articular.toFixed(1)}°`
                        : (payload.filtro === "complementario"
                            ? "Ángulo entre nodos: requiere filtro de Madgwick"
                            : "Ángulo entre nodos (cuaterniones): requiere los 2 nodos conectados");
                }
                actualizarTelemetriaEnVivo(
                    payload.angulo_actual,
                    payload.angulo_patron,
                    payload.estado_eval || null,
                    payload.mensaje_eval || null,
                    anguloNodo2
                );
            }
        };

        websocketCliente.onclose = () => {
            if (!simulacionActiva) {
                actualizarEstadoConexionUI(false, "Servidor Offline");
            }
        };
    } catch (err) {
        console.warn("WebSocket no disponible aún. Modo simulación local habilitado.", err);
    }
}

/**
 * Función auxiliar para realizar peticiones HTTP REST hacia FastAPI/PostgreSQL.
 * @param {string} endpoint - Ruta relativa (ej. "/pacientes" o "/calibrar").
 * @param {string} metodo - Verbo HTTP ("GET", "POST", "DELETE").
 * @param {Object|null} datos - Cuerpo JSON a enviar.
 */
async function peticionBackendREST(endpoint, metodo = "GET", datos = null) {
    const opciones = {
        method: metodo,
        headers: { "Content-Type": "application/json" }
    };
    if (datos) {
        opciones.body = JSON.stringify(datos);
    }
    const respuesta = await fetch(`${BACKEND_CONFIG.API_BASE_URL}${endpoint}`, opciones);
    if (!respuesta.ok) {
        // La API responde {"error": "..."} con el motivo (ej. RUT duplicado, sin conexión a la BD)
        let detalle = `Error HTTP ${respuesta.status}`;
        try {
            detalle = (await respuesta.json()).error || detalle;
        } catch { /* respuesta sin JSON */ }
        throw new Error(detalle);
    }
    return await respuesta.json();
}

/* ============================================================================
 * 3. MOTOR DE ALERTAS AUDITIVAS (WEB AUDIO API - CUMPLIMIENTO RNF3 < 200 MS)
 * ============================================================================ */

const audioCtx = new (window.AudioContext || window.webkitAudioContext)();

/**
 * Sintetiza un tono de alerta de 880 Hz directamente en el navegador sin cargar
 * archivos externos, garantizando una latencia inmediata inferior a 200 ms.
 */
function emitirAlertaSonora() {
    if (audioCtx.state === "suspended") {
        audioCtx.resume();
    }
    const oscilador = audioCtx.createOscillator();
    const ganancia = audioCtx.createGain();

    oscilador.type = "sawtooth";
    oscilador.frequency.setValueAtTime(880, audioCtx.currentTime);
    ganancia.gain.setValueAtTime(0.15, audioCtx.currentTime);

    oscilador.connect(ganancia);
    ganancia.connect(audioCtx.destination);

    oscilador.start();
    oscilador.stop(audioCtx.currentTime + 0.15);
}

/* ============================================================================
 * 4. INICIALIZACIÓN DE GRÁFICOS (CHART.JS)
 * ============================================================================ */

const MAX_PUNTOS_GRAFICO = 50;

// Gráfico principal de telemetría en vivo
const ctxLive = document.getElementById("telemetryChart").getContext("2d");
const telemetryChart = new Chart(ctxLive, {
    type: "line",
    data: {
        labels: Array(MAX_PUNTOS_GRAFICO).fill(""),
        datasets: [
            {
                label: "Ángulo Medido",
                data: Array(MAX_PUNTOS_GRAFICO).fill(0),
                borderColor: "#4ee468",
                borderWidth: 2,
                tension: 0.3,
                pointRadius: 0
            },
            {
                label: "Patrón Referencia",
                data: Array(MAX_PUNTOS_GRAFICO).fill(0),
                borderColor: "#737373",
                borderWidth: 1.5,
                borderDash: [4, 4],
                pointRadius: 0
            }
        ]
    },
    options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        scales: {
            y: { min: -10, max: 120, grid: { color: "#2a2a2a" } },
            x: { grid: { display: false } }
        },
        plugins: { legend: { display: false } }
    }
});

// Gráfico post-serie de Tiempo Bajo Tensión (TUT) - se llena con datos de PostgreSQL
const ctxTut = document.getElementById("tutChart").getContext("2d");
const chartTut = new Chart(ctxTut, {
    type: "bar",
    data: {
        labels: [],
        datasets: [{
            label: "Tiempo Bajo Tensión (segundos)",
            data: [],
            backgroundColor: [],
            borderRadius: 6
        }]
    },
    options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
            y: { min: 0, suggestedMax: 5, grid: { color: "#2a2a2a" } },
            x: { grid: { display: false } }
        },
        plugins: { legend: { display: false } }
    }
});

/* ============================================================================
 * 5. PROCESAMIENTO VISUAL DE TELEMETRÍA Y EVALUACIÓN DE TOLERANCIA (RF4 / RF5)
 * ============================================================================ */

/**
 * Actualiza el gráfico en tiempo real y verifica la condición matemática:
 * |theta(t) - theta_patron(t)| > theta_tol
 *
 * @param {number} anguloActual - Ángulo articular medido en el instante t.
 * @param {number} anguloPatron - Ángulo de la curva patrón en el instante t.
 */
function actualizarTelemetriaEnVivo(anguloActual, anguloPatron, estadoEval = null, mensajeEval = null, anguloNodo2 = null) {
    const tolerancia = parseInt(document.getElementById("inputTolerancia").value, 10);
    const nombreAngulo = etiquetasNodos(ejercicioSeleccionado()).nodo1;

    telemetryChart.data.datasets[0].data.push(anguloActual);
    telemetryChart.data.datasets[0].data.shift();
    telemetryChart.data.datasets[1].data.push(anguloPatron);
    telemetryChart.data.datasets[1].data.shift();
    telemetryChart.update();

    const txtAngulo = document.getElementById("txtAnguloActual");
    txtAngulo.innerText = `${anguloActual.toFixed(1)}°`;

    const alertBanner = document.getElementById("alertBanner");
    const alertIcon = document.getElementById("alertIcon");
    const alertTitle = document.getElementById("alertTitle");
    const alertSub = document.getElementById("alertSub");

    let hayFalla = false;
    let tituloMostrar = "Postura Correcta";
    let subMostrar = "Desviación dentro del margen permitido.";
    const desviacion = Math.abs(anguloActual - anguloPatron);

    if (estadoEval !== null) {
        if (estadoEval === "EXCESO" || estadoEval === "INCOMPLETO" || estadoEval === "TRONCO") {
            hayFalla = true;
            if (estadoEval === "TRONCO") {
                // El nombre del Nodo 2 depende del ejercicio (ej. "Inclinación de tronco")
                const nodo2 = etiquetasNodos(ejercicioSeleccionado()).nodo2;
                tituloMostrar = `¡ALERTA: ${nodo2.toUpperCase()} EXCESIVA!`;
                subMostrar = `${nodo2} — ${mensajeEval}`;
            } else {
                tituloMostrar = estadoEval === "EXCESO" ? "¡ALERTA: EXCESO DE RANGO!" : "¡ALERTA: RANGO INCOMPLETO!";
                subMostrar = mensajeEval;
            }
        } else if (estadoEval === "GRABANDO") {
            tituloMostrar = "Grabando Repetición Patrón...";
            subMostrar = mensajeEval;
            const btnPatron = document.getElementById("btnGrabarPatron");
            if (btnPatron) btnPatron.innerText = "Grabando... (Haz 1 rep y vuelve a 0°)";
        } else if (estadoEval === "PATRON_GUARDADO") {
            if (!patronListo) { patronListo = true; actualizarPasos(); }
            tituloMostrar = "¡Patrón Personalizado Guardado!";
            subMostrar = mensajeEval;
            const btnPatron = document.getElementById("btnGrabarPatron");
            if (btnPatron) {
                btnPatron.innerText = "Grabar Repetición Patrón";
                btnPatron.className = "btn btn-secondary btn-block";
            }
        } else if (estadoEval === "META_OK") {
            tituloMostrar = "¡Rango Objetivo Alcanzado!";
            subMostrar = mensajeEval;
        } else {
            tituloMostrar = "Postura Correcta";
            subMostrar = mensajeEval || "Listo para iniciar repetición.";
        }
    } else {
        if (desviacion > tolerancia) {
            hayFalla = true;
            tituloMostrar = "¡ALERTA: DESVIACIÓN FUERA DE TOLERANCIA!";
            subMostrar = `Desviación de ${desviacion.toFixed(1)}° excede los ±${tolerancia}° permitidos.`;
        }
    }

    actualizarIndicadorSegmentos(anguloActual, anguloNodo2, anguloPatron, tolerancia, hayFalla);

    if (hayFalla) {
        alertBanner.className = "alert-banner alert-danger";
        alertIcon.className = "alert-indicator indicator-danger";
        alertTitle.innerText = tituloMostrar;
        alertSub.innerText = subMostrar;
        txtAngulo.className = "angle-value value-danger";

        if (!alertaActivaEnProgreso) {
            alertaActivaEnProgreso = true;
            emitirAlertaSonora();
            registrarEventoEnLog(tituloMostrar, desviacion, tolerancia, nombreAngulo);
        }
    } else {
        alertBanner.className = "alert-banner alert-ok";
        alertIcon.className = "alert-indicator indicator-ok";
        alertTitle.innerText = tituloMostrar;
        alertSub.innerText = subMostrar;
        txtAngulo.className = "angle-value value-ok";

        alertaActivaEnProgreso = false;
    }
}

/**
 * Inserta un nuevo registro en el historial de alertas cuando ocurre una falla.
 */
function registrarEventoEnLog(tituloAlerta, desviacion, tolerancia, nombreMetrica) {
    const container = document.getElementById("logAlertasContainer");
    const placeholder = document.getElementById("logPlaceholder");
    if (placeholder) {
        placeholder.remove();
    }

    totalAlertasContador++;
    const badge = document.getElementById("badgeAlertCount");
    badge.innerText = `${totalAlertasContador} Alertas`;
    badge.className = "badge badge-danger";

    const horaActual = new Date().toLocaleTimeString();
    const item = document.createElement("div");
    item.className = "log-item";
    item.innerHTML = `
        <div>
            <span class="log-time">${horaActual}</span>
            <strong class="text-red-light">${tituloAlerta}</strong>
        </div>
        <div>
            Desviación: <strong class="text-red">${desviacion.toFixed(1)}°</strong> (Umbral: &plusmn;${tolerancia}°) | <span>${nombreMetrica}</span>
        </div>
    `;
    container.insertBefore(item, container.firstChild);
}

function limpiarLogAlertas() {
    totalAlertasContador = 0;
    const badge = document.getElementById("badgeAlertCount");
    badge.innerText = "0 Registros";
    badge.className = "badge badge-neutral";

    document.getElementById("logAlertasContainer").innerHTML = `
        <div id="logPlaceholder" class="log-placeholder">
            Sin alertas. Aquí aparece cada repetición que sale del patrón.
        </div>
    `;
}

/* ============================================================================
 * 6. SIMULADOR LOCAL Y CONTROLES DE INTERFAZ (MODO DEMO / WOKWI)
 * ============================================================================ */

function cambiarTab(tabId, conservarPersona = false) {
    const vistas = ["tabLive", "tabPostSerie", "tabPacientes", "tabSesiones", "tabEjercicios", "tabManual"];
    vistas.forEach((id) => {
        document.getElementById(id).classList.toggle("hidden", id !== tabId);
    });

    const mapaBotones = {
        tabLive: "btnTabLive",
        tabPostSerie: "btnTabPostSerie",
        tabPacientes: "btnTabPacientes",
        tabSesiones: "btnTabSesiones",
        tabEjercicios: "btnTabEjercicios",
        tabManual: "btnTabManual"
    };

    Object.entries(mapaBotones).forEach(([vista, btnId]) => {
        const boton = document.getElementById(btnId);
        boton.classList.toggle("active", vista === tabId);
    });

    if (tabId === "tabSesiones") {
        // Por defecto muestra las sesiones de la persona elegida en "3. Medir"
        const enMedir = idsSeleccionados().paciente_id;
        if (!conservarPersona && enMedir !== null) {
            document.getElementById("selectPacienteSesiones").value = String(enMedir);
        }
        cargarSesionesPersona();
    }
}

function actualizarEtiquetaTolerancia(valor) {
    document.getElementById("lblTol").innerText = `${valor}°`;
    if (websocketCliente && websocketCliente.readyState === WebSocket.OPEN) {
        websocketCliente.send(JSON.stringify({ accion: "SET_TOLERANCIA", valor: parseFloat(valor) }));
    }
}

function actualizarEstadoConexionUI(online, texto) {
    const dot = document.getElementById("statusDot");
    const label = document.getElementById("statusText");
    dot.className = online ? "status-dot dot-online" : "status-dot dot-offline";
    label.innerText = texto;
}

function toggleSimulacion() {
    const btn = document.getElementById("btnSimular");

    if (!simulacionActiva && serieRealActiva) {
        alert("Detenga la serie real antes de usar la demo sin servidor.");
        return;
    }
    simulacionActiva = !simulacionActiva;

    if (simulacionActiva) {
        btn.innerText = "Detener Demo";
        btn.className = "btn btn-amber";
        actualizarEstadoConexionUI(true, "Modo demo: datos generados en el navegador (no se guardan)");
        tiempoDemo = 0;

        intervalSim = setInterval(() => {
            tiempoDemo += 0.05;
            const nRep = Math.floor(tiempoDemo / DEMO.duracionRep);
            const fase = (tiempoDemo % DEMO.duracionRep) / DEMO.duracionRep;   // 0 -> 1 en cada repetición
            const forma = (1 - Math.cos(2 * Math.PI * fase)) / 2;              // sube y baja suave
            const picoRep = DEMO.picosReps[nRep % DEMO.picosReps.length];

            // Ruido pequeño y filtrado (como un sensor real ya filtrado): no hace temblar la figura
            ruidoDemo = 0.9 * ruidoDemo + 0.1 * (Math.random() - 0.5) * 2;
            const patron = DEMO.picoPatron * forma;
            const actual = Math.max(0, picoRep * forma + ruidoDemo);
            actualizarTelemetriaEnVivo(actual, patron, null, null, actual * DEMO.proporcionNodo2);
        }, 50);
    } else {
        clearInterval(intervalSim);
        btn.innerText = "Demo sin Servidor";
        btn.className = "btn btn-indigo";
        const conectado = websocketCliente && websocketCliente.readyState === WebSocket.OPEN;
        actualizarEstadoConexionUI(conectado, conectado ? "Servidor Conectado (Standby 0 Hz)" : "Servidor Offline");
    }
}

function simularDesconexionNodo() {
    document.getElementById("nodoCard2").className = "node-card node-card-timeout";
    const badge = document.getElementById("nodoBadge2");
    badge.className = "badge badge-danger";
    badge.innerText = "TIMEOUT (>1s)";

    const freq = document.getElementById("nodoFreq2");
    freq.className = "text-red";
    freq.innerText = "0 Hz (Desconectado)";

    document.getElementById("reconexionNotice").classList.remove("hidden");
}

function restaurarNodo() {
    document.getElementById("nodoCard2").className = "node-card";
    const badge = document.getElementById("nodoBadge2");
    badge.className = "badge badge-neutral";
    badge.innerText = "OFFLINE";

    const freq = document.getElementById("nodoFreq2");
    freq.className = "";
    freq.innerText = "0 Hz (Esperando)";

    document.getElementById("reconexionNotice").classList.add("hidden");
}

let temporizadorCalibracion = null;

/* ---------------------- Pasos de la pestaña "3. Medir" ---------------------- */
// Cada paso se marca con ✓ cuando está listo; el siguiente pendiente se resalta.
let calibracionOk = false;   // última calibración exitosa (se reinicia al cambiar persona/ejercicio)
let patronListo = false;     // el servidor informó que hay patrón para persona + ejercicio

function actualizarPasos() {
    const ids = idsSeleccionados();
    const listos = [
        ids.paciente_id !== null && ids.ejercicio_id !== null,
        serieRealActiva,
        calibracionOk,
        patronListo
    ];
    const siguiente = listos.indexOf(false);   // -1 = todo listo → paso 5 (repeticiones)
    for (let n = 1; n <= 5; n++) {
        const paso = document.getElementById(`paso${n}`);
        if (!paso) continue;
        const hecho = n <= 4 && listos[n - 1];
        paso.classList.toggle("paso-hecho", hecho);
        paso.classList.toggle("paso-actual", siguiente === -1 ? n === 5 : n === siguiente + 1);
        paso.querySelector(".paso-num").innerText = hecho ? "✓" : String(n);
    }
}

async function ejecutarZeroing() {
    if (websocketCliente && websocketCliente.readyState === WebSocket.OPEN) {
        if (!serieRealActiva) {
            alert("Primero presione 'Iniciar Serie' (paso 2) para despertar los sensores antes de calibrar.");
            return;
        }
        websocketCliente.send(JSON.stringify({ accion: "CALIBRAR" }));

        const btn = document.querySelector("button[onclick='ejecutarZeroing()']");
        btn.dataset.textoOriginal = btn.dataset.textoOriginal || btn.innerText;
        btn.innerText = "Calibrando (Mantente quieto 2s)...";
        btn.disabled = true;

        // El resultado real lo manda el servidor (mensaje "calibracion"). Si no llega, se avisa.
        clearTimeout(temporizadorCalibracion);
        temporizadorCalibracion = setTimeout(() => {
            restaurarBotonCalibrar();
            alert("No llegó respuesta del servidor sobre la calibración. Revise la conexión e intente de nuevo.");
        }, 6000);
    } else {
        alert("Calibración local completada (Zeroing 2s): Offsets estáticos ajustados.");
    }
}

function restaurarBotonCalibrar() {
    const btn = document.querySelector("button[onclick='ejecutarZeroing()']");
    if (btn.dataset.textoOriginal) btn.innerText = btn.dataset.textoOriginal;
    btn.disabled = false;
}

/** Muestra el resultado real de la calibración de cada nodo, informado por el servidor. */
function mostrarResultadoCalibracion(nodos) {
    clearTimeout(temporizadorCalibracion);
    restaurarBotonCalibrar();

    const etiquetas = etiquetasNodos(ejercicioSeleccionado());
    const textos = {
        ok: "✓ calibrado",
        movimiento: "✗ hubo movimiento: repita con el paciente quieto",
        sin_datos: "✗ sin datos: el nodo no está transmitiendo"
    };
    const lineas = [
        `• Nodo 1 (${etiquetas.nodo1}): ${textos[nodos["1"]] || nodos["1"]}`,
        `• Nodo 2 (${etiquetas.nodo2}): ${textos[nodos["2"]] || nodos["2"]}`
    ];
    const conDatos = Object.values(nodos).filter((r) => r !== "sin_datos");
    const todoOk = conDatos.length > 0 && conDatos.every((r) => r === "ok");

    calibracionOk = todoOk && conDatos.length === 2;
    actualizarPasos();

    let titulo;
    if (todoOk && conDatos.length === 2) {
        titulo = "¡Calibración completada! La postura actual ahora es 0°.";
    } else if (todoOk) {
        titulo = "Calibración completada solo en el nodo conectado.";
    } else if (conDatos.length === 0) {
        titulo = "No se pudo calibrar: ningún nodo está enviando datos.";
    } else {
        titulo = "Calibración con problemas: repítala.";
    }
    alert(`${titulo}\n\n${lineas.join("\n")}`);
}

async function grabarPatron() {
    if (!websocketCliente || websocketCliente.readyState !== WebSocket.OPEN) {
        alert("El servidor Python no está conectado. Inicia servidor.py primero.");
        return;
    }
    if (!serieRealActiva) {
        alert("Primero presione 'Iniciar Serie' (paso 2) y calibre (paso 3) antes de grabar el patrón.");
        return;
    }

    const tol = parseFloat(document.getElementById("inputTolerancia").value);
    websocketCliente.send(JSON.stringify({ accion: "SET_TOLERANCIA", valor: tol }));
    websocketCliente.send(JSON.stringify({ accion: "GRABAR_PATRON" }));

    // Feedback visual inmediato en el botón y en el banner
    const btnPatron = document.getElementById("btnGrabarPatron");
    if (btnPatron) {
        btnPatron.innerText = "Grabando... (Haz 1 rep y vuelve a 0°)";
        btnPatron.className = "btn btn-amber btn-block";
    }
    const alertTitle = document.getElementById("alertTitle");
    const alertSub = document.getElementById("alertSub");
    if (alertTitle) alertTitle.innerText = "Modo Grabación de Patrón Activo";
    if (alertSub) alertSub.innerText = "Haz 1 repetición completa (>30°) y regresa a la posición inicial (<15°).";
}

/* ============================================================================
 * 7. GESTIÓN CRUD DE PACIENTES, PATRONES Y EXPORTACIÓN DE REPORTES (RF8)
 * ============================================================================ */

// Datos cargados desde PostgreSQL (vía api_rest.py)
let pacientesBD = [];
let ejerciciosBD = [];
let sesionPostSerie = null;   // serie mostrada en la pestaña "4. Resultados"
let patronEnModal = null;     // patrón abierto en el modal de patrón

/** Evita que un nombre con < > rompa el HTML al insertarlo en la tabla. */
function escaparHTML(texto) {
    const div = document.createElement("div");
    div.innerText = texto ?? "";
    return div.innerHTML;
}

// La base (Supabase) guarda la hora en UTC y la API la entrega sin zona horaria.
// Si no trae zona, se interpreta como UTC y se muestra en hora de Chile.
function formatearFecha(iso) {
    if (!iso) return "--";
    const conZona = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
    return new Date(conZona).toLocaleString("es-CL", {
        timeZone: "America/Santiago", dateStyle: "medium", timeStyle: "short"
    });
}

/** Muestra el error de la API (ej. "Ya existe un paciente con ese RUT"). */
async function peticionConAviso(endpoint, metodo = "GET", datos = null) {
    try {
        return await peticionBackendREST(endpoint, metodo, datos);
    } catch (err) {
        alert(`No se pudo completar la operación: ${err.message}`);
        throw err;
    }
}

/* ---------------------- Carga inicial de datos ---------------------- */

async function cargarEjercicios() {
    ejerciciosBD = await peticionBackendREST("/ejercicios");
    const select = document.getElementById("selectEjercicioLive");
    const seleccionAnterior = select.value;
    select.innerHTML = ejerciciosBD.length === 0
        ? `<option value="">Sin ejercicios (agregue uno en la pestaña Ejercicios)</option>`
        : ejerciciosBD.map((e) => `<option value="${e.id}">${escaparHTML(e.nombre)}</option>`).join("");
    if (ejerciciosBD.some((e) => String(e.id) === seleccionAnterior)) {
        select.value = seleccionAnterior;
    }
    renderizarTablaEjercicios();
    actualizarNombresNodos();
}

/* ---------------------- CRUD de Ejercicios (RF8) ---------------------- */

function renderizarTablaEjercicios() {
    const tbody = document.getElementById("tablaEjerciciosBody");
    if (!tbody) return;
    if (ejerciciosBD.length === 0) {
        tbody.innerHTML = `<tr><td colspan="5" class="table-subtext">No hay ejercicios. Use "+ Agregar Ejercicio".</td></tr>`;
        return;
    }
    tbody.innerHTML = ejerciciosBD.map((e) => {
        const etq = etiquetasNodos(e);
        const enUso = Number(e.total_patrones) > 0;
        const uso = enUso
            ? `${e.total_patrones} patrón(es) · ${e.total_series} serie(s)`
            : "Sin uso";
        return `
            <tr>
                <td>
                    <strong>${escaparHTML(e.nombre)}</strong>
                    <span class="table-subtext">${escaparHTML(e.descripcion || "")}</span>
                </td>
                <td>${escaparHTML(etq.nodo1)}</td>
                <td>${escaparHTML((e.etiqueta_angulo_3 || e.etiqueta_angulo_2) ? etq.nodo2 : "--")}</td>
                <td><span class="table-subtext">${uso}</span></td>
                <td class="table-actions">
                    <button class="btn-link" onclick="abrirModalEjercicio(${e.id})">Editar</button>
                    <button class="btn-link text-red" onclick="eliminarEjercicio(${e.id})"
                        ${enUso ? 'title="Tiene patrones grabados: solo se puede editar"' : ""}>Eliminar</button>
                </td>
            </tr>`;
    }).join("");
}

function abrirModalEjercicio(ejercicioId = null) {
    document.getElementById("formEjercicio").reset();
    document.getElementById("ejercicioIdEdicion").value = ejercicioId ?? "";
    document.getElementById("modalEjercicioTitulo").innerText = ejercicioId ? "Editar Ejercicio" : "Agregar Ejercicio";
    if (ejercicioId) {
        const e = ejerciciosBD.find((x) => x.id === ejercicioId);
        document.getElementById("ejNombre").value = e.nombre;
        document.getElementById("ejEtiqueta1").value = e.etiqueta_angulo_1 ?? "";
        document.getElementById("ejEtiqueta3").value = e.etiqueta_angulo_3 ?? e.etiqueta_angulo_2 ?? "";
        document.getElementById("ejDescripcion").value = e.descripcion ?? "";
    }
    document.getElementById("modalEjercicio").classList.remove("hidden");
}

function cerrarModalEjercicio() {
    document.getElementById("modalEjercicio").classList.add("hidden");
}

async function guardarEjercicio(event) {
    event.preventDefault();
    const id = document.getElementById("ejercicioIdEdicion").value;
    const anterior = id ? ejerciciosBD.find((x) => String(x.id) === id) : null;
    const datos = {
        nombre: document.getElementById("ejNombre").value,
        etiqueta_angulo_1: document.getElementById("ejEtiqueta1").value,
        // Nodo 2 se guarda en etiqueta_angulo_3 (inclinación postural); la 2 (desviación) se conserva
        etiqueta_angulo_2: anterior ? anterior.etiqueta_angulo_2 : null,
        etiqueta_angulo_3: document.getElementById("ejEtiqueta3").value,
        descripcion: document.getElementById("ejDescripcion").value
    };
    try {
        if (id) {
            await peticionConAviso(`/ejercicios/${id}`, "PUT", datos);
        } else {
            await peticionConAviso("/ejercicios", "POST", datos);
        }
    } catch {
        return;   // el modal queda abierto para corregir
    }
    cerrarModalEjercicio();
    await cargarEjercicios();
    await cargarPacientes();          // la tabla de pacientes muestra el nombre del ejercicio del patrón
    seleccionarPacienteEjercicio();
}

async function eliminarEjercicio(ejercicioId) {
    const e = ejerciciosBD.find((x) => x.id === ejercicioId);
    if (!confirm(`¿Eliminar el ejercicio "${e.nombre}"?`)) return;
    try {
        await peticionConAviso(`/ejercicios/${ejercicioId}`, "DELETE");
    } catch {
        return;   // ej. tiene patrones grabados: la API explica por qué
    }
    await cargarEjercicios();
    seleccionarPacienteEjercicio();
}

async function cargarPacientes() {
    pacientesBD = await peticionBackendREST("/pacientes");
    renderizarTablaPacientes();

    const select = document.getElementById("selectPacienteLive");
    const seleccionAnterior = select.value;
    if (pacientesBD.length === 0) {
        select.innerHTML = `<option value="">Sin personas (agregue una en la pestaña 1. Personas)</option>`;
    } else {
        select.innerHTML = pacientesBD
            .map((p) => `<option value="${p.id}">${escaparHTML(p.nombre)}</option>`)
            .join("");
        if (pacientesBD.some((p) => String(p.id) === seleccionAnterior)) {
            select.value = seleccionAnterior;
        }
    }

    // Mismo listado en la pestaña "2. Sesiones"
    const selectSes = document.getElementById("selectPacienteSesiones");
    if (selectSes) {
        const anteriorSes = selectSes.value;
        selectSes.innerHTML = select.innerHTML;
        if (pacientesBD.some((p) => String(p.id) === anteriorSes)) selectSes.value = anteriorSes;
        else selectSes.value = select.value;
    }
    actualizarPasos();
}

function renderizarTablaPacientes() {
    const tbody = document.getElementById("tablaPacientesBody");
    if (pacientesBD.length === 0) {
        tbody.innerHTML = `<tr><td colspan="5" class="table-subtext">No hay pacientes registrados. Use "+ Agregar Paciente".</td></tr>`;
        return;
    }
    tbody.innerHTML = pacientesBD.map((p) => {
        const datos = [
            p.estatura_cm ? `${p.estatura_cm} cm` : null,
            p.peso_kg ? `${p.peso_kg} kg` : null,
            p.notas_clinicas ? escaparHTML(p.notas_clinicas) : null,
            `${p.total_sesiones} sesión(es) · ${p.total_series} serie(s)`
        ].filter(Boolean).join(" | ");
        const patron = p.patron_id
            ? `<span class="badge badge-online">${p.angulo_principal_ref}° (&plusmn;${p.umbral_tolerancia}°)</span>`
            : `<span class="badge badge-amber">Pendiente</span>`;
        return `
            <tr>
                <td>${escaparHTML(p.rut)}</td>
                <td>
                    <strong>${escaparHTML(p.nombre)}</strong>
                    <span class="table-subtext">${datos}</span>
                </td>
                <td>${p.ejercicio_patron ? escaparHTML(p.ejercicio_patron) : "Por asignar"}</td>
                <td>${patron}</td>
                <td class="table-actions">
                    <button class="btn-link text-emerald" onclick="verPatronPaciente(${p.id})">Ver Patrón</button>
                    <button class="btn-link text-indigo" onclick="irASesionesDe(${p.id})">Sesiones</button>
                    <button class="btn-link" onclick="abrirModalPaciente(${p.id})">Editar</button>
                    <button class="btn-link text-red" onclick="eliminarPaciente(${p.id})">Eliminar</button>
                </td>
            </tr>`;
    }).join("");
}

async function cargarDatosIniciales() {
    try {
        await cargarEjercicios();
        await cargarPacientes();
        seleccionarPacienteEjercicio();
        const ultima = await peticionBackendREST("/series/ultima");
        if (ultima) mostrarAnalisisSesion(ultima);
    } catch (err) {
        console.warn("API REST no disponible:", err);
        document.getElementById("tablaPacientesBody").innerHTML =
            `<tr><td colspan="5" class="text-red">No se pudo conectar con la API (${escaparHTML(err.message)}). ¿Está corriendo servidor.py?</td></tr>`;
    }
}

/* ---------------------- Selección en Monitoreo en Vivo ---------------------- */

function idsSeleccionados() {
    const p = document.getElementById("selectPacienteLive").value;
    const e = document.getElementById("selectEjercicioLive").value;
    return {
        paciente_id: p ? parseInt(p, 10) : null,
        ejercicio_id: e ? parseInt(e, 10) : null
    };
}

/**
 * Cada ejercicio define en la BD qué mide cada nodo (etiqueta_angulo_1..3).
 * Nodo 1 = ángulo principal (etiqueta 1). Nodo 2 = etiqueta 3 (inclinación postural)
 * o, si el ejercicio no la define, etiqueta 2.
 */
function etiquetasNodos(ejercicio) {
    return {
        nodo1: (ejercicio && ejercicio.etiqueta_angulo_1) || "Ángulo principal",
        nodo2: (ejercicio && (ejercicio.etiqueta_angulo_3 || ejercicio.etiqueta_angulo_2)) || "Segmento secundario"
    };
}

function ejercicioSeleccionado() {
    return ejerciciosBD.find((e) => e.id === idsSeleccionados().ejercicio_id) || null;
}

/** Actualiza todos los textos que dependen del ejercicio elegido. */
function actualizarNombresNodos() {
    const ejercicio = ejercicioSeleccionado();
    const etiquetas = etiquetasNodos(ejercicio);
    document.getElementById("nodoTitulo1").innerText = `Nodo 1: ${etiquetas.nodo1}`;
    document.getElementById("nodoTitulo2").innerText = `Nodo 2: ${etiquetas.nodo2}`;
    document.getElementById("infoNodo1Live").innerText = `Nodo 1: ${etiquetas.nodo1} (se compara con el patrón)`;
    document.getElementById("infoNodo2Live").innerText = `Nodo 2: ${etiquetas.nodo2}`;
    document.getElementById("descEjercicioLive").innerText = (ejercicio && ejercicio.descripcion) || "";
    document.getElementById("labelMetricaActiva").innerText = `Evaluando: ${etiquetas.nodo1}`;
    document.getElementById("txtLabelUnidad").innerText = etiquetas.nodo1.toUpperCase();
    actualizarIndicadorSegmentos(0, null, null, 10, false);
}

/** Avisa al servidor qué paciente/ejercicio está activo para que cargue su patrón. */
function seleccionarPacienteEjercicio() {
    actualizarNombresNodos();
    calibracionOk = false;
    patronListo = false;
    actualizarPasos();
    actualizarInfoSesionLive();
    const ids = idsSeleccionados();
    if (ids.paciente_id === null || ids.ejercicio_id === null) return;
    if (websocketCliente && websocketCliente.readyState === WebSocket.OPEN) {
        websocketCliente.send(JSON.stringify({ accion: "SELECCIONAR", ...ids }));
    }
}

/** Mensajes del servidor sobre patrón y sesión (llegan por WebSocket). */
function manejarMensajeSesion(msg) {
    const info = document.getElementById("infoPatronLive");
    if (msg.tipo === "patron") {
        patronListo = Boolean(msg.existe);
        actualizarPasos();
        if (msg.existe) {
            info.innerText = `Patrón guardado: ${msg.angulo_patron}° (±${msg.tolerancia}°)`;
            document.getElementById("inputTolerancia").value = msg.tolerancia;
            document.getElementById("lblTol").innerText = `${msg.tolerancia}°`;
        } else {
            info.innerText = "Este paciente aún no tiene patrón para este ejercicio: grábelo antes de la serie.";
        }
    } else if (msg.tipo === "serie_iniciada") {
        info.innerText = !msg.guardando
            ? "Serie en vivo SIN guardar (no hay persona seleccionada)."
            : msg.numero_sesion
                ? `Serie en curso dentro de la Sesión ${msg.numero_sesion}: se guarda al detener (si tiene repeticiones).`
                : "Serie en curso: se guarda al detener (si tiene repeticiones).";
        actualizarInfoSesionLive();
    } else if (msg.tipo === "serie_cerrada") {
        if (msg.serie_id) {
            const nombre = msg.numero_serie
                ? `Serie ${msg.numero_serie} de la Sesión ${msg.numero_sesion}`
                : "La serie";
            info.innerText = `${nombre} guardada con ${msg.repeticiones} repetición(es). Ver pestaña "4. Resultados".`;
            cargarAnalisisSerie(msg.serie_id);
        } else if (msg.repeticiones === 0) {
            info.innerText = "Serie sin repeticiones: no se guardó (sirve para calibrar o grabar el patrón).";
        }
        cargarPacientes();   // actualiza contadores de sesiones/series y el patrón en la tabla
        actualizarInfoSesionLive();
        refrescarSesionesSiVisible();
    }
}

/** Muestra en "3. Medir" la sesión abierta de la persona elegida (o que se creará una). */
async function actualizarInfoSesionLive() {
    const caja = document.getElementById("infoSesionLive");
    if (!caja) return;
    const pacienteId = idsSeleccionados().paciente_id;
    if (pacienteId === null) {
        caja.innerText = "Elija una persona para ver su sesión.";
        return;
    }
    try {
        const sesiones = await peticionBackendREST(`/pacientes/${pacienteId}/sesiones`);
        if (idsSeleccionados().paciente_id !== pacienteId) return;   // cambió mientras cargaba
        const abierta = sesiones.find((x) => x.estado === "abierta");
        caja.innerText = abierta
            ? `Sesión ${abierta.numero} abierta · ${abierta.total_series} serie(s)`
            : "Sin sesión abierta: se creará una al iniciar la serie.";
    } catch {
        caja.innerText = "";
    }
}

/* ---------------------- CRUD de Pacientes (RF8) ---------------------- */

/* ---------------------- Registro rápido de visitantes (Feria) ---------------------- */

function abrirModalVisitante() {
    document.getElementById("formVisitante").reset();
    document.getElementById("modalVisitante").classList.remove("hidden");
    setTimeout(() => document.getElementById("visitanteNombre").focus(), 50);
}

function cerrarModalVisitante() {
    document.getElementById("modalVisitante").classList.add("hidden");
}

async function guardarVisitante(event) {
    event.preventDefault();
    if (serieRealActiva) {
        alert("Detenga la serie actual antes de registrar a otra persona.");
        return;
    }
    let visitante;
    try {
        visitante = await peticionConAviso("/visitantes", "POST", {
            nombre: document.getElementById("visitanteNombre").value
        });
    } catch {
        return;   // el modal queda abierto para reintentar
    }
    cerrarModalVisitante();
    await cargarPacientes();

    // Queda seleccionado en Monitoreo en Vivo, listo para grabar su patrón
    document.getElementById("selectPacienteLive").value = String(visitante.id);
    seleccionarPacienteEjercicio();
    cambiarTab("tabLive");
    document.getElementById("infoPatronLive").innerText =
        `Visitante ${visitante.nombre} (${visitante.rut}) registrado. Inicie la serie, calibre y grabe su patrón.`;
}

function abrirModalPaciente(pacienteId = null) {
    const form = document.getElementById("formNuevoPaciente");
    form.reset();
    document.getElementById("pacienteIdEdicion").value = pacienteId ?? "";
    document.getElementById("modalPacienteTitulo").innerText = pacienteId ? "Editar Paciente" : "Agregar Nuevo Paciente";

    if (pacienteId) {
        const p = pacientesBD.find((x) => x.id === pacienteId);
        document.getElementById("nuevoNombre").value = p.nombre;
        document.getElementById("nuevoRut").value = p.rut;
        document.getElementById("nuevaEstatura").value = p.estatura_cm ?? "";
        document.getElementById("nuevoPeso").value = p.peso_kg ?? "";
        document.getElementById("nuevasNotas").value = p.notas_clinicas ?? "";
    }
    document.getElementById("modalPaciente").classList.remove("hidden");
}

function cerrarModalPaciente() {
    document.getElementById("modalPaciente").classList.add("hidden");
    document.getElementById("formNuevoPaciente").reset();
}

async function guardarPaciente(event) {
    event.preventDefault();
    const id = document.getElementById("pacienteIdEdicion").value;
    const datos = {
        nombre: document.getElementById("nuevoNombre").value,
        rut: document.getElementById("nuevoRut").value,
        estatura_cm: document.getElementById("nuevaEstatura").value,
        peso_kg: document.getElementById("nuevoPeso").value,
        notas_clinicas: document.getElementById("nuevasNotas").value
    };
    try {
        if (id) {
            await peticionConAviso(`/pacientes/${id}`, "PUT", datos);
        } else {
            await peticionConAviso("/pacientes", "POST", datos);
        }
    } catch {
        return;   // el modal queda abierto para corregir
    }
    cerrarModalPaciente();
    await cargarPacientes();
    seleccionarPacienteEjercicio();
}

async function eliminarPaciente(pacienteId) {
    const p = pacientesBD.find((x) => x.id === pacienteId);
    if (!confirm(`¿Eliminar a ${p.nombre}? Se borrarán también sus patrones y sesiones.`)) return;
    try {
        await peticionConAviso(`/pacientes/${pacienteId}`, "DELETE");
    } catch {
        return;
    }
    if (sesionPostSerie && sesionPostSerie.paciente_id === pacienteId) {
        sesionPostSerie = null;
        mostrarAnalisisSesion(null);
    }
    await cargarPacientes();
    seleccionarPacienteEjercicio();
}

/* ---------------------- Pestaña "2. Sesiones" ---------------------- */
// Una sesión agrupa las series de una persona. Numeración por persona:
// "Sesión 2" = su segunda sesión; "Serie 3" = tercera serie de esa sesión.

function pacienteSesionesSeleccionado() {
    const v = document.getElementById("selectPacienteSesiones").value;
    return v ? parseInt(v, 10) : null;
}

/** Desde la tabla de Personas: abre la pestaña Sesiones con esa persona elegida. */
function irASesionesDe(pacienteId) {
    document.getElementById("selectPacienteSesiones").value = String(pacienteId);
    cambiarTab("tabSesiones", true);
}

function refrescarSesionesSiVisible() {
    if (!document.getElementById("tabSesiones").classList.contains("hidden")) cargarSesionesPersona();
}

async function cargarSesionesPersona() {
    const lista = document.getElementById("listaSesiones");
    const titulo = document.getElementById("tituloSesiones");
    let pacienteId = pacienteSesionesSeleccionado();
    if (pacienteId === null && idsSeleccionados().paciente_id !== null) {
        pacienteId = idsSeleccionados().paciente_id;
        document.getElementById("selectPacienteSesiones").value = String(pacienteId);
    }
    if (pacienteId === null) {
        titulo.innerText = "Sesiones";
        lista.innerHTML = `<p class="card-subtitle">Elija una persona.</p>`;
        return;
    }
    const p = pacientesBD.find((x) => x.id === pacienteId);
    titulo.innerText = `Sesiones de ${p ? p.nombre : "la persona"}`;
    lista.innerHTML = `<p class="card-subtitle">Cargando...</p>`;

    let sesiones;
    try {
        sesiones = await peticionConAviso(`/pacientes/${pacienteId}/sesiones`);
    } catch {
        lista.innerHTML = "";
        return;
    }
    if (pacienteSesionesSeleccionado() !== pacienteId) return;   // cambió mientras cargaba
    if (sesiones.length === 0) {
        lista.innerHTML = `<p class="card-subtitle">Todavía no tiene sesiones. Cree una a la izquierda,
            o simplemente inicie una serie en "3. Medir" y se creará sola.</p>`;
        return;
    }
    lista.innerHTML = sesiones.map((se) => renderizarSesion(se, pacienteId)).join("");
}

function renderizarSesion(se, pacienteId) {
    const abierta = se.estado === "abierta";
    const rango = se.fecha_fin ? `${formatearFecha(se.fecha_inicio)} → ${formatearHora(se.fecha_fin)}` : formatearFecha(se.fecha_inicio);
    const series = se.series.length === 0
        ? `<p class="card-subtitle">Sin series todavía${abierta ? ": las que haga en \"3. Medir\" quedarán aquí." : "."}</p>`
        : `<table class="data-table tabla-series">
            <thead><tr><th>Serie</th><th>Hora</th><th>Ejercicio</th><th>Reps</th><th>Sin alerta</th><th>TUT prom.</th><th></th></tr></thead>
            <tbody>${se.series.map((sr) => `
                <tr>
                    <td><strong>Serie ${sr.numero}</strong></td>
                    <td>${formatearHora(sr.fecha_hora)}</td>
                    <td>${escaparHTML(sr.ejercicio || "--")}</td>
                    <td>${sr.total_reps}</td>
                    <td class="${sr.reps_sin_alerta < sr.total_reps ? "text-amber" : "text-emerald"}">${sr.reps_sin_alerta}</td>
                    <td>${sr.tut_promedio !== null ? `${sr.tut_promedio} s` : "--"}</td>
                    <td class="table-actions">
                        <button class="btn-link text-emerald" onclick="abrirSerie(${sr.id})">Ver</button>
                        <button class="btn-link text-red" onclick="eliminarSerie(${sr.id})">Eliminar</button>
                    </td>
                </tr>`).join("")}
            </tbody>
          </table>`;
    return `
        <div class="sesion-item ${abierta ? "sesion-abierta" : ""}">
            <div class="sesion-cabecera">
                <div>
                    <div class="sesion-titulo">
                        <strong>Sesión ${se.numero}</strong>
                        <span class="badge ${abierta ? "badge-online" : "badge-neutral"}">${abierta ? "Abierta" : "Cerrada"}</span>
                    </div>
                    <span class="table-subtext">${rango} · ${se.total_series} serie(s) · ${se.total_reps} rep(s), ${se.reps_sin_alerta} sin alerta</span>
                </div>
                <div class="button-group">
                    ${abierta ? `<button class="btn btn-emerald btn-sm" onclick="medirEnSesion(${pacienteId})">Ir a medir</button>` : ""}
                    <button class="btn btn-secondary btn-sm" onclick="cambiarEstadoSesion(${se.id}, '${abierta ? "cerrada" : "abierta"}')">${abierta ? "Finalizar" : "Reabrir"}</button>
                    <button class="btn-link" onclick="editarNotasSesion(${se.id})">Notas</button>
                    <button class="btn-link text-red" onclick="eliminarSesion(${se.id})">Eliminar</button>
                </div>
            </div>
            ${se.observaciones ? `<p class="sesion-notas">${escaparHTML(se.observaciones)}</p>` : ""}
            ${series}
        </div>`;
}

function formatearHora(iso) {
    if (!iso) return "--";
    const conZona = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
    return new Date(conZona).toLocaleTimeString("es-CL", { timeZone: "America/Santiago", hour: "2-digit", minute: "2-digit" });
}

async function crearSesion() {
    const pacienteId = pacienteSesionesSeleccionado();
    if (pacienteId === null) {
        alert("Elija una persona.");
        return;
    }
    if (serieRealActiva) {
        alert("Detenga la serie actual antes de crear una sesión nueva.");
        return;
    }
    const notas = document.getElementById("notasNuevaSesion").value;
    try {
        await peticionConAviso("/sesiones", "POST", { paciente_id: pacienteId, observaciones: notas });
    } catch {
        return;
    }
    document.getElementById("notasNuevaSesion").value = "";
    await cargarPacientes();
    await cargarSesionesPersona();
    actualizarInfoSesionLive();
}

/** Lleva a "3. Medir" con la persona elegida (sus series quedarán en su sesión abierta). */
function medirEnSesion(pacienteId) {
    if (serieRealActiva && idsSeleccionados().paciente_id !== pacienteId) {
        alert("Detenga la serie actual antes de cambiar de persona.");
        return;
    }
    document.getElementById("selectPacienteLive").value = String(pacienteId);
    seleccionarPacienteEjercicio();
    cambiarTab("tabLive");
}

async function cambiarEstadoSesion(sesionId, estado) {
    if (estado === "cerrada" && serieRealActiva) {
        alert("Detenga la serie actual antes de finalizar la sesión.");
        return;
    }
    try {
        await peticionConAviso(`/sesiones/${sesionId}`, "PUT", { estado });
    } catch {
        return;
    }
    await cargarSesionesPersona();
    actualizarInfoSesionLive();
}

async function editarNotasSesion(sesionId) {
    const actual = (await peticionBackendREST(`/sesiones/${sesionId}`)).observaciones || "";
    const notas = prompt("Notas de la sesión:", actual);
    if (notas === null) return;
    try {
        await peticionConAviso(`/sesiones/${sesionId}`, "PUT", { observaciones: notas });
    } catch {
        return;
    }
    cargarSesionesPersona();
}

async function eliminarSesion(sesionId) {
    if (!confirm("¿Eliminar esta sesión con todas sus series y repeticiones?")) return;
    try {
        await peticionConAviso(`/sesiones/${sesionId}`, "DELETE");
    } catch {
        return;
    }
    if (sesionPostSerie && sesionPostSerie.sesion_id === sesionId) {
        mostrarAnalisisSesion(null);
    }
    await cargarPacientes();
    await cargarSesionesPersona();
    actualizarInfoSesionLive();
}

async function abrirSerie(serieId) {
    await cargarAnalisisSerie(serieId);
    cambiarTab("tabPostSerie");
}

async function eliminarSerie(serieId) {
    if (!confirm("¿Eliminar esta serie y sus repeticiones?")) return;
    try {
        await peticionConAviso(`/series/${serieId}`, "DELETE");
    } catch {
        return;
    }
    if (sesionPostSerie && sesionPostSerie.id === serieId) {
        mostrarAnalisisSesion(null);
    }
    await cargarPacientes();
    await cargarSesionesPersona();
}

/* ---------------------- Patrón del paciente (RF4) ---------------------- */

async function verPatronPaciente(pacienteId) {
    const p = pacientesBD.find((x) => x.id === pacienteId);
    const ejercicioId = idsSeleccionados().ejercicio_id;
    const ejercicio = ejerciciosBD.find((e) => e.id === ejercicioId);

    try {
        patronEnModal = await peticionConAviso(`/pacientes/${pacienteId}/patron?ejercicio_id=${ejercicioId}`);
    } catch {
        return;
    }

    document.getElementById("patronModalTitle").innerText = `Patrón Biomecánico - ${p.nombre}`;
    const sub = document.getElementById("patronModalSub");
    if (patronEnModal) {
        const incl = patronEnModal.inclinacion_postur_ref !== null ? ` | ${etiquetasNodos(ejercicio).nodo2} máx: ${patronEnModal.inclinacion_postur_ref}°` : "";
        sub.innerText = `Ejercicio: ${ejercicio ? ejercicio.nombre : "--"} | Peak de referencia: ${patronEnModal.angulo_principal_ref}°${incl} (forma de la curva ilustrativa)`;
        document.getElementById("patronTolInput").value = patronEnModal.umbral_tolerancia;
    } else {
        sub.innerText = `Ejercicio: ${ejercicio ? ejercicio.nombre : "--"} | Sin patrón grabado: use "Grabar Repetición Patrón" en la pestaña 3. Medir.`;
    }
    document.getElementById("modalPatron").classList.remove("hidden");

    const ctxP = document.getElementById("patronBaseChart").getContext("2d");
    if (chartPatronBase) {
        chartPatronBase.destroy();
    }

    // Se guarda el peak de la repetición patrón; dibujamos la subida y bajada hasta ese peak
    const peak = patronEnModal ? patronEnModal.angulo_principal_ref : 0;
    const tol = patronEnModal ? patronEnModal.umbral_tolerancia : 0;
    const puntosX = Array.from({ length: 41 }, (_, i) => `${i * 2.5}%`);
    const curva = puntosX.map((_, i) => peak * Math.sin(Math.PI * i / 40));

    chartPatronBase = new Chart(ctxP, {
        type: "line",
        data: {
            labels: puntosX,
            datasets: [
                { label: "Trayectoria Patrón (°)", data: curva, borderColor: "#4ee468", borderWidth: 2, tension: 0.4, pointRadius: 0 },
                { label: "Límite superior", data: puntosX.map(() => peak + tol), borderColor: "#ef4444", borderDash: [4, 4], borderWidth: 1, pointRadius: 0 },
                { label: "Límite inferior", data: puntosX.map(() => Math.max(15, peak - tol)), borderColor: "#f59e0b", borderDash: [4, 4], borderWidth: 1, pointRadius: 0 }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            scales: {
                y: { min: 0, suggestedMax: 120, grid: { color: "#2a2a2a" } },
                x: { grid: { display: false } }
            },
            plugins: { legend: { display: false } }
        }
    });
}

function cerrarModalPatron() {
    document.getElementById("modalPatron").classList.add("hidden");
}

function solicitarRegrabacionPatron() {
    cerrarModalPatron();
    cambiarTab("tabLive");
    alert("Inicie la serie, calibre y presione 'Grabar Repetición Patrón'. El patrón anterior queda guardado como inactivo.");
}

async function guardarHolguraPatron() {
    if (!patronEnModal) {
        alert("Este paciente no tiene patrón grabado para el ejercicio seleccionado.");
        return;
    }
    const tol = parseFloat(document.getElementById("patronTolInput").value);
    try {
        await peticionConAviso(`/patrones/${patronEnModal.id}`, "PUT", { umbral_tolerancia: tol });
    } catch {
        return;
    }
    cerrarModalPatron();
    await cargarPacientes();
    seleccionarPacienteEjercicio();   // el servidor recarga la nueva tolerancia
}

/* ---------------------- Análisis Post-Serie (RF6 / RF7) ---------------------- */

async function cargarAnalisisSerie(serieId) {
    try {
        mostrarAnalisisSesion(await peticionBackendREST(`/series/${serieId}`));
    } catch (err) {
        console.warn("No se pudo cargar la serie", err);
    }
}

function calcularResumen(reps) {
    const tuts = reps.map((r) => r.tiempo_bajo_tension || 0);
    const total = tuts.reduce((a, b) => a + b, 0);
    const validas = reps.filter((r) => !r.tuvo_alerta).length;
    const fatiga = (reps.length >= 2 && tuts[0] > 0)
        ? Math.round(((tuts[tuts.length - 1] - tuts[0]) / tuts[0]) * 100)
        : null;
    return {
        total,
        promedio: reps.length ? total / reps.length : 0,
        validas,
        eficiencia: reps.length ? Math.round((validas / reps.length) * 100) : 0,
        fatiga
    };
}

function mostrarAnalisisSesion(sesion) {
    sesionPostSerie = sesion;
    const subtitulo = document.getElementById("postSerieSubtitulo");
    const grid = document.getElementById("repsGrid");

    if (!sesion) {
        subtitulo.innerText = "Aún no hay una serie cargada. Termine una serie o abra una desde la pestaña 2. Sesiones.";
        grid.innerHTML = "";
        chartTut.data.labels = [];
        chartTut.data.datasets[0].data = [];
        chartTut.update();
        ["kpiTutTotal", "kpiTutPromedio", "kpiEficiencia"].forEach((id) => { document.getElementById(id).innerText = "--"; });
        document.getElementById("badgeFatiga").innerHTML = "Índice de Fatiga: <strong>--</strong>";
        return;
    }

    const reps = sesion.repeticiones;
    const etq = etiquetasNodos(sesion);
    subtitulo.innerHTML = `Paciente: <strong class="text-emerald">${escaparHTML(sesion.paciente)}</strong> |
        ${nombreSerie(sesion)} | Ejercicio: ${escaparHTML(sesion.ejercicio || "Sin patrón")} | Fecha: ${formatearFecha(sesion.fecha_hora)}
        ${sesion.angulo_principal_ref !== null ? ` | Patrón: ${sesion.angulo_principal_ref}° ±${sesion.umbral_tolerancia}°` : ""}`;

    grid.innerHTML = reps.length === 0
        ? `<p class="card-subtitle">Esta serie no tiene repeticiones registradas.</p>`
        : reps.map((r) => {
            const falla = r.tuvo_alerta;
            const desv = r.desviacion_patron !== null ? ` | Desviación vs patrón: ${r.desviacion_patron}°` : "";
            const lineaNodo2 = r.inclinacion_postural_max !== null ? `<p class="rep-dev">${escaparHTML(etq.nodo2)} máx: ${r.inclinacion_postural_max}°</p>` : "";
            return `
                <div class="rep-card ${falla ? "rep-card-fail" : ""}">
                    <div class="rep-header ${falla ? "text-red" : ""}">
                        <span>Repetición ${r.num_repeticion}</span>
                        ${falla ? `<strong>${escaparHTML(r.motivo_alerta || "FALLA")}</strong>` : `<span class="text-emerald">TÉCNICA OK</span>`}
                    </div>
                    <p class="rep-time ${falla ? "text-red" : "text-emerald"}">${r.tiempo_bajo_tension} s</p>
                    <p class="rep-dev ${falla ? "text-red-light" : ""}">${escaparHTML(etq.nodo1)} máx: ${r.angulo_principal_max}°${desv}</p>
                    ${lineaNodo2}
                </div>`;
        }).join("");

    chartTut.data.labels = reps.map((r) => `Rep ${r.num_repeticion}${r.tuvo_alerta ? " (Falla)" : ""}`);
    chartTut.data.datasets[0].data = reps.map((r) => r.tiempo_bajo_tension);
    chartTut.data.datasets[0].backgroundColor = reps.map((r) => (r.tuvo_alerta ? "#ef4444" : "#4ee468"));
    chartTut.update();

    const res = calcularResumen(reps);
    document.getElementById("kpiTutTotal").innerText = `${res.total.toFixed(1)} segundos`;
    document.getElementById("kpiTutPromedio").innerText = `${res.promedio.toFixed(2)} segundos`;
    document.getElementById("kpiEficiencia").innerText = `${res.eficiencia}% (${res.validas}/${reps.length} Reps Validadas)`;
    const badge = document.getElementById("badgeFatiga");
    if (res.fatiga === null) {
        badge.className = "badge badge-neutral";
        badge.innerHTML = "Índice de Fatiga: <strong>--</strong>";
    } else {
        badge.className = res.fatiga > 20 ? "badge badge-amber" : "badge badge-online";
        badge.innerHTML = `Índice de Fatiga: <strong>${res.fatiga > 0 ? "+" : ""}${res.fatiga}% Duración</strong>`;
    }
}

/** "Sesión 2 · Serie 3" (numeración por persona). */
function nombreSerie(serie) {
    if (!serie || !serie.numero_serie) return "Serie";
    return serie.numero_sesion ? `Sesión ${serie.numero_sesion} · Serie ${serie.numero_serie}` : `Serie ${serie.numero_serie}`;
}

function exportarCSV() {
    if (!sesionPostSerie || sesionPostSerie.repeticiones.length === 0) {
        alert("No hay una serie con repeticiones cargada para exportar.");
        return;
    }
    const s = sesionPostSerie;
    const fecha = (s.fecha_hora || "").slice(0, 10);
    const etq = etiquetasNodos(s);
    const filas = [["Sesion", "Serie", "Fecha", "Paciente", "RUT", "Ejercicio", "Repeticion", "TUT_s",
        `${etq.nodo1} max (deg)`, "Desviacion_Patron_deg", `${etq.nodo2} max (deg)`, "Alerta", "Motivo"]];
    s.repeticiones.forEach((r) => {
        filas.push([s.numero_sesion ?? "", s.numero_serie ?? "", fecha, s.paciente, s.rut, s.ejercicio || "", r.num_repeticion, r.tiempo_bajo_tension,
            r.angulo_principal_max, r.desviacion_patron ?? "", r.inclinacion_postural_max ?? "",
            r.tuvo_alerta ? "Si" : "No", r.motivo_alerta || ""]);
    });
    const csv = filas.map((f) => f.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(",")).join("\n");

    const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" });
    const enlace = document.createElement("a");
    enlace.href = URL.createObjectURL(blob);
    enlace.download = `${s.paciente.replace(/\s+/g, "_")}_sesion${s.numero_sesion ?? ""}_serie${s.numero_serie ?? s.id}.csv`;
    document.body.appendChild(enlace);
    enlace.click();
    document.body.removeChild(enlace);
}

function abrirModalReporte() {
    const s = sesionPostSerie;
    if (!s) {
        alert("Primero cargue una serie (termínela o ábrala desde la pestaña 2. Sesiones).");
        return;
    }
    document.getElementById("reporteFecha").innerText = formatearFecha(s.fecha_hora);
    document.getElementById("reporteSesionId").innerText = nombreSerie(s);
    document.getElementById("reportePaciente").innerText = s.paciente;
    document.getElementById("reporteRut").innerText = s.rut;
    document.getElementById("reporteEjercicio").innerText = s.ejercicio || "Sin patrón";

    document.getElementById("reporteTablaBody").innerHTML = s.repeticiones.map((r) => `
        <tr>
            <td>Repetición ${r.num_repeticion}</td>
            <td>${r.tiempo_bajo_tension} s</td>
            <td>${r.angulo_principal_max}°${r.desviacion_patron !== null ? ` / ${r.desviacion_patron}°` : ""}</td>
            <td class="${r.tuvo_alerta ? "report-fail" : "report-ok"}">${r.tuvo_alerta ? `Falla: ${escaparHTML(r.motivo_alerta || "")}` : "Técnica Correcta"}</td>
        </tr>`).join("");

    const res = calcularResumen(s.repeticiones);
    const fallas = s.repeticiones.filter((r) => r.tuvo_alerta).map((r) => r.num_repeticion);
    let obs = `Se registraron ${s.repeticiones.length} repeticiones, ${res.validas} con técnica correcta (${res.eficiencia}%). `;
    if (res.fatiga !== null) obs += `La duración de la última repetición varió ${res.fatiga > 0 ? "+" : ""}${res.fatiga}% respecto de la primera (índice de fatiga). `;
    if (fallas.length) obs += `Se emitieron alertas en la(s) repetición(es) ${fallas.join(", ")}.`;
    document.getElementById("reporteObservacion").innerText = obs;

    document.getElementById("modalReporte").classList.remove("hidden");
}

function cerrarModalReporte() {
    document.getElementById("modalReporte").classList.add("hidden");
}

// Al cargar la página: conectar WebSocket y traer los datos de PostgreSQL
document.addEventListener("DOMContentLoaded", () => {
    conectarWebSocketServidor();
    cargarDatosIniciales();
});

/* ============================================================================
 * INDICADOR DE ORIENTACIÓN DE LOS 2 SEGMENTOS (CANVAS)
 * Muestra el ángulo de cada nodo respecto de su posición calibrada (0°).
 * No dibuja un cuerpo: sirve igual para cualquier ejercicio.
 * ============================================================================ */
function dibujarDial(ctx, cx, cy, radio, titulo, angulo, patron, tolerancia, color) {
    // Medidor semicircular: 0° (posición calibrada) a la izquierda, 90° arriba, 180° a la derecha
    const punto = (deg, r) => {
        const rad = (deg * Math.PI) / 180;
        return { x: cx - r * Math.cos(rad), y: cy - r * Math.sin(rad) };
    };
    const arco = (desde, hasta, r, estilo, grosor) => {
        ctx.beginPath();
        for (let d = desde; d <= hasta; d += 2) {
            const p = punto(d, r);
            if (d === desde) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y);
        }
        ctx.strokeStyle = estilo;
        ctx.lineWidth = grosor;
        ctx.stroke();
    };

    ctx.save();
    ctx.lineCap = "round";
    arco(0, 180, radio, "#2a2a2a", 6);                       // escala 0°-180°

    if (typeof patron === "number") {                         // banda de tolerancia del patrón
        const min = Math.max(0, patron - tolerancia);
        const max = Math.min(180, patron + tolerancia);
        arco(Math.round(min), Math.round(max), radio, "rgba(163, 163, 163, 0.55)", 10);
        const p = punto(patron, radio + 8);
        const q = punto(patron, radio - 8);
        ctx.beginPath(); ctx.moveTo(q.x, q.y); ctx.lineTo(p.x, p.y);
        ctx.strokeStyle = "#a3a3a3"; ctx.lineWidth = 2; ctx.stroke();
    }

    if (typeof angulo === "number") {                         // aguja con el ángulo actual
        const fin = punto(Math.max(0, Math.min(180, angulo)), radio - 4);
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(fin.x, fin.y);
        ctx.strokeStyle = color; ctx.lineWidth = 6; ctx.stroke();
    }
    ctx.beginPath(); ctx.arc(cx, cy, 6, 0, Math.PI * 2); ctx.fillStyle = "#ffffff"; ctx.fill();

    ctx.fillStyle = "#e5e5e5";
    ctx.font = "600 12px sans-serif";
    ctx.textAlign = "left";
    ctx.fillText(titulo, 8, cy - radio - 14);
    ctx.font = "700 18px sans-serif";
    ctx.fillStyle = typeof angulo === "number" ? color : "#737373";
    ctx.textAlign = "right";
    ctx.fillText(typeof angulo === "number" ? `${angulo.toFixed(1)}°` : "--", 292, cy - radio - 12);
    ctx.restore();
}

/* ----------------------------------------------------------------------------
 * Visualización según el ejercicio:
 *   - Ejercicios con figura 2D propia (sentadilla, curl): se dibuja el monito.
 *   - Cualquier otro ejercicio: medidores genéricos de los 2 nodos.
 * Para agregar la figura de un ejercicio nuevo, sumar una entrada en FIGURAS_2D.
 * -------------------------------------------------------------------------- */
const FIGURAS_2D = {
    sentadilla: { titulo: "Simulación Postural 2D (Vista Lateral)", dibujar: dibujarSentadilla },
    curl: { titulo: "Simulación Postural 2D (Vista Lateral)", dibujar: dibujarCurl }
};

function figuraDelEjercicio(ejercicio) {
    if (!ejercicio || !ejercicio.nombre) return null;
    const nombre = ejercicio.nombre.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const clave = Object.keys(FIGURAS_2D).find((k) => nombre.includes(k));
    return clave ? FIGURAS_2D[clave] : null;
}

function actualizarIndicadorSegmentos(anguloNodo1, anguloNodo2, patron, tolerancia = 10, hayError = false) {
    const canvas = document.getElementById("avatarCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    const ejercicio = ejercicioSeleccionado();
    const figura = figuraDelEjercicio(ejercicio);
    const titulo = document.getElementById("tituloVisual");

    if (figura) {
        if (titulo) titulo.innerText = figura.titulo;
        const ref = (typeof patron === "number") ? patron : anguloNodo1;
        figura.dibujar(ctx, anguloNodo1 || 0, anguloNodo2, ref, hayError);
        return;
    }

    if (titulo) titulo.innerText = "Orientación de los Segmentos";
    const etiquetas = etiquetasNodos(ejercicio);
    const color = hayError ? "#ef4444" : "#4ee468";
    dibujarDial(ctx, 150, 140, 105, `Nodo 1: ${etiquetas.nodo1}`, anguloNodo1, patron, tolerancia, color);
    dibujarDial(ctx, 150, 302, 105, `Nodo 2: ${etiquetas.nodo2}`, anguloNodo2, null, 0, "#4ee468");
}

function dibujarSuelo(ctx) {
    ctx.strokeStyle = "#2a2a2a";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(30, 285);
    ctx.lineTo(270, 285);
    ctx.stroke();
}

/* ---- Sentadilla: Nodo 1 = flexión de muslo, Nodo 2 = inclinación de tronco ---- */
function dibujarCuerpo(ctx, angTibiaDeg, angFemurDeg, color, esFantasma = false, angTorsoDeg = null) {
    const radTibia = (angTibiaDeg * Math.PI) / 180;
    const radFemur = (angFemurDeg * Math.PI) / 180;

    const L_tibia = 75;
    const L_femur = 80;
    const L_torso = 85;

    const tobillo = { x: 150, y: 280 };

    const rodilla = {
        x: tobillo.x + L_tibia * Math.sin(radTibia),
        y: tobillo.y - L_tibia * Math.cos(radTibia)
    };

    const cadera = {
        x: rodilla.x - L_femur * Math.sin(radFemur),
        y: rodilla.y - L_femur * Math.cos(radFemur)
    };

    // Si llega dato del Nodo 2 (espalda), usa ese ángulo real; si no, usa el cálculo automático
    const inclinacionTorso = (angTorsoDeg !== null)
        ? (angTorsoDeg * Math.PI) / 180
        : radFemur * 0.45;

    const hombro = {
        x: cadera.x + L_torso * Math.sin(inclinacionTorso),
        y: cadera.y - L_torso * Math.cos(inclinacionTorso)
    };

    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = esFantasma ? 6 : 10;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    if (esFantasma) ctx.setLineDash([6, 6]);

    ctx.beginPath();
    ctx.moveTo(tobillo.x - 10, tobillo.y);
    ctx.lineTo(tobillo.x + 22, tobillo.y);
    ctx.moveTo(tobillo.x, tobillo.y);
    ctx.lineTo(rodilla.x, rodilla.y);
    ctx.lineTo(cadera.x, cadera.y);
    ctx.lineTo(hombro.x, hombro.y);
    ctx.stroke();

    ctx.lineWidth = esFantasma ? 4 : 6;
    ctx.beginPath();
    ctx.moveTo(hombro.x, hombro.y + 8);
    ctx.lineTo(hombro.x + 55, hombro.y + 15);
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(hombro.x + 4, hombro.y - 22, 14, 0, Math.PI * 2);
    ctx.fill();

    if (!esFantasma) {
        ctx.fillStyle = '#ffffff';
        ctx.beginPath();
        ctx.arc(rodilla.x, rodilla.y, 5, 0, Math.PI * 2);
        ctx.fill();
    }
    ctx.restore();
}

function dibujarSentadilla(ctx, anguloActual, anguloNodo2, ref, hayError) {
    dibujarSuelo(ctx);
    // 1. Sombra del patrón ideal
    dibujarCuerpo(ctx, Math.min(ref * 0.32, 35), ref, "rgba(163, 163, 163, 0.35)", true, null);
    // 2. Paciente en vivo (piernas con Nodo 1, tronco con Nodo 2)
    const color = hayError ? "#ef4444" : "#4ee468";
    dibujarCuerpo(ctx, Math.min(anguloActual * 0.32, 35), anguloActual, color, false, anguloNodo2);
}

/* ---- Curl de bíceps: Nodo 1 = flexión de codo, Nodo 2 = inclinación de tronco ---- */
function dibujarBrazo(ctx, anguloCodo, anguloTronco, color, esFantasma) {
    const cadera = { x: 125, y: 195 };
    const L_tronco = 95, L_brazo = 62, L_antebrazo = 58;
    const radTronco = ((anguloTronco || 0) * Math.PI) / 180;
    const hombro = { x: cadera.x + L_tronco * Math.sin(radTronco), y: cadera.y - L_tronco * Math.cos(radTronco) };
    // El brazo cuelga levemente adelantado respecto del tronco para que se distinga
    const radBrazo = radTronco - 0.2;
    const codo = { x: hombro.x - L_brazo * Math.sin(radBrazo), y: hombro.y + L_brazo * Math.cos(radBrazo) };
    // 0° = antebrazo colgando; al flexionar el codo sube hacia adelante
    const radCodo = (Math.max(0, Math.min(160, anguloCodo)) * Math.PI) / 180 - radBrazo;
    const mano = { x: codo.x + L_antebrazo * Math.sin(radCodo), y: codo.y + L_antebrazo * Math.cos(radCodo) };

    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (esFantasma) ctx.setLineDash([6, 6]);

    if (!esFantasma) {
        ctx.lineWidth = 10;                                   // piernas y tronco
        ctx.beginPath();
        ctx.moveTo(cadera.x - 14, 283); ctx.lineTo(cadera.x, cadera.y); ctx.lineTo(cadera.x + 14, 283);
        ctx.moveTo(cadera.x, cadera.y); ctx.lineTo(hombro.x, hombro.y);
        ctx.stroke();
        ctx.beginPath();                                      // cabeza
        ctx.arc(hombro.x + 22 * Math.sin(radTronco), hombro.y - 24 * Math.cos(radTronco), 14, 0, Math.PI * 2);
        ctx.fill();
    }
    ctx.lineWidth = esFantasma ? 5 : 7;                       // brazo y antebrazo
    ctx.beginPath();
    ctx.moveTo(hombro.x, hombro.y); ctx.lineTo(codo.x, codo.y); ctx.lineTo(mano.x, mano.y);
    ctx.stroke();
    ctx.lineWidth = esFantasma ? 4 : 6;                       // mancuerna
    ctx.beginPath();
    ctx.moveTo(mano.x - 12, mano.y); ctx.lineTo(mano.x + 12, mano.y);
    ctx.stroke();
    ctx.lineWidth = esFantasma ? 8 : 12;
    ctx.beginPath();
    ctx.moveTo(mano.x - 14, mano.y); ctx.lineTo(mano.x - 10, mano.y);
    ctx.moveTo(mano.x + 10, mano.y); ctx.lineTo(mano.x + 14, mano.y);
    ctx.stroke();
    if (!esFantasma) {
        ctx.fillStyle = "#ffffff";
        ctx.beginPath(); ctx.arc(codo.x, codo.y, 5, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
}

function dibujarCurl(ctx, anguloActual, anguloNodo2, ref, hayError) {
    dibujarSuelo(ctx);
    dibujarBrazo(ctx, ref, anguloNodo2, "rgba(163, 163, 163, 0.35)", true);
    dibujarBrazo(ctx, anguloActual, anguloNodo2, hayError ? "#ef4444" : "#4ee468", false);
}

window.addEventListener("DOMContentLoaded", () => {
    actualizarIndicadorSegmentos(0, null, null, 10, false);
    actualizarPasos();
});

let serieRealActiva = false;

function toggleSerieReal() {
    if (!websocketCliente || websocketCliente.readyState !== WebSocket.OPEN) {
        alert("El servidor Python (servidor.py) no está conectado por WebSocket.");
        return;
    }

    if (simulacionActiva) {
        toggleSimulacion();
    }

    serieRealActiva = !serieRealActiva;
    const btn = document.getElementById("btnControlSerie");

    if (serieRealActiva) {
        const ids = idsSeleccionados();
        if (ids.paciente_id === null) {
            alert("No hay paciente seleccionado: la serie se mostrará en vivo pero NO se guardará en la base de datos.");
        }
        websocketCliente.send(JSON.stringify({ accion: "START", ...ids }));
        btn.innerText = "Detener y Guardar Serie";
        btn.className = "btn btn-amber";
        actualizarEstadoConexionUI(true, "Serie Activa (100 Hz UDP)");
    } else {
        websocketCliente.send(JSON.stringify({ accion: "STOP" }));
        btn.innerText = "Iniciar Serie";
        btn.className = "btn btn-emerald";
        actualizarEstadoConexionUI(true, "Servidor Conectado (Standby 0 Hz)");
    }
    actualizarPasos();
}
function actualizarTarjetasNodos(nodos, nodoTimeout) {
    [1, 2].forEach((id) => {
        const info = nodos[String(id)];
        if (!info) return;

        const card = document.getElementById(`nodoCard${id}`);
        const badge = document.getElementById(`nodoBadge${id}`);
        const ipEl = document.getElementById(`nodoIp${id}`);
        const angEl = document.getElementById(`nodoAng${id}`);
        const freqEl = document.getElementById(`nodoFreq${id}`);

        if (!card || !badge) return;

        ipEl.innerText = info.ip;
        angEl.innerText = `${info.angulo.toFixed(1)}°`;

        if (info.estado === "ONLINE") {
            card.className = "node-card";
            badge.className = "badge badge-online";
            badge.innerText = "ONLINE (100 Hz)";
            freqEl.innerText = "100 Hz (Recibiendo)";
            freqEl.className = "text-emerald";
        } else if (info.estado === "STANDBY") {
            card.className = "node-card";
            badge.className = "badge badge-amber";
            badge.innerText = "STANDBY (0 Hz)";
            freqEl.innerText = "0 Hz (MPU Dormido)";
            freqEl.className = "text-amber";
        } else if (info.estado === "TIMEOUT") {
            card.className = "node-card node-card-timeout";
            badge.className = "badge badge-danger";
            badge.innerText = "TIMEOUT (>1s)";
            freqEl.innerText = "0 Hz (Desconectado)";
            freqEl.className = "text-red";
        } else {
            card.className = "node-card";
            badge.className = "badge badge-neutral";
            badge.innerText = "OFFLINE";
            freqEl.innerText = "0 Hz (Esperando)";
            freqEl.className = "";
        }
    });

    const notice = document.getElementById("reconexionNotice");
    if (notice) {
        if (nodoTimeout) {
            notice.classList.remove("hidden");
        } else {
            notice.classList.add("hidden");
        }
    }
}
