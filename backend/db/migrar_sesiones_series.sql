-- =====================================================================
-- BeepMotion - Migración: "sesiones" pasa a ser "series" y se crea una
-- tabla "sesiones" nueva que agrupa varias series de una persona.
--
--   pacientes 1 ── N sesiones 1 ── N series 1 ── N repeticiones
--
-- Ejecutar UNA sola vez en Supabase → SQL Editor → Run.
-- Si ya se ejecutó, se detiene sin tocar nada.
-- No borra repeticiones: solo elimina series que quedaron con 0 repeticiones
-- (las que se creaban al calibrar o grabar el patrón y detener).
-- =====================================================================

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'series') THEN
        RAISE EXCEPTION 'La migración ya se ejecutó: la tabla "series" ya existe.';
    END IF;
END $$;

-- 1) La tabla actual guarda series: se renombra (con su secuencia, índice y columna en repeticiones)
ALTER TABLE sesiones RENAME TO series;

DO $$
DECLARE
    secuencia TEXT := pg_get_serial_sequence('series', 'id');
BEGIN
    IF secuencia IS NOT NULL THEN
        EXECUTE format('ALTER SEQUENCE %s RENAME TO series_id_seq', secuencia);
    END IF;
END $$;

ALTER INDEX IF EXISTS sesiones_pkey RENAME TO series_pkey;
ALTER TABLE repeticiones RENAME COLUMN sesion_id TO serie_id;

-- Ejercicio de cada serie (antes solo se sabía a través del patrón)
ALTER TABLE series ADD COLUMN ejercicio_id INTEGER REFERENCES ejercicios(id) ON DELETE SET NULL;
UPDATE series s SET ejercicio_id = pa.ejercicio_id
FROM patrones pa WHERE pa.id = s.patron_id;

-- 2) Series vacías (calibración / patrón sin repeticiones): se eliminan
DELETE FROM series s
WHERE NOT EXISTS (SELECT 1 FROM repeticiones r WHERE r.serie_id = s.id);

-- 3) Tabla nueva de sesiones
CREATE TABLE sesiones (
    id            SERIAL PRIMARY KEY,
    paciente_id   INTEGER NOT NULL REFERENCES pacientes(id) ON DELETE CASCADE,
    fecha_inicio  TIMESTAMP NOT NULL DEFAULT NOW(),
    fecha_fin     TIMESTAMP,
    observaciones TEXT,
    estado        VARCHAR(10) NOT NULL DEFAULT 'abierta'
                  CHECK (estado IN ('abierta', 'cerrada'))
);

ALTER TABLE series ADD COLUMN sesion_id INTEGER REFERENCES sesiones(id) ON DELETE CASCADE;

-- 4) Las series que ya existían se agrupan en una sesión por persona y día (hora de Chile)
INSERT INTO sesiones (paciente_id, fecha_inicio, fecha_fin, observaciones, estado)
SELECT paciente_id, MIN(fecha_hora), MAX(fecha_hora),
       'Sesión creada al migrar las series anteriores', 'cerrada'
FROM series
GROUP BY paciente_id, ((fecha_hora AT TIME ZONE 'UTC') AT TIME ZONE 'America/Santiago')::date;

UPDATE series s SET sesion_id = se.id
FROM sesiones se
WHERE se.paciente_id = s.paciente_id
  AND ((se.fecha_inicio AT TIME ZONE 'UTC') AT TIME ZONE 'America/Santiago')::date
    = ((s.fecha_hora   AT TIME ZONE 'UTC') AT TIME ZONE 'America/Santiago')::date;

CREATE INDEX IF NOT EXISTS idx_series_sesion ON series (sesion_id);
CREATE INDEX IF NOT EXISTS idx_sesiones_paciente ON sesiones (paciente_id);

-- Igual que las demás tablas: solo el backend (usuario de la BD) puede leerla
ALTER TABLE sesiones ENABLE ROW LEVEL SECURITY;

-- 5) Vista del ranking (misma salida que antes, ahora leyendo "series")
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

COMMIT;
