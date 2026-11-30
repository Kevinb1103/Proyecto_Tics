"""
Filtro de Madgwick (versión IMU de 6 ejes: acelerómetro + giroscopio).

Cada nodo tiene su propio filtro, que mantiene la orientación del sensor como
un cuaternión q = (w, x, y, z). En cada muestra:
  1. El giroscopio predice cuánto giró el sensor (integración de la velocidad angular).
  2. El acelerómetro (que en reposo mide la gravedad) corrige el error acumulado
     del giroscopio (drift), con un descenso de gradiente de paso beta.

Sin magnetómetro (el MPU6050 no tiene), el giro alrededor de la vertical (Yaw)
no se puede corregir. Por eso los ángulos que usa BeepMotion se calculan
comparando la dirección de la gravedad, que no depende del Yaw.

Referencia: S. Madgwick, "An efficient orientation filter for inertial and
inertial/magnetic sensor arrays", 2010.
"""

import math

GYRO_LSB_POR_GRADO = 131.0   # MPU6050 en rango ±250 °/s (valor por defecto del firmware)


# -----------------------------------------------------------------------------
# Operaciones con cuaterniones (tuplas (w, x, y, z))
# -----------------------------------------------------------------------------

def conjugado(q):
    """Rotación inversa (para un cuaternión unitario)."""
    w, x, y, z = q
    return (w, -x, -y, -z)


def multiplicar(a, b):
    """Producto de Hamilton a ⊗ b: compone dos rotaciones (no es conmutativo)."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def angulo_de_rotacion(q):
    """Cuánto gira el cuaternión q, en grados: φ = 2·arccos(|w|)."""
    w = min(1.0, abs(q[0]))
    return math.degrees(2.0 * math.acos(w))


def gravedad_en_sensor(q):
    """Dirección de la vertical vista desde el sensor (vector unitario).
    Es la tercera fila de la matriz de rotación del cuaternión."""
    w, x, y, z = q
    return (
        2.0 * (x * z - w * y),
        2.0 * (w * x + y * z),
        w * w - x * x - y * y + z * z,
    )


def angulo_entre(u, v):
    """Ángulo en grados entre dos vectores unitarios."""
    producto = u[0] * v[0] + u[1] * v[1] + u[2] * v[2]
    return math.degrees(math.acos(max(-1.0, min(1.0, producto))))


def estimar_bias_giroscopio(muestras, max_desviacion_gps=2.0, max_bias_gps=20.0, max_giro_acel=3.0):
    """muestras: lista de (gx, gy, gz, ax, ay, az) crudos tomados durante la calibración.
    El promedio del giroscopio en reposo es el error propio del sensor (bias), pero solo
    se acepta si el sensor estuvo realmente quieto:
      - el giroscopio casi no varía (un movimiento rápido lo haría variar),
      - el bias está dentro de lo que especifica el MPU6050 (±20 °/s),
      - la inclinación que mide el acelerómetro no cambió (detecta movimientos lentos).
    Devuelve (bias, quieto)."""
    if len(muestras) < 20:
        return (0.0, 0.0, 0.0), False
    n = len(muestras)
    media = tuple(sum(m[i] for m in muestras) / n for i in range(3))
    desviacion = max(math.sqrt(sum((m[i] - media[i]) ** 2 for m in muestras) / n) for i in range(3))

    def unitario(m):
        norma = math.sqrt(m[3] ** 2 + m[4] ** 2 + m[5] ** 2) or 1.0
        return (m[3] / norma, m[4] / norma, m[5] / norma)

    # Se compara el promedio del primer y del último cuarto (así el ruido no influye)
    cuarto = max(1, n // 4)
    inicio = tuple(sum(c) / cuarto for c in zip(*[unitario(m) for m in muestras[:cuarto]]))
    final = tuple(sum(c) / cuarto for c in zip(*[unitario(m) for m in muestras[-cuarto:]]))
    norma_i = math.sqrt(sum(c * c for c in inicio)) or 1.0
    norma_f = math.sqrt(sum(c * c for c in final)) or 1.0
    giro_acel = angulo_entre(tuple(c / norma_i for c in inicio), tuple(c / norma_f for c in final))

    quieto = (desviacion / GYRO_LSB_POR_GRADO <= max_desviacion_gps and
              max(abs(v) for v in media) / GYRO_LSB_POR_GRADO <= max_bias_gps and
              giro_acel <= max_giro_acel)
    return media, quieto


# -----------------------------------------------------------------------------
# Filtro
# -----------------------------------------------------------------------------

class FiltroMadgwick:

    def __init__(self, beta=0.1):
        self.beta = beta                 # ganancia: más alto = confía más en el acelerómetro
        self.q = (1.0, 0.0, 0.0, 0.0)
        self.inicializado = False

    def iniciar_desde_acelerometro(self, ax, ay, az):
        """Arranca con la inclinación real del sensor (evita esperar a que converja)."""
        norma = math.sqrt(ax * ax + ay * ay + az * az)
        if norma == 0:
            return
        roll = math.atan2(ay, az)
        pitch = math.atan2(-ax, math.sqrt(ay * ay + az * az))
        cr, sr = math.cos(roll / 2), math.sin(roll / 2)
        cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
        self.q = (cr * cp, sr * cp, cr * sp, -sr * sp)
        self.inicializado = True

    def actualizar(self, gx, gy, gz, ax, ay, az, dt):
        """gx, gy, gz en rad/s; ax, ay, az en cualquier unidad (se normaliza); dt en segundos."""
        if not self.inicializado:
            self.iniciar_desde_acelerometro(ax, ay, az)
            return self.q

        q0, q1, q2, q3 = self.q

        # 1. Variación del cuaternión según el giroscopio: q̇ = ½ · q ⊗ (0, ω)
        q_dot0 = 0.5 * (-q1 * gx - q2 * gy - q3 * gz)
        q_dot1 = 0.5 * (q0 * gx + q2 * gz - q3 * gy)
        q_dot2 = 0.5 * (q0 * gy - q1 * gz + q3 * gx)
        q_dot3 = 0.5 * (q0 * gz + q1 * gy - q2 * gx)

        # 2. Corrección con la gravedad (solo si el acelerómetro mide algo)
        norma = math.sqrt(ax * ax + ay * ay + az * az)
        if norma > 0:
            ax, ay, az = ax / norma, ay / norma, az / norma

            # Error entre la gravedad que predice q y la que mide el acelerómetro
            f1 = 2.0 * (q1 * q3 - q0 * q2) - ax
            f2 = 2.0 * (q0 * q1 + q2 * q3) - ay
            f3 = 1.0 - 2.0 * (q1 * q1 + q2 * q2) - az

            # Gradiente (Jacobiano transpuesto · error)
            s0 = -2.0 * q2 * f1 + 2.0 * q1 * f2
            s1 = 2.0 * q3 * f1 + 2.0 * q0 * f2 - 4.0 * q1 * f3
            s2 = -2.0 * q0 * f1 + 2.0 * q3 * f2 - 4.0 * q2 * f3
            s3 = 2.0 * q1 * f1 + 2.0 * q2 * f2

            norma_s = math.sqrt(s0 * s0 + s1 * s1 + s2 * s2 + s3 * s3)
            if norma_s > 0:
                q_dot0 -= self.beta * s0 / norma_s
                q_dot1 -= self.beta * s1 / norma_s
                q_dot2 -= self.beta * s2 / norma_s
                q_dot3 -= self.beta * s3 / norma_s

        # 3. Integrar y normalizar
        q0 += q_dot0 * dt
        q1 += q_dot1 * dt
        q2 += q_dot2 * dt
        q3 += q_dot3 * dt
        norma_q = math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
        self.q = (q0 / norma_q, q1 / norma_q, q2 / norma_q, q3 / norma_q)
        return self.q
