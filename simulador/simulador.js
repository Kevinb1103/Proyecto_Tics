/* ============================================================================
 * BeepMotion · Simulador de nodos (página)
 *
 * - Dibuja el mismo monito que frontend/js/script.js (dibujarCuerpo / dibujarBrazo).
 * - Al arrastrarlo calcula el ángulo de cada nodo y se lo manda a simulador.py,
 *   que arma los paquetes UDP de 17 bytes a 100 Hz hacia servidor.py.
 * - Se conecta al WebSocket de servidor.py (ws://127.0.0.1:8000) para mostrar
 *   lo que el servidor realmente calculó con esos paquetes (monito celeste).
 * ========================================================================== */

const WS_SERVIDOR = `ws://${location.hostname || "127.0.0.1"}:8000`;
const HZ_GRABACION = 50;

const EJERCICIOS = {
    sentadilla: {
        nodo1: "Nodo 1 · Flexión de muslo",
        nodo2: "Nodo 2 · Inclinación de tronco",
        rango1: [-30, 150],
        rango2: [-30, 100],
        ayuda: "Arrastra los círculos azules: la cadera mueve el Nodo 1 (muslo) y la cabeza el Nodo 2 (tronco)."
    },
    curl: {
        nodo1: "Nodo 1 · Flexión de codo",
        nodo2: "Nodo 2 · Inclinación de tronco",
        rango1: [0, 160],
        rango2: [-30, 60],
        ayuda: "Arrastra los círculos azules: la mano mueve el Nodo 1 (codo) y la cabeza el Nodo 2 (tronco)."
    }
};

const sim = {
    ejercicio: "sentadilla",
    n1: 0,
    n2: 0,
    encendido1: true,
    encendido2: true,
    tx1: false,                 // lo informa simulador.py: true solo después de START
    tx2: false,
    ruido: false,
    siempre: false,
    arrastrando: null,          // "n1" | "n2" | null
    // Lo que calcula el servidor
    srv: { conectado: false, n1: null, n2: null, online1: false, online2: false, ultimo: 0, hayError: false,
           estado1: null, estado2: null, serieDesde: null },
    simOk: false,               // simulador.py responde
    movido: false,              // el usuario ya movió el monito
    // Movimiento personalizado
    grabando: false,
    muestrasGrabacion: [],
    temporizadorGrabacion: null,
    movimiento: null,           // { ejercicio, hz, muestras: [[n1, n2], ...] }
    reproduciendo: false,
    inicioReproduccion: 0
};

const $ = (id) => document.getElementById(id);
const lienzo = $("lienzo");
const ctx = lienzo.getContext("2d");
const limitar = (v, [min, max]) => Math.max(min, Math.min(max, v));
const rad = (deg) => (deg * Math.PI) / 180;
const grados = (r) => (r * 180) / Math.PI;

/* ============================================================================
 * GEOMETRÍA DEL MONITO (mismas medidas que el frontend, canvas de 300 x 320)
 * ========================================================================== */

function geometriaSentadilla(angFemurDeg, angTorsoDeg) {
    const angTibiaDeg = Math.min(angFemurDeg * 0.32, 35);   // igual que dibujarSentadilla()
    const radTibia = rad(angTibiaDeg);
    const radFemur = rad(angFemurDeg);
    const L_tibia = 75, L_femur = 80, L_torso = 85;

    const tobillo = { x: 150, y: 280 };
    const rodilla = { x: tobillo.x + L_tibia * Math.sin(radTibia), y: tobillo.y - L_tibia * Math.cos(radTibia) };
    const cadera = { x: rodilla.x - L_femur * Math.sin(radFemur), y: rodilla.y - L_femur * Math.cos(radFemur) };
    const radTorso = rad(angTorsoDeg);
    const hombro = { x: cadera.x + L_torso * Math.sin(radTorso), y: cadera.y - L_torso * Math.cos(radTorso) };
    const cabeza = { x: hombro.x + 4, y: hombro.y - 22 };
    return { tobillo, rodilla, cadera, hombro, cabeza };
}

function geometriaCurl(anguloCodo, anguloTronco) {
    const cadera = { x: 125, y: 195 };
    const L_tronco = 95, L_brazo = 62, L_antebrazo = 58;
    const radTronco = rad(anguloTronco || 0);
    const hombro = { x: cadera.x + L_tronco * Math.sin(radTronco), y: cadera.y - L_tronco * Math.cos(radTronco) };
    const radBrazo = radTronco - 0.2;
    const codo = { x: hombro.x - L_brazo * Math.sin(radBrazo), y: hombro.y + L_brazo * Math.cos(radBrazo) };
    const radCodo = rad(Math.max(0, Math.min(160, anguloCodo))) - radBrazo;
    const mano = { x: codo.x + L_antebrazo * Math.sin(radCodo), y: codo.y + L_antebrazo * Math.cos(radCodo) };
    const cabeza = { x: hombro.x + 22 * Math.sin(radTronco), y: hombro.y - 24 * Math.cos(radTronco) };
    return { cadera, hombro, codo, mano, cabeza, radTronco, radBrazo };
}

/* ============================================================================
 * DIBUJO (copiado de frontend/js/script.js para que se vea igual)
 * ========================================================================== */

function dibujarSuelo() {
    ctx.strokeStyle = "#334155";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(30, 285);
    ctx.lineTo(270, 285);
    ctx.stroke();
}

function dibujarCuerpo(n1, n2, color, esFantasma) {
    const g = geometriaSentadilla(n1, n2);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = esFantasma ? 6 : 10;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (esFantasma) ctx.setLineDash([6, 6]);

    ctx.beginPath();
    ctx.moveTo(g.tobillo.x - 10, g.tobillo.y);
    ctx.lineTo(g.tobillo.x + 22, g.tobillo.y);
    ctx.moveTo(g.tobillo.x, g.tobillo.y);
    ctx.lineTo(g.rodilla.x, g.rodilla.y);
    ctx.lineTo(g.cadera.x, g.cadera.y);
    ctx.lineTo(g.hombro.x, g.hombro.y);
    ctx.stroke();

    ctx.lineWidth = esFantasma ? 4 : 6;
    ctx.beginPath();
    ctx.moveTo(g.hombro.x, g.hombro.y + 8);
    ctx.lineTo(g.hombro.x + 55, g.hombro.y + 15);
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(g.cabeza.x, g.cabeza.y, 14, 0, Math.PI * 2);
    if (esFantasma) ctx.stroke(); else ctx.fill();

    if (!esFantasma) {
        ctx.fillStyle = "#38bdf8";
        ctx.beginPath();
        ctx.arc(g.rodilla.x, g.rodilla.y, 5, 0, Math.PI * 2);
        ctx.fill();
    }
    ctx.restore();
    return g;
}

function dibujarBrazo(n1, n2, color, esFantasma) {
    const g = geometriaCurl(n1, n2);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (esFantasma) ctx.setLineDash([6, 6]);

    ctx.lineWidth = esFantasma ? 6 : 10;                      // piernas y tronco
    ctx.beginPath();
    ctx.moveTo(g.cadera.x - 14, 283); ctx.lineTo(g.cadera.x, g.cadera.y); ctx.lineTo(g.cadera.x + 14, 283);
    ctx.moveTo(g.cadera.x, g.cadera.y); ctx.lineTo(g.hombro.x, g.hombro.y);
    ctx.stroke();
    ctx.beginPath();                                          // cabeza
    ctx.arc(g.cabeza.x, g.cabeza.y, 14, 0, Math.PI * 2);
    if (esFantasma) ctx.stroke(); else ctx.fill();

    ctx.lineWidth = esFantasma ? 5 : 7;                       // brazo y antebrazo
    ctx.beginPath();
    ctx.moveTo(g.hombro.x, g.hombro.y); ctx.lineTo(g.codo.x, g.codo.y); ctx.lineTo(g.mano.x, g.mano.y);
    ctx.stroke();
    ctx.lineWidth = esFantasma ? 4 : 6;                       // mancuerna
    ctx.beginPath();
    ctx.moveTo(g.mano.x - 12, g.mano.y); ctx.lineTo(g.mano.x + 12, g.mano.y);
    ctx.stroke();
    ctx.lineWidth = esFantasma ? 8 : 12;
    ctx.beginPath();
    ctx.moveTo(g.mano.x - 14, g.mano.y); ctx.lineTo(g.mano.x - 10, g.mano.y);
    ctx.moveTo(g.mano.x + 10, g.mano.y); ctx.lineTo(g.mano.x + 14, g.mano.y);
    ctx.stroke();
    if (!esFantasma) {
        ctx.fillStyle = "#38bdf8";
        ctx.beginPath(); ctx.arc(g.codo.x, g.codo.y, 5, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
    return g;
}

/* Dónde va pegado cada nodo y desde dónde se arrastra */
function puntosDelEjercicio(g) {
    if (sim.ejercicio === "curl") {
        return {
            manija1: g.mano, manija2: g.cabeza,
            sensor1: { a: g.codo, b: g.mano }, sensor2: { a: g.cadera, b: g.hombro }
        };
    }
    return {
        manija1: g.cadera, manija2: g.cabeza,
        sensor1: { a: g.rodilla, b: g.cadera }, sensor2: { a: g.cadera, b: g.hombro }
    };
}

function dibujarSensor(segmento, texto, activo, etiquetaIzquierda = false) {
    const x = (segmento.a.x + segmento.b.x) / 2;
    const y = (segmento.a.y + segmento.b.y) / 2;
    const ang = Math.atan2(segmento.b.y - segmento.a.y, segmento.b.x - segmento.a.x);
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(ang);
    ctx.fillStyle = activo ? "#f59e0b" : "#475569";
    ctx.strokeStyle = "#0f172a";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.roundRect(-9, -6, 18, 12, 3);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
    ctx.fillStyle = activo ? "#fbbf24" : "#64748b";
    ctx.font = "700 9px sans-serif";
    ctx.textAlign = etiquetaIzquierda ? "right" : "left";
    ctx.fillText(texto, etiquetaIzquierda ? x - 12 : x + 12, y + 3);
}

function dibujarManija(p, activa) {
    ctx.save();
    ctx.beginPath();
    ctx.arc(p.x, p.y, activa ? 11 : 9, 0, Math.PI * 2);
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = activa ? 3 : 2;
    ctx.fillStyle = activa ? "rgba(56, 189, 248, 0.35)" : "rgba(56, 189, 248, 0.15)";
    ctx.fill();
    ctx.stroke();
    ctx.restore();
}

function dibujar() {
    ctx.setTransform(lienzo.width / 300, 0, 0, lienzo.height / 320, 0, 0);
    ctx.clearRect(0, 0, 300, 320);
    dibujarSuelo();

    const dibujarFigura = sim.ejercicio === "curl" ? dibujarBrazo : dibujarCuerpo;

    // 1. Lo que calcula el servidor (si llegó algo en el último segundo)
    const srvReciente = sim.srv.conectado && performance.now() - sim.srv.ultimo < 1000;
    if (srvReciente && (sim.srv.online1 || sim.srv.online2)) {
        dibujarFigura(sim.srv.online1 ? sim.srv.n1 : 0, sim.srv.online2 ? sim.srv.n2 : 0,
            "rgba(56, 189, 248, 0.75)", true);
    }

    // 2. Monito simulado (rojo si el servidor está marcando exceso o rango incompleto, como el frontend)
    const color = srvReciente && sim.srv.hayError ? "#ef4444" : "#10b981";
    const g = dibujarFigura(sim.n1, sim.n2, color, false);
    const p = puntosDelEjercicio(g);
    dibujarSensor(p.sensor1, "N1", sim.tx1);
    dibujarSensor(p.sensor2, "N2", sim.tx2, sim.ejercicio === "curl");
    dibujarManija(p.manija1, sim.arrastrando === "n1");
    dibujarManija(p.manija2, sim.arrastrando === "n2");

    // Indicador de grabación / reproducción
    ctx.font = "700 11px sans-serif";
    ctx.textAlign = "left";
    if (sim.grabando) {
        ctx.fillStyle = "#ef4444";
        ctx.fillText(`● REC ${(sim.muestrasGrabacion.length / HZ_GRABACION).toFixed(1)} s`, 10, 18);
    } else if (sim.reproduciendo) {
        ctx.fillStyle = "#38bdf8";
        ctx.fillText("▶ Reproduciendo", 10, 18);
    }
}

/* ============================================================================
 * ARRASTRAR EL MONITO
 * ========================================================================== */

function puntoEnLienzo(evento) {
    const r = lienzo.getBoundingClientRect();
    return {
        x: ((evento.clientX - r.left) * 300) / r.width,
        y: ((evento.clientY - r.top) * 320) / r.height
    };
}

function geometriaActual() {
    return sim.ejercicio === "curl" ? geometriaCurl(sim.n1, sim.n2) : geometriaSentadilla(sim.n1, sim.n2);
}

function moverManija(cual, p) {
    const cfg = EJERCICIOS[sim.ejercicio];
    if (sim.ejercicio === "curl") {
        if (cual === "n1") {
            // Ángulo del codo para que la mano quede donde está el puntero
            const g = geometriaCurl(sim.n1, sim.n2);
            const radCodo = Math.atan2(p.x - g.codo.x, p.y - g.codo.y);
            let ang = grados(radCodo + g.radBrazo);
            if (ang < -90) ang += 360;
            sim.n1 = limitar(ang, cfg.rango1);
        } else {
            sim.n2 = limitar(grados(Math.atan2(p.x - 125, 195 - p.y)), cfg.rango2);
        }
        return;
    }
    if (cual === "n1") {
        // La cadera depende del muslo y de la tibia: buscamos el ángulo que la deja más cerca del puntero
        let mejor = sim.n1, menorDist = Infinity;
        for (let a = cfg.rango1[0]; a <= cfg.rango1[1]; a += 0.25) {
            const c = geometriaSentadilla(a, sim.n2).cadera;
            const d = (c.x - p.x) ** 2 + (c.y - p.y) ** 2;
            if (d < menorDist) { menorDist = d; mejor = a; }
        }
        sim.n1 = mejor;
    } else {
        const c = geometriaSentadilla(sim.n1, sim.n2).cadera;
        sim.n2 = limitar(grados(Math.atan2(p.x - c.x, c.y - p.y)), cfg.rango2);
    }
}

lienzo.addEventListener("pointerdown", (e) => {
    const p = puntoEnLienzo(e);
    const m = puntosDelEjercicio(geometriaActual());
    const d1 = Math.hypot(p.x - m.manija1.x, p.y - m.manija1.y);
    const d2 = Math.hypot(p.x - m.manija2.x, p.y - m.manija2.y);
    if (Math.min(d1, d2) > 40) return;
    detenerReproduccion();
    sim.arrastrando = d1 <= d2 ? "n1" : "n2";
    sim.movido = true;
    lienzo.classList.add("arrastrando");
    lienzo.setPointerCapture(e.pointerId);
    moverManija(sim.arrastrando, p);
});

lienzo.addEventListener("pointermove", (e) => {
    if (sim.arrastrando) moverManija(sim.arrastrando, puntoEnLienzo(e));
});

function soltar() {
    sim.arrastrando = null;
    lienzo.classList.remove("arrastrando");
}
lienzo.addEventListener("pointerup", soltar);
lienzo.addEventListener("pointercancel", soltar);

/* ============================================================================
 * SLIDERS Y EJERCICIO
 * ========================================================================== */

$("sliderN1").addEventListener("input", (e) => { detenerReproduccion(); sim.movido = true; sim.n1 = parseFloat(e.target.value); });
$("sliderN2").addEventListener("input", (e) => { detenerReproduccion(); sim.n2 = parseFloat(e.target.value); });
$("btnPosturaInicial").addEventListener("click", () => { detenerReproduccion(); sim.n1 = 0; sim.n2 = 0; });

function aplicarEjercicio(ejercicio) {
    sim.ejercicio = ejercicio;
    const cfg = EJERCICIOS[ejercicio];
    $("selEjercicio").value = ejercicio;
    $("etqN1").innerText = cfg.nodo1;
    $("etqN2").innerText = cfg.nodo2;
    $("ayudaArrastre").innerText = cfg.ayuda;
    $("sliderN1").min = cfg.rango1[0]; $("sliderN1").max = cfg.rango1[1];
    $("sliderN2").min = cfg.rango2[0]; $("sliderN2").max = cfg.rango2[1];
    sim.n1 = limitar(sim.n1, cfg.rango1);
    sim.n2 = limitar(sim.n2, cfg.rango2);
}
$("selEjercicio").addEventListener("change", (e) => { detenerReproduccion(); aplicarEjercicio(e.target.value); });

function actualizarControles() {
    if (document.activeElement !== $("sliderN1")) $("sliderN1").value = sim.n1;
    if (document.activeElement !== $("sliderN2")) $("sliderN2").value = sim.n2;
    $("valN1").innerText = `${sim.n1.toFixed(1)}°`;
    $("valN2").innerText = `${sim.n2.toFixed(1)}°`;
}

/* ============================================================================
 * COMUNICACIÓN CON simulador.py (la que manda los paquetes UDP)
 * ========================================================================== */

$("chkNodo1").addEventListener("change", (e) => { sim.encendido1 = e.target.checked; });
$("chkNodo2").addEventListener("change", (e) => { sim.encendido2 = e.target.checked; });
$("chkRuido").addEventListener("change", (e) => { sim.ruido = e.target.checked; });
$("chkSiempre").addEventListener("change", (e) => { sim.siempre = e.target.checked; });

let enviando = false;
async function enviarEstado() {
    if (enviando) return;
    enviando = true;
    try {
        const r = await fetch("/api/estado", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                n1: sim.n1, n2: sim.n2,
                encendido1: sim.encendido1, encendido2: sim.encendido2,
                ruido: sim.ruido, siempre: sim.siempre
            })
        });
        const d = await r.json();
        $("txtDestino").innerText = `${d.destino} (comandos en :${d.puerto_comandos})`;
        for (const n of ["1", "2"]) {
            sim[`tx${n}`] = d.transmitiendo[n];
            const [texto, clase] = !d.encendido[n] ? ["APAGADO", "apagado"]
                : d.transmitiendo[n] ? ["TRANSMITIENDO · 100 Hz", "tx"]
                : ["STANDBY · esperando START", "standby"];
            $(`txtEstado${n}`).innerText = texto;
            $(`txtEstado${n}`).className = `estado-nodo ${clase}`;
            $(`txtEnviados${n}`).innerText = `${d.enviados[n].toLocaleString("es-CL")} paquetes enviados`;
        }
        $("txtComando").innerText = d.ultimo_comando ? `${d.ultimo_comando} (hace ${Math.round(d.hace_s)} s)` : "ninguno todavía";
        const transmite = d.transmitiendo["1"] || d.transmitiendo["2"];
        sim.simOk = true;
        ponerBadge("badgeSim", d.error_udp ? "Error UDP" : transmite ? "Enviando a 100 Hz" : "En standby",
            d.error_udp ? "rojo" : transmite ? "verde" : "gris");
        $("txtErrorUdp").classList.toggle("hidden", !d.error_udp);
        if (d.error_udp) $("txtErrorUdp").innerText = `No se pudo enviar: ${d.error_udp}`;
    } catch (err) {
        sim.simOk = false;
        ponerBadge("badgeSim", "Sin conexión con simulador.py", "rojo");
    } finally {
        enviando = false;
    }
}
setInterval(enviarEstado, 40);   // 25 veces por segundo; simulador.py interpola a 100 Hz

function ponerBadge(id, texto, tipo) {
    const b = $(id);
    b.innerText = texto;
    b.className = `badge badge-${tipo}`;
}

/* ============================================================================
 * LO QUE RECIBE EL SERVIDOR (WebSocket de servidor.py)
 * ========================================================================== */

function conectarServidor() {
    let ws;
    try {
        ws = new WebSocket(WS_SERVIDOR);
    } catch (e) {
        setTimeout(conectarServidor, 2000);
        return;
    }
    ws.onopen = () => {
        sim.srv.conectado = true;
        ponerBadge("badgeWs", "Conectado", "verde");
        // El servidor (re)arrancó: los nodos se presentan para que sepa adónde mandar START/STOP
        fetch("/api/anunciar", { method: "POST" }).catch(() => {});
    };
    ws.onclose = () => {
        sim.srv.conectado = false;
        sim.srv.estado1 = sim.srv.estado2 = null;
        sim.srv.serieDesde = null;
        ponerBadge("badgeWs", "Desconectado (¿está corriendo servidor.py?)", "gris");
        setTimeout(conectarServidor, 2000);
    };
    ws.onerror = () => ws.close();
    ws.onmessage = (evento) => {
        let d;
        try { d = JSON.parse(evento.data); } catch { return; }
        if (d.nodos) actualizarNodosServidor(d.nodos);
        if (d.tipo === "sesion_iniciada") sim.srv.serieDesde = performance.now();
        if (d.tipo === "sesion_cerrada") sim.srv.serieDesde = null;
        if (typeof d.angulo_nodo1 !== "number") return;   // mensajes de calibración, sesión, etc.

        sim.srv.n1 = d.angulo_nodo1;
        sim.srv.n2 = d.angulo_nodo2;
        sim.srv.ultimo = performance.now();
        sim.srv.hayError = d.estado_eval === "EXCESO" || d.estado_eval === "INCOMPLETO";
        $("srvN1").innerText = sim.srv.online1 ? `${d.angulo_nodo1.toFixed(1)}°` : "--";
        $("srvN2").innerText = sim.srv.online2 ? `${d.angulo_nodo2.toFixed(1)}°` : "--";
        $("srvReps").innerText = d.repeticiones;
        $("srvSerie").innerText = d.serie_activa ? "SERIE ACTIVA" : "sin serie";

        const ev = $("srvEval");
        ev.innerText = `${d.estado_eval} · ${d.mensaje_eval}`;
        ev.className = "eval " + (sim.srv.hayError ? "alerta"
            : (d.estado_eval === "GRABANDO" || d.estado_eval === "MOVIMIENTO") ? "aviso" : "ok");
    };
}

function actualizarNodosServidor(nodos) {
    for (const n of ["1", "2"]) {
        if (!nodos[n]) continue;
        sim.srv[`online${n}`] = !!nodos[n].online;
        sim.srv[`estado${n}`] = nodos[n].estado;
        $(`srvEstado${n}`).innerText = nodos[n].estado;
        if (!nodos[n].online) $(`srvN${n}`).innerText = "--";
    }
}

/* ============================================================================
 * MOVIMIENTO PERSONALIZADO: grabar, reproducir, guardar y cargar
 * ========================================================================== */

$("btnGrabar").addEventListener("click", () => {
    if (sim.grabando) return terminarGrabacion();
    detenerReproduccion();
    sim.grabando = true;
    sim.muestrasGrabacion = [];
    sim.temporizadorGrabacion = setInterval(() => {
        sim.muestrasGrabacion.push([+sim.n1.toFixed(1), +sim.n2.toFixed(1)]);
        if (sim.muestrasGrabacion.length >= HZ_GRABACION * 600) terminarGrabacion();   // máx. 10 min
    }, 1000 / HZ_GRABACION);
    $("btnGrabar").innerText = "■ Terminar grabación";
    $("btnGrabar").classList.add("grabando");
    $("txtGrabacion").innerText = "Grabando… mueve el monito y pulsa Terminar.";
});

function terminarGrabacion() {
    clearInterval(sim.temporizadorGrabacion);
    sim.grabando = false;
    $("btnGrabar").innerText = "● Grabar";
    $("btnGrabar").classList.remove("grabando");
    if (sim.muestrasGrabacion.length < 5) {
        $("txtGrabacion").innerText = "Grabación demasiado corta.";
        return;
    }
    usarMovimiento({ ejercicio: sim.ejercicio, hz: HZ_GRABACION, muestras: sim.muestrasGrabacion }, "Grabación");
}

function usarMovimiento(mov, origen) {
    sim.movimiento = mov;
    if (mov.ejercicio && EJERCICIOS[mov.ejercicio]) aplicarEjercicio(mov.ejercicio);
    const seg = (mov.muestras.length / mov.hz).toFixed(1);
    $("txtGrabacion").innerText = `${origen}: ${seg} s listos para reproducir.`;
    $("btnReproducir").disabled = false;
    $("btnGuardar").disabled = false;
}

$("btnReproducir").addEventListener("click", iniciarReproduccion);
$("btnDetener").addEventListener("click", detenerReproduccion);

function iniciarReproduccion() {
    if (!sim.movimiento) return;
    if (sim.grabando) terminarGrabacion();
    sim.reproduciendo = true;
    sim.movido = true;
    sim.inicioReproduccion = performance.now();
    $("btnDetener").disabled = false;
}

function detenerReproduccion() {
    sim.reproduciendo = false;
    $("btnDetener").disabled = true;
}

function avanzarReproduccion() {
    if (!sim.reproduciendo || !sim.movimiento) return;
    const { hz, muestras } = sim.movimiento;
    let pos = ((performance.now() - sim.inicioReproduccion) / 1000) * hz;
    if (pos >= muestras.length - 1) {
        if ($("chkBucle").checked) {
            sim.inicioReproduccion = performance.now();
            pos = 0;
        } else {
            [sim.n1, sim.n2] = muestras[muestras.length - 1];
            detenerReproduccion();
            return;
        }
    }
    const i = Math.floor(pos), f = pos - i;          // interpolación lineal entre muestras
    const a = muestras[i], b = muestras[Math.min(i + 1, muestras.length - 1)];
    sim.n1 = a[0] + (b[0] - a[0]) * f;
    sim.n2 = a[1] + (b[1] - a[1]) * f;
}

$("btnGuardar").addEventListener("click", async () => {
    if (!sim.movimiento) return;
    const nombre = $("inpNombre").value.trim() || `${sim.ejercicio}_${new Date().toTimeString().slice(0, 8).replaceAll(":", "")}`;
    try {
        const r = await fetch("/api/movimientos", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nombre, ...sim.movimiento })
        });
        const d = await r.json();
        if (!d.ok) throw new Error(d.error);
        $("txtGrabacion").innerText = `Guardado en simulador/movimientos/${d.nombre}.json`;
        await listarMovimientos(d.nombre);
    } catch (err) {
        $("txtGrabacion").innerText = `No se pudo guardar: ${err.message}`;
    }
});

async function listarMovimientos(seleccionar) {
    const sel = $("selMovimientos");
    try {
        const nombres = await (await fetch("/api/movimientos")).json();
        sel.innerHTML = nombres.length
            ? nombres.map((n) => `<option value="${n}">${n}</option>`).join("")
            : `<option value="">(sin movimientos guardados)</option>`;
        if (seleccionar) sel.value = seleccionar;
    } catch {
        sel.innerHTML = `<option value="">(simulador.py no responde)</option>`;
    }
}

$("btnCargar").addEventListener("click", async () => {
    const nombre = $("selMovimientos").value;
    if (!nombre) return;
    try {
        const mov = await (await fetch(`/movimientos/${encodeURIComponent(nombre)}.json`)).json();
        usarMovimiento(mov, `"${nombre}"`);
        iniciarReproduccion();
    } catch (err) {
        $("txtGrabacion").innerText = `No se pudo cargar ${nombre}.`;
    }
});

/* ============================================================================
 * GENERADOR DE REPETICIONES (curva suave bajar-subir)
 * ========================================================================== */

$("btnGenerar").addEventListener("click", () => {
    const cfg = EJERCICIOS[sim.ejercicio];
    const prof = limitar(parseFloat($("genProf").value) || 0, cfg.rango1);
    const tronco = limitar(parseFloat($("genTronco").value) || 0, cfg.rango2);
    const dur = Math.max(0.5, parseFloat($("genDur").value) || 2.5);
    const reps = Math.max(1, Math.min(50, parseInt($("genReps").value, 10) || 1));
    const pausa = Math.round(0.8 * HZ_GRABACION);
    const n = Math.round(dur * HZ_GRABACION);

    const muestras = [];
    for (let r = 0; r < reps; r++) {
        for (let k = 0; k < pausa; k++) muestras.push([0, 0]);            // de pie
        for (let k = 0; k <= n; k++) {
            const forma = (1 - Math.cos((2 * Math.PI * k) / n)) / 2;      // 0 -> 1 -> 0
            muestras.push([+(prof * forma).toFixed(1), +(tronco * forma).toFixed(1)]);
        }
    }
    for (let k = 0; k < pausa; k++) muestras.push([0, 0]);
    usarMovimiento({ ejercicio: sim.ejercicio, hz: HZ_GRABACION, muestras }, `${reps} rep. a ${prof}°`);
    iniciarReproduccion();
});

/* ============================================================================
 * GUÍA PASO A PASO: revisa en vivo cada parte de la cadena y dice qué hacer
 * ========================================================================== */

const PAGINA_NORMAL = `http://${location.hostname || "127.0.0.1"}:8001`;
const CMD = "<code>bash simulador/iniciar_simulador.sh</code>";

function evaluarPasos() {
    const encendidos = [1, 2].filter((n) => sim[`encendido${n}`]);
    const vistos = encendidos.filter((n) => sim.srv[`estado${n}`] && sim.srv[`estado${n}`] !== "OFFLINE");
    const transmite = sim.tx1 || sim.tx2;
    const srvReciente = sim.srv.conectado && performance.now() - sim.srv.ultimo < 1000;
    const serieSinStart = sim.srv.serieDesde !== null && performance.now() - sim.srv.serieDesde > 2000;

    return [
        location.protocol === "file:"
            ? { ok: false, error: true, texto: `Abriste el archivo directo. Abre <b>http://127.0.0.1:8010</b> en el navegador (después de ejecutar ${CMD}).` }
            : { ok: sim.simOk, error: true, texto: `simulador.py no responde. En una terminal, en la carpeta Proyecto_Tics, ejecuta ${CMD}.` },
        { ok: sim.srv.conectado, error: true, texto: `servidor.py no está corriendo. Cierra todo y ejecuta ${CMD} (inicia el servidor y el simulador juntos).` },
        encendidos.length === 0
            ? { ok: false, error: true, texto: "Los dos nodos están apagados: marca <b>Nodo 1 encendido</b> abajo." }
            : { ok: vistos.length === encendidos.length, error: false, texto: "Los nodos se presentan solos al conectarse. Si no aparece en unos segundos, recarga esta página (F5)." },
        serieSinStart && !transmite
            ? { ok: false, error: true, texto: "El servidor inició la serie pero los nodos no recibieron START: el servidor abierto es la <b>versión antigua</b>. Ciérralo con Ctrl+C y ejecuta " + CMD + "." }
            : { ok: transmite, error: false, texto: `En la <a href="${PAGINA_NORMAL}" target="_blank">página normal (puerto 8001)</a> pulsa <b>Iniciar Serie</b>. Los nodos pasan de STANDBY a TRANSMITIENDO.` },
        { ok: srvReciente && sim.movido, error: false,
          texto: "Arrastra los círculos azules del monito (o usa los sliders). El monito celeste es lo que calcula el servidor: debe seguir al verde. Después, en la página normal: <b>Calibrar</b> con el monito de pie y <b>Grabar patrón</b>." }
    ];
}

const pasosMostrados = [];
function actualizarPasos() {
    const pasos = evaluarPasos();
    let primeroPendiente = pasos.findIndex((p) => !p.ok);
    pasos.forEach((p, i) => {
        let clase, icono, texto = "";
        if (p.ok && (primeroPendiente === -1 || i < primeroPendiente)) {
            clase = "ok"; icono = "✓";
        } else if (i === primeroPendiente) {
            clase = p.error ? "error" : "actual"; icono = p.error ? "!" : String(i + 1); texto = p.texto;
        } else {
            clase = "pendiente"; icono = String(i + 1);
        }
        const clave = `${clase}|${texto}`;
        if (pasosMostrados[i] === clave) return;   // solo tocamos el HTML si cambió (así los links se pueden clickear)
        pasosMostrados[i] = clave;
        const li = $(`paso${i + 1}`);
        li.className = clase;
        li.querySelector(".icono").innerText = icono;
        li.querySelector("p").innerHTML = texto;
    });
}

/* ============================================================================
 * BUCLE PRINCIPAL
 * ========================================================================== */

function cuadro() {
    avanzarReproduccion();
    actualizarControles();
    actualizarPasos();
    dibujar();
    requestAnimationFrame(cuadro);
}

aplicarEjercicio("sentadilla");
listarMovimientos();
conectarServidor();
requestAnimationFrame(cuadro);
