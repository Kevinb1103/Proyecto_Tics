-- Ranking de la feria: cuenta solo las repeticiones SIN alerta de la mejor serie de cada persona.
-- (Ya viene incluido en migrar_sesiones_series.sql; este archivo sirve para volver a crear la vista.)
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
