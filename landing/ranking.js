const AUTO_REFRESH_MS = 15000;

const rankingList = document.getElementById("rankingList");
const rankingStatus = document.getElementById("rankingStatus");
const btnRefresh = document.getElementById("btnRefreshRanking");

// Supabase guarda la hora en UTC y la entrega sin zona horaria ("2026-12-02T04:10:00").
// Si no trae zona, se interpreta como UTC y se muestra siempre en hora de Chile.
function formatearFecha(isoString) {
  if (!isoString) return "";
  const conZona = /[zZ]|[+-]\d{2}:?\d{2}$/.test(isoString) ? isoString : `${isoString}Z`;
  const fecha = new Date(conZona);
  if (Number.isNaN(fecha.getTime())) return "";
  return fecha.toLocaleString("es-CL", {
    timeZone: "America/Santiago",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit"
  });
}

function mostrarMensaje(texto) {
  rankingList.replaceChildren();
  const li = document.createElement("li");
  li.className = "ranking-empty";
  li.textContent = texto;
  rankingList.appendChild(li);
}

function renderizarRanking(filas) {
  rankingList.replaceChildren();

  if (!Array.isArray(filas) || filas.length === 0) {
    mostrarMensaje("Aún no hay series registradas. ¡Pasa por el stand a marcar el primer récord!");
    return;
  }

  filas.forEach((fila, idx) => {
    const pos = idx + 1;
    const li = document.createElement("li");
    li.className = "ranking-row";
    if (pos === 1) li.classList.add("ranking-row--first");
    else if (pos <= 3) li.classList.add("ranking-row--podium");

    const spanPos = document.createElement("span");
    spanPos.className = "ranking-pos";
    spanPos.textContent = `#${pos}`;

    const divNombre = document.createElement("div");
    const spanNombre = document.createElement("span");
    spanNombre.className = "ranking-name";
    spanNombre.textContent = fila.nombre || "Participante";
    divNombre.appendChild(spanNombre);

    const fechaTxt = formatearFecha(fila.ultima_sesion);
    if (fechaTxt) {
      const spanMeta = document.createElement("span");
      spanMeta.className = "ranking-meta";
      spanMeta.textContent = `Última serie: ${fechaTxt}`;
      divNombre.appendChild(spanMeta);
    }

    const spanSeries = document.createElement("span");
    spanSeries.className = "ranking-col-series";
    const series = Number(fila.total_series) || 0;
    spanSeries.textContent = `${series} ${series === 1 ? "serie" : "series"}`;

    const divReps = document.createElement("div");
    divReps.className = "ranking-col-reps";

    const spanNum = document.createElement("span");
    spanNum.className = "ranking-reps-num";
    spanNum.textContent = String(fila.max_repeticiones ?? 0);

    const spanUnit = document.createElement("span");
    spanUnit.className = "ranking-reps-unit";
    spanUnit.textContent = Number(fila.max_repeticiones) === 1 ? "rep" : "reps";

    divReps.appendChild(spanNum);
    divReps.appendChild(spanUnit);

    li.appendChild(spanPos);
    li.appendChild(divNombre);
    li.appendChild(spanSeries);
    li.appendChild(divReps);
    rankingList.appendChild(li);
  });
}

async function cargarRanking() {
  btnRefresh.disabled = true;
  rankingStatus.textContent = "Actualizando...";

  try {
    const res = await fetch("/api/ranking");
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const datos = await res.json();
    renderizarRanking(datos);

    const ahora = new Date().toLocaleTimeString("es-CL", {
      timeZone: "America/Santiago",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit"
    });
    rankingStatus.textContent = `Actualizado · ${ahora}`;
  } catch (err) {
    console.error("Error cargando ranking:", err);
    rankingStatus.textContent = "Sin conexión";
    mostrarMensaje("No se pudo cargar el ranking en este momento. Intenta actualizar.");
  } finally {
    btnRefresh.disabled = false;
  }
}

btnRefresh.addEventListener("click", cargarRanking);
cargarRanking();

setInterval(() => {
  if (!document.hidden) {
    cargarRanking();
  }
}, AUTO_REFRESH_MS);