#include <WiFi.h>
#include <WebServer.h>
#include <Wire.h>
#include <Adafruit_AS7341.h>
#include "web_page.h"

// ================= กำหนดขา I2C สำหรับเซนเซอร์ 2 ตัว =================
#define I2C1_SDA 4
#define I2C1_SCL 5
#define I2C2_SDA 6
#define I2C2_SCL 7
#define RGB_LED_PIN 48

#ifndef AS7341_I2CADDR_DEFAULT
#define AS7341_I2CADDR_DEFAULT 0x39
#endif

// ================= โครงสร้างการตั้งค่า Wi-Fi =================
struct WifiProfile {
  const char* ssid;
  const char* pass;
  bool useStaticIP;
  IPAddress localIP;
  IPAddress gateway;
  IPAddress subnet;
  IPAddress dns1;
  IPAddress dns2;
};

WifiProfile WIFI_LIST[] = {
  { "AMD Takaya Office 2.4G",
    "Takaya2026@",
    true,
    IPAddress(10, 87, 1, 90),
    IPAddress(10, 87, 1, 200),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) },
  { "AMD Takaya Office 2.4G",
    "Takaya2026@",
    true,
    IPAddress(10, 87, 1, 89),
    IPAddress(10, 87, 1, 200),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) },
  { "Handwork_2.4G",
    "Takaya2026@",
    true,
    IPAddress(10, 87, 1, 90),
    IPAddress(10, 87, 1, 200),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) },
  { "Handwork_2.4G",
    "Takaya2026@",
    true,
    IPAddress(10, 87, 1, 89),
    IPAddress(10, 87, 1, 200),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) }
};

const int WIFI_COUNT = sizeof(WIFI_LIST) / sizeof(WIFI_LIST[0]);
const unsigned long WIFI_TIMEOUT_MS = 10000;
int currentWifiIdx = 0;
bool wifiConnecting = false;
bool wasWifiConnected = false;
unsigned long wifiAttemptStart = 0;
// =========================================================

Adafruit_AS7341 as7341_1;
Adafruit_AS7341 as7341_2;

Adafruit_AS7341* sensorList[2] = { &as7341_1, &as7341_2 };
TwoWire* wireList[2] = { &Wire, &Wire1 };
const int SENSOR_PINS[2][2] = { { I2C1_SDA, I2C1_SCL }, { I2C2_SDA, I2C2_SCL } };

WebServer server(80);

struct SensorConfig {
  float gain = 512.0f;   // 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512
  int intMs = 200;       // Preset: 10, 29, 50, 100, 200, 500 ms
  uint8_t atime = 71;
  uint16_t astep = 999;  // (71+1)*(999+1)*2.78us ≈ 200.2ms
  uint16_t satLimit = 64224;
} cfg;

struct SensorData {
  bool connected = false;
  uint16_t f1 = 0;     // 415nm (Violet)
  uint16_t f2 = 0;     // 445nm (Indigo)
  uint16_t f3 = 0;     // 480nm (Blue)
  uint16_t f4 = 0;     // 515nm (Cyan)
  uint16_t f5 = 0;     // 555nm (Green)
  uint16_t f6 = 0;     // 590nm (Yellow)
  uint16_t f7 = 0;     // 630nm (Orange)
  uint16_t f8 = 0;     // 680nm (Red)
  uint16_t clear = 0;  // Clear
  uint16_t nir = 0;    // 910nm (NIR)

  // ค่าประมาณการ RGB สำหรับแสดง Preview สีและไฟ Onboard LED (รวมถึง Backward Compatibility)
  uint16_t r_est = 0, g_est = 0, b_est = 0;
  float red = 0, green = 0, blue = 0;
  bool saturated = false;
};

SensorData sensors[2];
unsigned long lastTimestamp = 0;
unsigned long lastReadTime = 0;

struct LedState {
  String mode = "auto";  // "auto" (ตาม S1), "auto2" (ตาม S2), "manual"
  uint8_t r = 0, g = 0, b = 0;
} led;

void updateOnboardLED(uint8_t r, uint8_t g, uint8_t b) {
  led.r = r;
  led.g = g;
  led.b = b;
  rgbLedWrite(RGB_LED_PIN, r, g, b);
}

bool isSensorPresent(int idx) {
  wireList[idx]->beginTransmission(AS7341_I2CADDR_DEFAULT);
  return (wireList[idx]->endTransmission() == 0);
}

void clearSensorData(int idx) {
  SensorData& s = sensors[idx];
  s.f1 = s.f2 = s.f3 = s.f4 = s.f5 = s.f6 = s.f7 = s.f8 = 0;
  s.clear = s.nir = 0;
  s.r_est = s.g_est = s.b_est = 0;
  s.red = s.green = s.blue = 0;
  s.saturated = false;
}

as7341_gain_t gainValueToEnum(float g) {
  if (g >= 512.0f) return AS7341_GAIN_512X;
  if (g >= 256.0f) return AS7341_GAIN_256X;
  if (g >= 128.0f) return AS7341_GAIN_128X;
  if (g >= 64.0f)  return AS7341_GAIN_64X;
  if (g >= 32.0f)  return AS7341_GAIN_32X;
  if (g >= 16.0f)  return AS7341_GAIN_16X;
  if (g >= 8.0f)   return AS7341_GAIN_8X;
  if (g >= 4.0f)   return AS7341_GAIN_4X;
  if (g >= 2.0f)   return AS7341_GAIN_2X;
  if (g >= 1.0f)   return AS7341_GAIN_1X;
  return AS7341_GAIN_0_5X;
}

float normalizeGainValue(float g) {
  if (g >= 512.0f) return 512.0f;
  if (g >= 256.0f) return 256.0f;
  if (g >= 128.0f) return 128.0f;
  if (g >= 64.0f)  return 64.0f;
  if (g >= 32.0f)  return 32.0f;
  if (g >= 16.0f)  return 16.0f;
  if (g >= 8.0f)   return 8.0f;
  if (g >= 4.0f)   return 4.0f;
  if (g >= 2.0f)   return 2.0f;
  if (g >= 1.0f)   return 1.0f;
  return 0.5f;
}

void applySensorConfigTo(int idx) {
  if (!sensors[idx].connected) return;
  Adafruit_AS7341* as = sensorList[idx];
  as->setATIME(cfg.atime);
  as->setASTEP(cfg.astep);
  as->setGain(gainValueToEnum(cfg.gain));
}

void applySensorConfig(float gainVal, int intMsVal) {
  cfg.gain = normalizeGainValue(gainVal);

  // คำนวณ ATIME และ ASTEP ตามสูตร t_int = (ATIME + 1) * (ASTEP + 1) * 2.78 us
  if (intMsVal >= 400) {
    cfg.intMs = 500;
    cfg.atime = 179;
    cfg.astep = 999;  // ~500.4 ms
  } else if (intMsVal >= 180) {
    cfg.intMs = 200;
    cfg.atime = 71;
    cfg.astep = 999;  // ~200.2 ms
  } else if (intMsVal >= 80) {
    cfg.intMs = 100;
    cfg.atime = 35;
    cfg.astep = 999;  // ~100.1 ms
  } else if (intMsVal >= 40) {
    cfg.intMs = 50;
    cfg.atime = 29;
    cfg.astep = 599;  // ~50.0 ms
  } else if (intMsVal >= 20) {
    cfg.intMs = 29;
    cfg.atime = 29;
    cfg.astep = 347;  // ~29.0 ms
  } else {
    cfg.intMs = 10;
    cfg.atime = 9;
    cfg.astep = 359;  // ~10.0 ms
  }

  // Max Digital Count ของ AS7341 = min(65535, (ATIME + 1) * (ASTEP + 1))
  uint32_t maxCounts = (uint32_t)(cfg.atime + 1) * (uint32_t)(cfg.astep + 1);
  if (maxCounts > 65535) maxCounts = 65535;
  // เตือน Saturated เมื่อถึง ~98% ของเพดานสัญญาณ
  cfg.satLimit = (uint16_t)(maxCounts * 98 / 100);

  for (int i = 0; i < 2; i++) {
    applySensorConfigTo(i);
  }
  lastReadTime = millis();
}

// ================= ฟังก์ชันจัดการสลับ Wi-Fi =================
void startWifiAttempt(int idx) {
  currentWifiIdx = idx;
  WifiProfile& p = WIFI_LIST[idx];

  WiFi.disconnect(false);
  delay(100);

  if (p.useStaticIP) {
    if (!WiFi.config(p.localIP, p.gateway, p.subnet, p.dns1, p.dns2)) {
      Serial.println("ตั้งค่า Static IP ไม่สำเร็จ!");
    }
  } else {
    WiFi.config(IPAddress(0, 0, 0, 0), IPAddress(0, 0, 0, 0), IPAddress(0, 0, 0, 0));
  }

  Serial.print("\nกำลังลองเชื่อมต่อ Wi-Fi: ");
  Serial.println(p.ssid);

  WiFi.begin(p.ssid, p.pass);
  wifiConnecting = true;
  wifiAttemptStart = millis();
}

void printWifiInfo() {
  Serial.println("\nเชื่อมต่อ Wi-Fi สำเร็จ!");
  Serial.print("SSID:    ");
  Serial.println(WiFi.SSID());
  Serial.print("Web App: http://");
  Serial.println(WiFi.localIP());
  Serial.print("API:     http://");
  Serial.print(WiFi.localIP());
  Serial.println("/api/data");
}

void handleWifiFallback() {
  if (WiFi.status() == WL_CONNECTED) {
    if (!wasWifiConnected) {
      wasWifiConnected = true;
      wifiConnecting = false;
      printWifiInfo();
    }
    return;
  }

  if (wasWifiConnected) {
    wasWifiConnected = false;
    Serial.println("Wi-Fi หลุดการเชื่อมต่อ! กำลังลองสลับไปเครือข่ายอื่น...");
    startWifiAttempt((currentWifiIdx + 1) % WIFI_COUNT);
    return;
  }

  if (!wifiConnecting || (millis() - wifiAttemptStart >= WIFI_TIMEOUT_MS)) {
    int nextIdx = wifiConnecting ? ((currentWifiIdx + 1) % WIFI_COUNT) : 0;
    startWifiAttempt(nextIdx);
  }
}

// ================= API Handlers =================
String formatGainString(float g) {
  if (g < 1.0f) return "0.5";
  return String((int)g);
}

String rawToJson(const SensorData& s) {
  String r = "{";
  r += "\"f1\":" + String(s.f1) + ",";
  r += "\"f2\":" + String(s.f2) + ",";
  r += "\"f3\":" + String(s.f3) + ",";
  r += "\"f4\":" + String(s.f4) + ",";
  r += "\"f5\":" + String(s.f5) + ",";
  r += "\"f6\":" + String(s.f6) + ",";
  r += "\"f7\":" + String(s.f7) + ",";
  r += "\"f8\":" + String(s.f8) + ",";
  r += "\"clear\":" + String(s.clear) + ",";
  r += "\"nir\":" + String(s.nir);
  r += "}";
  return r;
}

String sensorToJson(int idx) {
  SensorData& s = sensors[idx];
  String j = "{";
  j += "\"id\":" + String(idx + 1) + ",";
  j += "\"sda\":" + String(SENSOR_PINS[idx][0]) + ",";
  j += "\"scl\":" + String(SENSOR_PINS[idx][1]) + ",";
  j += "\"connected\":" + String(s.connected ? "true" : "false") + ",";
  j += "\"raw\":" + rawToJson(s) + ",";
  j += "\"rgb\":{\"r\":" + String((int)s.red) + ",\"g\":" + String((int)s.green) + ",\"b\":" + String((int)s.blue) + "},";
  j += "\"saturated\":" + String(s.saturated ? "true" : "false");
  j += "}";
  return j;
}

void handleRoot() {
  server.send(200, "text/html", index_html);
}

void handleApiData() {
  SensorData& s1 = sensors[0];
  String json = "{";
  json += "\"sensor_type\":\"AS7341\",";
  json += "\"sensor_connected\":" + String(s1.connected ? "true" : "false") + ",";
  json += "\"wifi\":{\"ssid\":\"" + WiFi.SSID() + "\",\"ip\":\"" + WiFi.localIP().toString() + "\"},";
  json += "\"config\":{\"gain\":" + formatGainString(cfg.gain)
       + ",\"integration_ms\":" + String(cfg.intMs)
       + ",\"atime\":" + String(cfg.atime)
       + ",\"astep\":" + String(cfg.astep)
       + ",\"sat_limit\":" + String(cfg.satLimit) + "},";
  json += "\"raw\":" + rawToJson(s1) + ",";
  json += "\"rgb\":{\"r\":" + String((int)s1.red) + ",\"g\":" + String((int)s1.green) + ",\"b\":" + String((int)s1.blue) + "},";
  json += "\"wavelengths_nm\":{\"f1\":415,\"f2\":445,\"f3\":480,\"f4\":515,\"f5\":555,\"f6\":590,\"f7\":630,\"f8\":680,\"nir\":910},";
  json += "\"saturated\":" + String(s1.saturated ? "true" : "false") + ",";
  json += "\"sensors\":[" + sensorToJson(0) + "," + sensorToJson(1) + "],";
  json += "\"led\":{\"mode\":\"" + led.mode + "\",\"r\":" + String(led.r) + ",\"g\":" + String(led.g) + ",\"b\":" + String(led.b) + "},";
  json += "\"timestamp_ms\":" + String(lastTimestamp);
  json += "}";

  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(200, "application/json", json);
}

void handleApiConfig() {
  float newGain = server.hasArg("gain") ? server.arg("gain").toFloat() : cfg.gain;
  int newInt = server.hasArg("int_ms") ? server.arg("int_ms").toInt() : cfg.intMs;
  applySensorConfig(newGain, newInt);

  String json = "{\"status\":\"ok\",\"gain\":" + formatGainString(cfg.gain)
              + ",\"integration_ms\":" + String(cfg.intMs)
              + ",\"sat_limit\":" + String(cfg.satLimit) + "}";
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(200, "application/json", json);
}

void handleApiLed() {
  if (server.hasArg("mode")) {
    String m = server.arg("mode");
    if (m == "auto" || m == "auto1") {
      led.mode = "auto";
    } else if (m == "auto2") {
      led.mode = "auto2";
    } else if (m == "manual") {
      led.mode = "manual";
    }
  }

  if (led.mode == "manual" && server.hasArg("r") && server.hasArg("g") && server.hasArg("b")) {
    uint8_t r = constrain(server.arg("r").toInt(), 0, 255);
    uint8_t g = constrain(server.arg("g").toInt(), 0, 255);
    uint8_t b = constrain(server.arg("b").toInt(), 0, 255);
    updateOnboardLED(r, g, b);
  }

  String json = "{\"status\":\"ok\",\"mode\":\"" + led.mode + "\",\"r\":" + String(led.r) + ",\"g\":" + String(led.g) + ",\"b\":" + String(led.b) + "}";
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(200, "application/json", json);
}

void readSingleSensor(int idx) {
  if (!isSensorPresent(idx)) {
    if (sensors[idx].connected) {
      Serial.printf("เซนเซอร์ AS7341 #%d หลุดการเชื่อมต่อ!\n", idx + 1);
    }
    sensors[idx].connected = false;
    clearSensorData(idx);
    return;
  }

  if (!sensors[idx].connected) {
    if (sensorList[idx]->begin(AS7341_I2CADDR_DEFAULT, wireList[idx])) {
      sensors[idx].connected = true;
      applySensorConfigTo(idx);
      Serial.printf("เชื่อมต่อเซนเซอร์ AS7341 #%d กลับคืนมาสำเร็จ!\n", idx + 1);
    }
    return;
  }

  uint16_t readings[12] = { 0 };
  if (!sensorList[idx]->readAllChannels(readings)) {
    Serial.printf("อ่านค่า AS7341 #%d ไม่สำเร็จในรอบนี้\n", idx + 1);
    return;
  }

  SensorData& s = sensors[idx];
  s.f1    = readings[AS7341_CHANNEL_415nm_F1];
  s.f2    = readings[AS7341_CHANNEL_445nm_F2];
  s.f3    = readings[AS7341_CHANNEL_480nm_F3];
  s.f4    = readings[AS7341_CHANNEL_515nm_F4];
  s.f5    = readings[AS7341_CHANNEL_555nm_F5];
  s.f6    = readings[AS7341_CHANNEL_590nm_F6];
  s.f7    = readings[AS7341_CHANNEL_630nm_F7];
  s.f8    = readings[AS7341_CHANNEL_680nm_F8];
  s.clear = readings[AS7341_CHANNEL_CLEAR];
  s.nir   = readings[AS7341_CHANNEL_NIR];

  // ประมาณค่าสัดส่วนสี R, G, B จากย่านความยาวคลื่นหลักสำหรับแสดงสี Preview และไฟ RGB LED
  uint32_t rBand = (uint32_t)s.f7 + (uint32_t)s.f8 + ((uint32_t)s.f6 / 2);
  uint32_t gBand = (uint32_t)s.f4 + (uint32_t)s.f5 + ((uint32_t)s.f6 / 2);
  uint32_t bBand = (uint32_t)s.f2 + (uint32_t)s.f3 + ((uint32_t)s.f1 / 2);

  s.r_est = (uint16_t)min((uint32_t)65535, rBand / 2);
  s.g_est = (uint16_t)min((uint32_t)65535, gBand / 2);
  s.b_est = (uint16_t)min((uint32_t)65535, bBand / 2);

  uint32_t totalVis = rBand + gBand + bBand;
  if (totalVis == 0 || s.clear == 0) {
    s.red = 0;
    s.green = 0;
    s.blue = 0;
  } else {
    // ปรับสเกลสีให้สว่างเห็นสีชัดเจนบน Swatch และ RGB LED (อิงช่องที่เด่นสุดเป็น 255 เมื่อมีแสงพอ)
    uint32_t maxBand = max(rBand, max(gBand, bBand));
    float brightnessFactor = constrain((float)s.clear / 120.0f, 0.15f, 1.0f);
    if (maxBand > 0) {
      s.red   = constrain(((float)rBand / (float)maxBand) * 255.0f * brightnessFactor, 0.0f, 255.0f);
      s.green = constrain(((float)gBand / (float)maxBand) * 255.0f * brightnessFactor, 0.0f, 255.0f);
      s.blue  = constrain(((float)bBand / (float)maxBand) * 255.0f * brightnessFactor, 0.0f, 255.0f);
    }
  }

  s.saturated = (
    s.f1 >= cfg.satLimit || s.f2 >= cfg.satLimit || s.f3 >= cfg.satLimit || s.f4 >= cfg.satLimit ||
    s.f5 >= cfg.satLimit || s.f6 >= cfg.satLimit || s.f7 >= cfg.satLimit || s.f8 >= cfg.satLimit ||
    s.clear >= cfg.satLimit || s.nir >= cfg.satLimit
  );
}

void setup() {
  Serial.begin(115200);
  delay(1000);

  updateOnboardLED(0, 0, 0);

  Wire.begin(I2C1_SDA, I2C1_SCL);
  Wire.setTimeOut(50);

  Wire1.begin(I2C2_SDA, I2C2_SCL);
  Wire1.setTimeOut(50);

  // ตั้งค่าเริ่มต้นสำหรับกล่องทึบแสง: Gain 512X, Integration ~200ms
  applySensorConfig(cfg.gain, cfg.intMs);

  for (int i = 0; i < 2; i++) {
    if (sensorList[i]->begin(AS7341_I2CADDR_DEFAULT, wireList[i])) {
      sensors[i].connected = true;
      applySensorConfigTo(i);
      Serial.printf("พบเซนเซอร์ AS7341 #%d (SDA:%d, SCL:%d) พร้อมใช้งาน\n", i + 1, SENSOR_PINS[i][0], SENSOR_PINS[i][1]);
    } else {
      sensors[i].connected = false;
      Serial.printf("ยังไม่พบเซนเซอร์ AS7341 #%d (SDA:%d, SCL:%d) — จะรอเชื่อมต่ออัตโนมัติ\n", i + 1, SENSOR_PINS[i][0], SENSOR_PINS[i][1]);
    }
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);

  for (int i = 0; i < WIFI_COUNT; i++) {
    startWifiAttempt(i);
    while (WiFi.status() != WL_CONNECTED && (millis() - wifiAttemptStart < WIFI_TIMEOUT_MS)) {
      delay(500);
      Serial.print(".");
    }
    if (WiFi.status() == WL_CONNECTED) {
      wasWifiConnected = true;
      wifiConnecting = false;
      printWifiInfo();
      break;
    }
    Serial.println("\nเชื่อมต่อไม่สำเร็จ กำลังลองตัวถัดไป...");
  }

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("ยังไม่สามารถเชื่อมต่อ Wi-Fi ได้ทั้งหมด (จะลองเชื่อมต่อใหม่อัตโนมัติในเบื้องหลัง)");
    wifiConnecting = false;
  }

  server.on("/", HTTP_GET, handleRoot);
  server.on("/api/data", HTTP_GET, handleApiData);
  server.on("/api/config", HTTP_GET, handleApiConfig);
  server.on("/api/led", HTTP_GET, handleApiLed);
  server.begin();
}

void loop() {
  handleWifiFallback();
  server.handleClient();

  // AS7341 อ่าน 2 รอบ SMUX ต่อตัว จึงเว้นจังหวะอย่างน้อย 200ms หรือตามเวลา Integration
  unsigned long readInterval = max(200UL, (unsigned long)(cfg.intMs * 2 + 30));

  if (millis() - lastReadTime >= readInterval) {
    lastReadTime = millis();
    lastTimestamp = millis();

    readSingleSensor(0);
    // คั่น handleClient() ระหว่างเซนเซอร์ตัวที่ 1 และ 2 เพื่อให้ Web/API ตอบสนองได้ลื่นไหลแม้ตั้ง intMs สูง
    server.handleClient();
    readSingleSensor(1);

    if (led.mode == "auto") {
      if (sensors[0].connected) updateOnboardLED((uint8_t)sensors[0].red, (uint8_t)sensors[0].green, (uint8_t)sensors[0].blue);
      else updateOnboardLED(0, 0, 0);
    } else if (led.mode == "auto2") {
      if (sensors[1].connected) updateOnboardLED((uint8_t)sensors[1].red, (uint8_t)sensors[1].green, (uint8_t)sensors[1].blue);
      else updateOnboardLED(0, 0, 0);
    }
  }
}
