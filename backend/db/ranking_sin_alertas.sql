-- =====================================================================
-- BeepMotion - Ranking de la feria: contar SOLO repeticiones sin alerta
-- Ejecutar una vez en Supabase -> SQL Editor -> Run. No borra datos.
-- =====================================================================
-- Vista pública para el ranking de la feria / Landing Page (sin exponer RUT ni notas clínicas)
CREATE OR REPLACE VIEW ranking_repeticiones AS
WITH reps_por_sesion AS (
    SELECT
        s.id AS sesion_id,
        s.paciente_id,
        s.fecha_hora,
        COUNT(r.id) FILTER (WHERE r.tuvo_alerta IS NOT TRUE)::INTEGER AS total_reps   -- solo reps sin alerta
    FROM sesiones s
    JOIN repeticiones r ON r.sesion_id = s.id
    GROUP BY s.id, s.paciente_id, s.fecha_hora
)
SELECT
    p.id AS paciente_id,
    p.nombre,
    MAX(rs.total_reps) AS max_repeticiones,
    COUNT(rs.sesion_id)::INTEGER AS total_series,
    MAX(rs.fecha_hora) AS ultima_sesion
FROM pacientes p
JOIN reps_por_sesion rs ON rs.paciente_id = p.id
GROUP BY p.id, p.nombre
HAVING MAX(rs.total_reps) > 0
ORDER BY max_repeticiones DESC, ultima_sesion DESC;