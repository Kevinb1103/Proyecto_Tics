-- =====================================================================
-- BeepMotion - Modelo de datos relacional (Figura 13 del informe)
-- Se puede ejecutar varias veces: solo crea lo que falta.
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

CREATE TABLE IF NOT EXISTS sesiones (
    id            SERIAL PRIMARY KEY,
    paciente_id   INTEGER NOT NULL REFERENCES pacientes(id) ON DELETE CASCADE,
    patron_id     INTEGER REFERENCES patrones(id) ON DELETE SET NULL,
    fecha_hora    TIMESTAMP DEFAULT NOW(),
    observaciones TEXT
);

CREATE TABLE IF NOT EXISTS repeticiones (
    id                       SERIAL PRIMARY KEY,
    sesion_id                INTEGER NOT NULL REFERENCES sesiones(id) ON DELETE CASCADE,
    num_repeticion           INTEGER NOT NULL,
    tiempo_bajo_tension      REAL,
    angulo_principal_max     REAL,
    desviacion_articular_max REAL,
    inclinacion_postural_max REAL,
    tuvo_alerta              BOOLEAN DEFAULT FALSE,
    motivo_alerta            VARCHAR(120)
);

-- Ejercicios de ejemplo (solo se insertan si no existen)
INSERT INTO ejercicios (nombre, descripcion, nodos_requeridos, etiqueta_angulo_1, etiqueta_angulo_2, etiqueta_angulo_3)
SELECT 'Sentadilla', 'Sentadilla libre o asistida. Nodo 1 en muslo, Nodo 2 en tronco.', 2,
       'Flexión de muslo', NULL, 'Inclinación de tronco'
WHERE NOT EXISTS (SELECT 1 FROM ejercicios WHERE nombre = 'Sentadilla');

INSERT INTO ejercicios (nombre, descripcion, nodos_requeridos, etiqueta_angulo_1, etiqueta_angulo_2, etiqueta_angulo_3)
SELECT 'Curl de Bíceps', 'Flexión de codo. Nodo 1 en antebrazo, Nodo 2 en tronco.', 2,
       'Flexión de codo', NULL, 'Inclinación de tronco'
WHERE NOT EXISTS (SELECT 1 FROM ejercicios WHERE nombre = 'Curl de Bíceps');
