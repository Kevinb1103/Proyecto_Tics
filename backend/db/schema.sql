-- =====================================================================
-- BeepMotion - Modelo de datos relacional
--   pacientes 1-N sesiones 1-N series 1-N repeticiones
-- Para una base NUEVA. Se puede ejecutar varias veces: solo crea lo que falta.
-- Si la base ya tenía la tabla "sesiones" antigua (que guardaba series),
-- usar migrar_sesiones_series.sql en vez de este archivo.
-- =====================================================================

CREATE TABLE IF NOT EXISTS ejercicios (
    id                SERIAL PRIMARY KEY,
    nombre            VARCHAR(100) NOT NULL,
    descripcion       TEXT,
    nodos_requeridos  INTEGER DEFAULT 2,
    etiqueta_angulo_1 VARCHAR(60),   -- ángulo principal (Nodo 1)
    etiqueta_angulo_2 VARCHAR(60),   -- desviación articular (fuera de alcance con 2 nodos)
    etiqueta_angulo_3 VARCHAR(60)    -- inclinación postural (Nodo 2)
);

CREATE TABLE IF NOT EXISTS pacientes (
    id             SERIAL PRIMARY KEY,
    nombre         VARCHAR(120) NOT NULL,
    rut            VARCHAR(12)  NOT NULL UNIQUE,
    estatura_cm    REAL,
    peso_kg        REAL,
    notas_clinicas TEXT,
    fecha_registro TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS patrones (
    id                     SERIAL PRIMARY KEY,
    paciente_id            INTEGER NOT NULL REFERENCES pacientes(id) ON DELETE CASCADE,
    ejercicio_id           INTEGER NOT NULL REFERENCES ejercicios(id),
    angulo_principal_ref   REAL,
    desv_articular_ref     REAL,
    inclinacion_postur_ref REAL,
    umbral_tolerancia      REAL DEFAULT 10,
    activo                 BOOLEAN DEFAULT TRUE
);

-- Una sesión agrupa las series que una persona hace en una visita
CREATE TABLE IF NOT EXISTS sesiones (
    id            SERIAL PRIMARY KEY,
    paciente_id   INTEGER NOT NULL REFERENCES pacientes(id) ON DELETE CASCADE,
    fecha_inicio  TIMESTAMP NOT NULL DEFAULT NOW(),
    fecha_fin     TIMESTAMP,
    observaciones TEXT,
    estado        VARCHAR(10) NOT NULL DEFAULT 'abierta'
                  CHECK (estado IN ('abierta', 'cerrada'))
);

-- Una serie = lo que pasa entre "Iniciar Serie" y "Detener" (solo se guarda si tuvo repeticiones)
CREATE TABLE IF NOT EXISTS series (
    id            SERIAL PRIMARY KEY,
    sesion_id     INTEGER REFERENCES sesiones(id) ON DELETE CASCADE,
    paciente_id   INTEGER NOT NULL REFERENCES pacientes(id) ON DELETE CASCADE,
    patron_id     INTEGER REFERENCES patrones(id) ON DELETE SET NULL,
    ejercicio_id  INTEGER REFERENCES ejercicios(id) ON DELETE SET NULL,
    fecha_hora    TIMESTAMP DEFAULT NOW(),
    observaciones TEXT
);

CREATE TABLE IF NOT EXISTS repeticiones (
    id                       SERIAL PRIMARY KEY,
    serie_id                 INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    num_repeticion           INTEGER NOT NULL,
    tiempo_bajo_tension      REAL,
    angulo_principal_max     REAL,
    desviacion_articular_max REAL,
    inclinacion_postural_max REAL,
    tuvo_alerta              BOOLEAN DEFAULT FALSE,
    motivo_alerta            VARCHAR(120)
);

CREATE INDEX IF NOT EXISTS idx_series_sesion ON series (sesion_id);
CREATE INDEX IF NOT EXISTS idx_sesiones_paciente ON sesiones (paciente_id);

-- Ejercicios de ejemplo (solo se insertan si no existen)
INSERT INTO ejercicios (nombre, descripcion, nodos_requeridos, etiqueta_angulo_1, etiqueta_angulo_2, etiqueta_angulo_3)
SELECT 'Sentadilla', 'Sentadilla libre o asistida. Nodo 1 en muslo, Nodo 2 en tronco.', 2,
       'Flexión de muslo', NULL, 'Inclinación de tronco'
WHERE NOT EXISTS (SELECT 1 FROM ejercicios WHERE nombre = 'Sentadilla');

INSERT INTO ejercicios (nombre, descripcion, nodos_requeridos, etiqueta_angulo_1, etiqueta_angulo_2, etiqueta_angulo_3)
SELECT 'Curl de Bíceps', 'Flexión de codo. Nodo 1 en antebrazo, Nodo 2 en tronco.', 2,
       'Flexión de codo', NULL, 'Inclinación de tronco'
WHERE NOT EXISTS (SELECT 1 FROM ejercicios WHERE nombre = 'Curl de Bíceps');

-- Vista pública para el ranking de la feria / Landing Page (sin exponer RUT ni notas clínicas)
CREATE OR REPLACE VIEW ranking_repeticiones AS
WITH reps_por_serie AS (
    SELECT
        s.id AS serie_id,
        s.paciente_id,
        s.fecha_hora,
        COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS total_reps   -- solo reps sin alerta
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
ORDER BY max_repeticiones DESC, ultima_sesion DESC;
