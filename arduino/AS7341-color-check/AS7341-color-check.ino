#include <WiFi.h>
#include <WebServer.h>
#include <Wire.h>
#include <Adafruit_AS7341.h>
#include <ESP32Ping.h>
#include <ESPmDNS.h>
#include "web_page.h"

#define MDNS_HOSTNAME "as7341"  // เข้าใช้งานผ่าน http://as7341.local

#define I2C1_SDA 4
#define I2C1_SCL 5
#define I2C2_SDA 6
#define I2C2_SCL 7
#define RGB_LED_PIN 48

#ifndef AS7341_I2CADDR_DEFAULT
#define AS7341_I2CADDR_DEFAULT 0x39
#endif

#define MAX_CANDIDATE_IPS 6
#define MAX_BAD_BSSIDS 6
#define DHCP_RETRY_PER_AP 3

// ================= โครงสร้างการตั้งค่า Wi-Fi =================
struct WifiProfile {
  const char* ssid;
  const char* pass;
  bool useStaticIP;
  bool enforceExpectedSubnet;  // บังคับตรวจว่า DHCP ต้องจ่ายตรงวงกับ expectedGateway เท่านั้น
  IPAddress candidateIPs[MAX_CANDIDATE_IPS];
  IPAddress expectedGateway;  // ใช้ตรวจจับกรณีโดนแจก IP ผิดวง เช่น 192.168.1.xx
  IPAddress subnet;
  IPAddress dns1;
  IPAddress dns2;
};

WifiProfile WIFI_LIST[] = {
  { "A",
    "''''''''",
    true,  // Hotspot บน Windows ใช้ Static IP ได้เสถียร 100%
    true,
    { IPAddress(192, 168, 137, 201), IPAddress(192, 168, 137, 202), IPAddress(192, 168, 137, 203), IPAddress(192, 168, 137, 204), IPAddress(192, 168, 137, 205), IPAddress(192, 168, 137, 206) },
    IPAddress(192, 168, 137, 1),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) },

  { "AMD Takaya Office 2.4G",
    "Takaya2026@",
    false,  // รับ DHCP แต่บังคับกรองเฉพาะวง 10.87.1.x เท่านั้น (ป้องกันหลุดไป 192.168.1.xx)
    true,
    { IPAddress(10, 87, 1, 201), IPAddress(10, 87, 1, 202), IPAddress(10, 87, 1, 203), IPAddress(10, 87, 1, 204), IPAddress(10, 87, 1, 205), IPAddress(10, 87, 1, 206) },
    IPAddress(10, 87, 1, 200),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) },

  { "Handwork_2.4G",
    "takaya2022",
    false,  // รับ DHCP แต่บังคับกรองเฉพาะวง 10.87.1.x เท่านั้น
    true,
    { IPAddress(10, 87, 1, 201), IPAddress(10, 87, 1, 202), IPAddress(10, 87, 1, 203), IPAddress(10, 87, 1, 204), IPAddress(10, 87, 1, 205), IPAddress(10, 87, 1, 206) },
    IPAddress(10, 87, 1, 200),
    IPAddress(255, 255, 255, 0),
    IPAddress(8, 8, 8, 8),
    IPAddress(1, 1, 1, 1) }
};

const int WIFI_COUNT = sizeof(WIFI_LIST) / sizeof(WIFI_LIST[0]);
const unsigned long WIFI_TIMEOUT_MS = 10000;
const unsigned long SUBNET_CHECK_INTERVAL_MS = 5000;
const unsigned long BAD_BSSID_EXPIRE_MS = 300000;  // ปลดแบน BSSID ทุก 5 นาทีเผื่อเราเตอร์กลับมาปกติ

struct BadBssidEntry {
  bool active = false;
  uint8_t bssid[6] = { 0 };
  unsigned long addedMs = 0;
};

BadBssidEntry badBssids[MAX_BAD_BSSIDS];

struct ScanCandidate {
  int profileIdx = 0;
  int32_t channel = 0;
  uint8_t bssid[6] = { 0 };
  bool hasBssid = false;
  int rssi = -999;
};

int currentWifiIdx = 0;
ScanCandidate currentTarget;
int dhcpWrongSubnetCount = 0;
bool wifiConnecting = false;
bool wasWifiConnected = false;
bool mdnsActive = false;
unsigned long wifiAttemptStart = 0;
unsigned long lastSubnetWatchdogMs = 0;
// =========================================================

Adafruit_AS7341 as7341_1;
Adafruit_AS7341 as7341_2;

Adafruit_AS7341* sensorList[2] = { &as7341_1, &as7341_2 };
TwoWire* wireList[2] = { &Wire, &Wire1 };
const int SENSOR_PINS[2][2] = { { I2C1_SDA, I2C1_SCL }, { I2C2_SDA, I2C2_SCL } };

WebServer server(80);

struct SensorConfig {
  float gain = 512.0f;  // 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512
  int intMs = 200;      // Preset: 10, 29, 50, 100, 200, 500 ms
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
  if (g >= 64.0f) return AS7341_GAIN_64X;
  if (g >= 32.0f) return AS7341_GAIN_32X;
  if (g >= 16.0f) return AS7341_GAIN_16X;
  if (g >= 8.0f) return AS7341_GAIN_8X;
  if (g >= 4.0f) return AS7341_GAIN_4X;
  if (g >= 2.0f) return AS7341_GAIN_2X;
  if (g >= 1.0f) return AS7341_GAIN_1X;
  return AS7341_GAIN_0_5X;
}

float normalizeGainValue(float g) {
  if (g >= 512.0f) return 512.0f;
  if (g >= 256.0f) return 256.0f;
  if (g >= 128.0f) return 128.0f;
  if (g >= 64.0f) return 64.0f;
  if (g >= 32.0f) return 32.0f;
  if (g >= 16.0f) return 16.0f;
  if (g >= 8.0f) return 8.0f;
  if (g >= 4.0f) return 4.0f;
  if (g >= 2.0f) return 2.0f;
  if (g >= 1.0f) return 1.0f;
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

  if (intMsVal >= 400) {
    cfg.intMs = 500;
    cfg.atime = 179;
    cfg.astep = 999;
  } else if (intMsVal >= 180) {
    cfg.intMs = 200;
    cfg.atime = 71;
    cfg.astep = 999;
  } else if (intMsVal >= 80) {
    cfg.intMs = 100;
    cfg.atime = 35;
    cfg.astep = 999;
  } else if (intMsVal >= 40) {
    cfg.intMs = 50;
    cfg.atime = 29;
    cfg.astep = 599;
  } else if (intMsVal >= 20) {
    cfg.intMs = 29;
    cfg.atime = 29;
    cfg.astep = 347;
  } else {
    cfg.intMs = 10;
    cfg.atime = 9;
    cfg.astep = 359;
  }

  uint32_t maxCounts = (uint32_t)(cfg.atime + 1) * (uint32_t)(cfg.astep + 1);
  if (maxCounts > 65535) maxCounts = 65535;
  cfg.satLimit = (uint16_t)(maxCounts * 98 / 100);

  for (int i = 0; i < 2; i++) {
    applySensorConfigTo(i);
  }
  lastReadTime = millis();
}

// ================= ฟังก์ชันตรวจจับ BSSID แปลกปลอม & Subnet Guard =================
String formatBssid(const uint8_t* b) {
  if (!b) return "-";
  char buf[18];
  snprintf(buf, sizeof(buf), "%02X:%02X:%02X:%02X:%02X:%02X", b[0], b[1], b[2], b[3], b[4], b[5]);
  return String(buf);
}

bool isBssidBlacklisted(const uint8_t* bssid) {
  if (!bssid) return false;
  unsigned long now = millis();
  for (int i = 0; i < MAX_BAD_BSSIDS; i++) {
    if (badBssids[i].active) {
      if (now - badBssids[i].addedMs >= BAD_BSSID_EXPIRE_MS) {
        badBssids[i].active = false;
        continue;
      }
      if (memcmp(badBssids[i].bssid, bssid, 6) == 0) return true;
    }
  }
  return false;
}

void addBssidToBlacklist(const uint8_t* bssid) {
  if (!bssid) return;
  for (int i = 0; i < MAX_BAD_BSSIDS; i++) {
    if (badBssids[i].active && memcmp(badBssids[i].bssid, bssid, 6) == 0) {
      badBssids[i].addedMs = millis();
      return;
    }
  }
  for (int i = 0; i < MAX_BAD_BSSIDS; i++) {
    if (!badBssids[i].active) {
      badBssids[i].active = true;
      memcpy(badBssids[i].bssid, bssid, 6);
      badBssids[i].addedMs = millis();
      Serial.printf("🚫 บล็อก AP (BSSID: %s) ชั่วคราว 5 นาที เนื่องจากแจก IP ผิดวง!\n", formatBssid(bssid).c_str());
      return;
    }
  }
}

void clearAllBlacklistedBssids() {
  for (int i = 0; i < MAX_BAD_BSSIDS; i++) badBssids[i].active = false;
}

bool isCurrentIpInExpectedSubnet(int profileIdx) {
  WifiProfile& p = WIFI_LIST[profileIdx];
  IPAddress ip = WiFi.localIP();
  if (ip == IPAddress(0, 0, 0, 0)) return false;

  if (!p.enforceExpectedSubnet) return true;

  for (int b = 0; b < 4; b++) {
    if ((ip[b] & p.subnet[b]) != (p.expectedGateway[b] & p.subnet[b])) {
      return false;
    }
  }
  return true;
}

void startMDNSService() {
  MDNS.end();
  if (MDNS.begin(MDNS_HOSTNAME)) {
    MDNS.addService("http", "tcp", 80);
    mdnsActive = true;
    Serial.printf("🌐 เริ่มต้น mDNS สำเร็จ: http://%s.local\n", MDNS_HOSTNAME);
  } else {
    mdnsActive = false;
    Serial.println("⚠️ เริ่มต้น mDNS ไม่สำเร็จ");
  }
}

void printWifiInfo() {
  Serial.println("\n--- ข้อมูลเครือข่ายปัจจุบัน ---");
  Serial.print("SSID:        ");
  Serial.print(WiFi.SSID());
  Serial.printf(" (RSSI: %d dBm)\n", WiFi.RSSI());
  Serial.print("AP BSSID:    ");
  Serial.println(WiFi.BSSIDstr());
  Serial.print("MAC Address: ");
  Serial.println(WiFi.macAddress());
  Serial.print("IP Address:  ");
  Serial.println(WiFi.localIP());
  Serial.print("Gateway:     ");
  Serial.println(WiFi.gatewayIP());
  Serial.print("Subnet:      ");
  Serial.println(WiFi.subnetMask());
  Serial.print("Web App (IP):   http://");
  Serial.println(WiFi.localIP());
  if (mdnsActive) {
    Serial.printf("Web App (mDNS): http://%s.local\n", MDNS_HOSTNAME);
    Serial.printf("API (mDNS):     http://%s.local/api/data\n", MDNS_HOSTNAME);
  }
  Serial.print("API (IP):       http://");
  Serial.print(WiFi.localIP());
  Serial.println("/api/data");
  Serial.println("--------------------------------");
}

// สแกนหา AP (รวมถึงระบุ BSSID) ที่มีสัญญาณแรงที่สุดและไม่อยู่ใน Blacklist
ScanCandidate scanBestWifiCandidate(bool allowClearBlacklist = true) {
  ScanCandidate best;
  best.profileIdx = 0;
  best.hasBssid = false;
  best.rssi = -999;

  Serial.println("\n📡 กำลังสแกนหาสัญญาณ Wi-Fi ที่ดีที่สุด...");
  int n = WiFi.scanNetworks();
  if (n <= 0) {
    Serial.println("⚠️ ไม่พบสัญญาณ Wi-Fi จากการสแกน");
    return best;
  }

  bool skippedBlacklisted = false;

  for (int i = 0; i < n; ++i) {
    String foundSSID = WiFi.SSID(i);
    int foundRSSI = WiFi.RSSI(i);
    uint8_t* foundBSSID = WiFi.BSSID(i);
    int32_t foundCh = WiFi.channel(i);

    for (int j = 0; j < WIFI_COUNT; j++) {
      if (foundSSID == WIFI_LIST[j].ssid) {
        bool blocked = isBssidBlacklisted(foundBSSID);
        Serial.printf("  - พบ [%s] BSSID:%s Ch:%d สัญญาณ:%d dBm %s\n",
                      foundSSID.c_str(), formatBssid(foundBSSID).c_str(), foundCh, foundRSSI,
                      blocked ? "[ถูกข้ามชั่วคราว]" : "");
        if (blocked) {
          skippedBlacklisted = true;
          continue;
        }
        if (foundRSSI > best.rssi) {
          best.profileIdx = j;
          best.channel = foundCh;
          memcpy(best.bssid, foundBSSID, 6);
          best.hasBssid = true;
          best.rssi = foundRSSI;
        }
      }
    }
  }

  WiFi.scanDelete();

  // หากทุก AP ติด Blacklist หมด ให้ล้าง Blacklist แล้วสแกนใหม่อีกรอบเพื่อไม่ให้ค้างถาวร
  if (!best.hasBssid && skippedBlacklisted && allowClearBlacklist) {
    Serial.println("🔄 ทุก AP ถูกบล็อกชั่วคราว ทำการรีเซ็ตรายการบล็อกเพื่อลองใหม่...");
    clearAllBlacklistedBssids();
    return scanBestWifiCandidate(false);
  }

  if (best.hasBssid) {
    Serial.printf("🎯 เลือกเกาะ: %s [BSSID: %s] (%d dBm)\n",
                  WIFI_LIST[best.profileIdx].ssid, formatBssid(best.bssid).c_str(), best.rssi);
  } else {
    Serial.println("⚠️ ไม่พบชื่อ Wi-Fi ที่ตรงกับรายการที่ตั้งไว้ จะลองจากรายการแรก");
  }
  return best;
}

bool isIpInUse(IPAddress ipToCheck) {
  Serial.print("  [Ping Test] กำลังตรวจเช็ค IP: ");
  Serial.print(ipToCheck);
  Serial.print(" ... ");

  if (WiFi.localIP() == ipToCheck) {
    Serial.println("✅ ได้รับ IP นี้จาก DHCP พอดี (ใช้งานได้)");
    return false;
  }

  bool success = Ping.ping(ipToCheck, 2);
  if (success) {
    Serial.println("❌ ชนกับเครื่องอื่นในเครือข่าย! (มีเครื่องตอบกลับ)");
    return true;
  } else {
    Serial.println("✅ ว่างอยู่ (ไม่มีการตอบสนอง)");
    return false;
  }
}

// ตรวจสอบความถูกต้องของวงแลน (ป้องกัน Rogue DHCP 192.168.1.xx) และตั้งค่า Static IP หากเปิดใช้
bool resolveAndValidateIP(int profileIdx) {
  WifiProfile& p = WIFI_LIST[profileIdx];

  IPAddress dhcpIP = WiFi.localIP();
  IPAddress dhcpGW = WiFi.gatewayIP();
  IPAddress dhcpSN = WiFi.subnetMask();

  Serial.println("\n📋 [DHCP Info] ค่าที่ได้รับจริงจากเราเตอร์:");
  Serial.print("  - DHCP IP:      ");
  Serial.println(dhcpIP);
  Serial.print("  - DHCP Gateway: ");
  Serial.println(dhcpGW);
  Serial.print("  - DHCP Subnet:  ");
  Serial.println(dhcpSN);

  // 1) ตรวจสอบว่าโดนแจก IP ผิดวง (เช่น 192.168.1.xx แทนที่จะเป็น 10.87.1.x) หรือไม่!
  if (!isCurrentIpInExpectedSubnet(profileIdx)) {
    Serial.printf("❌ ตรวจพบ IP ผิดวง! ได้รับ %s (ต้องการวงของ Gateway %s)\n",
                  dhcpIP.toString().c_str(), p.expectedGateway.toString().c_str());

    // ลองขอ DHCP ใหม่กับ AP เดิมก่อน เผื่อเป็นจังหวะ Rogue DHCP ตอบตัดหน้าเราเตอร์หลัก
    for (int retry = 1; retry <= DHCP_RETRY_PER_AP; retry++) {
      Serial.printf("🔄 ขอรับ IP ใหม่รอบที่ %d/%d เพื่อรอรับจากเราเตอร์หลัก (%s)...\n",
                    retry, DHCP_RETRY_PER_AP, p.expectedGateway.toString().c_str());
      WiFi.disconnect(false);
      delay(300 + (esp_random() % 600));  // สุ่มหน่วงเวลาไม่ให้ชนจังหวะ Rogue DHCP เดิม
      WiFi.config(IPAddress(0, 0, 0, 0), IPAddress(0, 0, 0, 0), IPAddress(0, 0, 0, 0));
      WiFi.setHostname(MDNS_HOSTNAME);

      if (currentTarget.hasBssid && currentTarget.profileIdx == profileIdx) {
        WiFi.begin(p.ssid, p.pass, currentTarget.channel, currentTarget.bssid);
      } else {
        WiFi.begin(p.ssid, p.pass);
      }

      unsigned long tWait = millis();
      while (WiFi.status() != WL_CONNECTED && (millis() - tWait < WIFI_TIMEOUT_MS)) {
        delay(300);
        Serial.print(".");
      }
      Serial.println();

      if (WiFi.status() == WL_CONNECTED && isCurrentIpInExpectedSubnet(profileIdx)) {
        Serial.print("✅ ได้รับ IP ถูกวงแล้ว: ");
        Serial.println(WiFi.localIP());
        break;
      }
    }

    // ถ้าลองซ้ำครบแล้วยังได้ 192.168.1.xx แสดงว่า AP ต้นทางตัวนี้แจกผิดวงถาวร -> บล็อก BSSID นี้แล้วย้ายตัว!
    if (WiFi.status() != WL_CONNECTED || !isCurrentIpInExpectedSubnet(profileIdx)) {
      if (WiFi.status() == WL_CONNECTED) {
        addBssidToBlacklist(WiFi.BSSID());
      } else if (currentTarget.hasBssid) {
        addBssidToBlacklist(currentTarget.bssid);
      }
      WiFi.disconnect(false);
      return false;
    }
  }

  // 2) หากไม่ได้เปิด Static IP (เช่น วงออฟฟิศ) ถือว่าผ่านเงื่อนไขวงแลนถูกต้องพร้อมใช้งานทันที
  if (!p.useStaticIP) {
    return true;
  }

  // 3) กรณีเปิด Static IP (เช่น Hotspot "A")
  Serial.println("🔍 เริ่มกระบวนการตรวจสอบ IP ชนในวงแลน...");
  IPAddress safeIP;
  bool found = false;

  for (int i = 0; i < MAX_CANDIDATE_IPS; i++) {
    IPAddress candIP = p.candidateIPs[i];
    if (candIP == IPAddress(0, 0, 0, 0)) continue;
    if (!isIpInUse(candIP)) {
      safeIP = candIP;
      found = true;
      break;
    }
  }

  if (found && WiFi.localIP() != safeIP) {
    IPAddress useGW = (WiFi.gatewayIP() != IPAddress(0, 0, 0, 0)) ? WiFi.gatewayIP() : p.expectedGateway;
    IPAddress useSN = (WiFi.subnetMask() != IPAddress(0, 0, 0, 0)) ? WiFi.subnetMask() : p.subnet;

    Serial.print("🎯 กำลังเชื่อมต่อใหม่ด้วย Static IP ที่ปลอดภัย: ");
    Serial.println(safeIP);

    WiFi.disconnect(false);
    delay(200);
    WiFi.config(safeIP, useGW, useSN, p.dns1, p.dns2);
    WiFi.setHostname(MDNS_HOSTNAME);
    WiFi.begin(p.ssid, p.pass);

    unsigned long t0 = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - t0 < WIFI_TIMEOUT_MS)) {
      delay(300);
      Serial.print(".");
    }
    Serial.println();
  }

  return (WiFi.status() == WL_CONNECTED);
}

void startWifiCandidateAttempt(const ScanCandidate& cand) {
  currentTarget = cand;
  currentWifiIdx = cand.profileIdx;
  WifiProfile& p = WIFI_LIST[currentWifiIdx];

  WiFi.disconnect(false);
  delay(100);

  WiFi.config(IPAddress(0, 0, 0, 0), IPAddress(0, 0, 0, 0), IPAddress(0, 0, 0, 0));
  WiFi.setHostname(MDNS_HOSTNAME);

  if (cand.hasBssid) {
    Serial.printf("กำลังลองเชื่อมต่อ Wi-Fi: %s [BSSID: %s]\n", p.ssid, formatBssid(cand.bssid).c_str());
    WiFi.begin(p.ssid, p.pass, cand.channel, cand.bssid);
  } else {
    Serial.printf("กำลังลองเชื่อมต่อ Wi-Fi: %s\n", p.ssid);
    WiFi.begin(p.ssid, p.pass);
  }

  wifiConnecting = true;
  wifiAttemptStart = millis();
}

void handleWifiFallback() {
  if (WiFi.status() == WL_CONNECTED) {
    if (!wasWifiConnected) {
      wifiConnecting = false;
      if (resolveAndValidateIP(currentWifiIdx)) {
        wasWifiConnected = true;
        lastSubnetWatchdogMs = millis();
        startMDNSService();
        printWifiInfo();
      } else {
        // ได้ IP ผิดวง (192.168.1.xx) ระบบบล็อก BSSID นั้นแล้ว -> สแกนหาตัวถัดไปทันที
        ScanCandidate nextBest = scanBestWifiCandidate();
        startWifiCandidateAttempt(nextBest);
      }
      return;
    }

    // Watchdog เฝ้าระวังระหว่างทำงาน: หากต่ออายุ DHCP แล้วเผลอถูกสลับเป็น 192.168.1.xx ให้ดีดออกและขอใหม่ทันที!
    if (millis() - lastSubnetWatchdogMs >= SUBNET_CHECK_INTERVAL_MS) {
      lastSubnetWatchdogMs = millis();
      if (!isCurrentIpInExpectedSubnet(currentWifiIdx)) {
        Serial.printf("⚠️ [Watchdog] ตรวจพบ IP เปลี่ยนไปอยู่วงแปลกปลอม (%s)! กำลังกู้คืนกลับสู่วงหลัก...\n",
                      WiFi.localIP().toString().c_str());
        wasWifiConnected = false;
        mdnsActive = false;
        MDNS.end();
        if (!resolveAndValidateIP(currentWifiIdx)) {
          ScanCandidate nextBest = scanBestWifiCandidate();
          startWifiCandidateAttempt(nextBest);
        } else {
          wasWifiConnected = true;
          startMDNSService();
          printWifiInfo();
        }
      }
    }
    return;
  }

  if (wasWifiConnected) {
    wasWifiConnected = false;
    mdnsActive = false;
    MDNS.end();
    Serial.println("Wi-Fi หลุดการเชื่อมต่อ! กำลังสแกนหาเครือข่ายที่สัญญาณดีที่สุดใหม่...");
    ScanCandidate best = scanBestWifiCandidate();
    startWifiCandidateAttempt(best);
    return;
  }

  if (!wifiConnecting || (millis() - wifiAttemptStart >= WIFI_TIMEOUT_MS)) {
    if (wifiConnecting) {
      // หากเชื่อมต่อตัวเดิมไม่ติด ให้ลองวนโปรไฟล์ถัดไป
      ScanCandidate fallbackCand;
      fallbackCand.profileIdx = (currentWifiIdx + 1) % WIFI_COUNT;
      fallbackCand.hasBssid = false;
      startWifiCandidateAttempt(fallbackCand);
    } else {
      ScanCandidate best = scanBestWifiCandidate();
      startWifiCandidateAttempt(best);
    }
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
  json += "\"wifi\":{\"ssid\":\"" + WiFi.SSID()
          + "\",\"bssid\":\"" + WiFi.BSSIDstr()
          + "\",\"ip\":\"" + WiFi.localIP().toString()
          + "\",\"gateway\":\"" + WiFi.gatewayIP().toString()
          + "\",\"mac\":\"" + WiFi.macAddress()
          + "\",\"mdns\":\"http://" + String(MDNS_HOSTNAME) + ".local\""
          + ",\"rssi\":" + String(WiFi.RSSI()) + "},";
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
  s.f1 = readings[AS7341_CHANNEL_415nm_F1];
  s.f2 = readings[AS7341_CHANNEL_445nm_F2];
  s.f3 = readings[AS7341_CHANNEL_480nm_F3];
  s.f4 = readings[AS7341_CHANNEL_515nm_F4];
  s.f5 = readings[AS7341_CHANNEL_555nm_F5];
  s.f6 = readings[AS7341_CHANNEL_590nm_F6];
  s.f7 = readings[AS7341_CHANNEL_630nm_F7];
  s.f8 = readings[AS7341_CHANNEL_680nm_F8];
  s.clear = readings[AS7341_CHANNEL_CLEAR];
  s.nir = readings[AS7341_CHANNEL_NIR];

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
    uint32_t maxBand = max(rBand, max(gBand, bBand));
    float brightnessFactor = constrain((float)s.clear / 120.0f, 0.15f, 1.0f);
    if (maxBand > 0) {
      s.red = constrain(((float)rBand / (float)maxBand) * 255.0f * brightnessFactor, 0.0f, 255.0f);
      s.green = constrain(((float)gBand / (float)maxBand) * 255.0f * brightnessFactor, 0.0f, 255.0f);
      s.blue = constrain(((float)bBand / (float)maxBand) * 255.0f * brightnessFactor, 0.0f, 255.0f);
    }
  }

  s.saturated = (s.f1 >= cfg.satLimit || s.f2 >= cfg.satLimit || s.f3 >= cfg.satLimit || s.f4 >= cfg.satLimit || s.f5 >= cfg.satLimit || s.f6 >= cfg.satLimit || s.f7 >= cfg.satLimit || s.f8 >= cfg.satLimit || s.clear >= cfg.satLimit || s.nir >= cfg.satLimit);
}

void setup() {
  Serial.begin(115200);
  delay(1000);

  updateOnboardLED(0, 0, 0);

  Wire.begin(I2C1_SDA, I2C1_SCL);
  Wire.setTimeOut(50);
  Wire1.begin(I2C2_SDA, I2C2_SCL);
  Wire1.setTimeOut(50);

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
  WiFi.setSleep(false);
  WiFi.setAutoReconnect(false);
  WiFi.setHostname(MDNS_HOSTNAME);

  Serial.print("📌 ESP32 MAC Address: ");
  Serial.println(WiFi.macAddress());

  for (int attempt = 0; attempt < WIFI_COUNT + 2; attempt++) {
    ScanCandidate best = scanBestWifiCandidate();
    startWifiCandidateAttempt(best);

    while (WiFi.status() != WL_CONNECTED && (millis() - wifiAttemptStart < WIFI_TIMEOUT_MS)) {
      delay(500);
      Serial.print(".");
    }

    if (WiFi.status() == WL_CONNECTED) {
      wifiConnecting = false;
      if (resolveAndValidateIP(currentWifiIdx)) {
        wasWifiConnected = true;
        lastSubnetWatchdogMs = millis();
        startMDNSService();
        printWifiInfo();
        break;
      }
    }
    Serial.println("\nเชื่อมต่อไม่สำเร็จหรือได้ IP ผิดวง กำลังสแกนหาตัวถัดไป...");
  }

  if (!wasWifiConnected) {
    Serial.println("ยังไม่สามารถเชื่อมต่อ Wi-Fi ในวงแลนที่ถูกต้องได้ (จะค้นหาใหม่อัตโนมัติในเบื้องหลัง)");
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

  unsigned long readInterval = max(200UL, (unsigned long)(cfg.intMs * 2 + 30));

  if (millis() - lastReadTime >= readInterval) {
    lastReadTime = millis();
    lastTimestamp = millis();

    readSingleSensor(0);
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
