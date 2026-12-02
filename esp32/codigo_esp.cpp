#include <Wire.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <esp_sleep.h>

// ================= CONFIGURACIÓN DEL NODO =================
// ANTES DE FLASHEAR: deja 1 para el Nodo 1 y cambia a 2 para el Nodo 2.
//   Nodo 1 = segmento que se mueve (depende del ejercicio)
//   Nodo 2 = tronco (es el que dispara la alerta de inclinación)
#define NODO_ID_CONFIG 1
// ==========================================================

static_assert(NODO_ID_CONFIG == 1 || NODO_ID_CONFIG == 2,
              "NODO_ID_CONFIG debe ser 1 o 2 (el sistema usa 2 nodos)");
const uint8_t NODO_ID = NODO_ID_CONFIG;

const int MPU_ADDR = 0x68;
const char* ssid = "LOQ 15IAX9"; 
const char* password = "151532cc";
const char* udpAddress = "192.168.137.1"; // IP fija del Hotspot de Windows
const int udpPort = 5000;

WiFiUDP udp;

// Contrato binario de 17 bytes (<BIhhhhhh en Python)
struct __attribute__((packed)) Payload {
  uint8_t nodo_id;
  uint32_t tiempo;
  int16_t acX, acY, acZ;
  int16_t gyX, gyY, gyZ;
};

Payload datos;

// Estado de transmisión y control de tiempos
bool transmitiendo = false;
unsigned long ultimoEnvioMs = 0;
const unsigned long INTERVALO_100HZ_MS = 10; // 10 ms = 100 Hz

// Variables que sobreviven al Deep Sleep en la memoria RTC
RTC_DATA_ATTR int ciclosSinWifi = 0;

// --- Funciones de control de energía del MPU6050 ---
void dormirMPU() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x6B); // Registro PWR_MGMT_1
  Wire.write(0x40); // Bit 6 (SLEEP) en 1 -> Duerme el MPU6050 (~5 uA)
  Wire.endTransmission(true);
}

void despertarMPU() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x6B); // Registro PWR_MGMT_1
  Wire.write(0x00); // Todo en 0 -> Despierta el MPU6050
  Wire.endTransmission(true);
  delay(30); // Pequeña pausa para estabilizar el giroscopio al despertar
}

// --- Función para entrar en Standby (0 Hz, bajo consumo) ---
void entrarEnStandby() {
  transmitiendo = false;
  dormirMPU();
  WiFi.setSleep(true); // Activa Modem-Sleep en Wi-Fi para ahorrar batería
  Serial.println("[STANDBY] MPU6050 dormido (0 Hz). Esperando comando UDP 'START'...");
}

// --- Función para activar la serie (100 Hz, mínima latencia) ---
void iniciarTransmision() {
  WiFi.setSleep(false); // Desactiva ahorro Wi-Fi para mínima latencia (<200ms)
  despertarMPU();
  transmitiendo = true;
  ultimoEnvioMs = millis();
  Serial.println("[ACTIVO] MPU6050 despierto. Transmitiendo a 100 Hz...");
}

// --- Hibernación inteligente cuando el Hotspot está apagado ---
void irADeepSleep() {
  dormirMPU();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  
  ciclosSinWifi++;
  // Primeros ~30 min (120 ciclos de 15s): busca el Hotspot cada 15 segundos.
  // Después de 30 min: busca cada 60 segundos para no gastar batería en la mochila.
  uint64_t segundosSueno = (ciclosSinWifi < 120) ? 15 : 60;
  
  Serial.printf("[AFK] Sin Hotspot. Durmiendo %llu s (Ciclo %d)...\n", segundosSueno, ciclosSinWifi);
  Serial.flush();
  
  esp_sleep_enable_timer_wakeup(segundosSueno * 1000000ULL);
  esp_deep_sleep_start();
}

// --- Conexión al Hotspot con límite de tiempo (evita vaciar la batería) ---
bool conectarConTimeout(unsigned long timeoutMs) {
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(true);
  Serial.print("Buscando Hotspot");
  
  unsigned long inicio = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - inicio >= timeoutMs) {
      Serial.println("\nNo se encontró el Hotspot a tiempo.");
      return false;
    }
    delay(250);
    Serial.print(".");
  }
  
  ciclosSinWifi = 0; // Reiniciamos contador AFK al conectar con éxito
  Serial.println("\nConectado! IP del ESP32: " + WiFi.localIP().toString());
  return true;
}

void setup() {
  Serial.begin(115200);
  Wire.begin(8, 9);
  Wire.setClock(400000); // I2C Rápido a 400 kHz

  datos.nodo_id = NODO_ID;
  Serial.printf("\n=== BeepMotion | NODO %u ===\n", NODO_ID);

  // Apenas arranca, dormimos el MPU6050 para no gastar mientras busca Wi-Fi
  dormirMPU();

  // Intentamos conectar por 15 segundos. Si el Hotspot está apagado, vamos a Deep Sleep
  if (!conectarConTimeout(15000)) {
    irADeepSleep();
  }

  // Escuchamos comandos ("START" / "STOP") en el mismo puerto 5000
  udp.begin(udpPort);

  // Arrancamos en modo Standby esperando la orden del servidor
  entrarEnStandby();
}

void loop() {
  // 1. Verificar si se cayó el Hotspot del Notebook
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Se perdió la conexión con el Hotspot. Reintentando...");
    dormirMPU();
    transmitiendo = false;
    // Si en 2 minutos (120000 ms) no vuelve el Hotspot, pasa a Deep Sleep por ciclos
    if (!conectarConTimeout(120000)) {
      irADeepSleep();
    } else {
      udp.begin(udpPort);
      entrarEnStandby();
    }
  }

  // 2. Escuchar comandos UDP ("START" o "STOP") desde el servidor Python
  int packetSize = udp.parsePacket();
  if (packetSize > 0) {
    char buffer[16];
    int len = udp.read(buffer, sizeof(buffer) - 1);
    if (len > 0) {
      buffer[len] = '\0';
      String cmd = String(buffer);
      cmd.trim();

      if (cmd == "START" && !transmitiendo) {
        iniciarTransmision();
      } else if (cmd == "STOP" && transmitiendo) {
        entrarEnStandby();
      }
    }
  }

  // (Opcional) Permitir escribir START o STOP en el Monitor Serie para pruebas locales
  if (Serial.available() > 0) {
    String cmdSerial = Serial.readStringUntil('\n');
    cmdSerial.trim();
    if (cmdSerial.equalsIgnoreCase("START") && !transmitiendo) {
      iniciarTransmision();
    } else if (cmdSerial.equalsIgnoreCase("STOP") && transmitiendo) {
      entrarEnStandby();
    }
  }

  // 3. Si está en estado ACTIVO, leer MPU6050 y enviar a 100 Hz (cada 10 ms)
  if (transmitiendo) {
    unsigned long ahora = millis();
    if (ahora - ultimoEnvioMs >= INTERVALO_100HZ_MS) {
      ultimoEnvioMs = ahora;

      Wire.beginTransmission(MPU_ADDR);
      Wire.write(0x3B); 
      Wire.endTransmission(false);
      Wire.requestFrom(MPU_ADDR, 14, true);

      if (Wire.available() >= 14) {
        datos.acX = Wire.read() << 8 | Wire.read();
        datos.acY = Wire.read() << 8 | Wire.read();
        datos.acZ = Wire.read() << 8 | Wire.read();
        
        int16_t Tmp = Wire.read() << 8 | Wire.read(); // Descartar temperatura
        
        datos.gyX = Wire.read() << 8 | Wire.read();
        datos.gyY = Wire.read() << 8 | Wire.read();
        datos.gyZ = Wire.read() << 8 | Wire.read();
        
        datos.tiempo = ahora;

        udp.beginPacket(udpAddress, udpPort);
        udp.write((uint8_t*)&datos, sizeof(datos));
        udp.endPacket();
      }
    }
  } else {
    // En Standby hacemos una pequeña pausa para ceder tiempo al ahorro de energía
    delay(20);
  }
}