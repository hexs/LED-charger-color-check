import requests
from concurrent.futures import ThreadPoolExecutor

TARGET_MAC = "CC:68:C7:97:CB:30"

def check_host(ip: str):
    try:
        r = requests.get(f"http://{ip}/api/data", timeout=0.35)
        if r.status_code == 200:
            data = r.json()
            if data.get("wifi", {}).get("mac", "").upper() == TARGET_MAC:
                return ip
    except Exception:
        pass
    return None

def find_esp32_ip(subnet_prefix: str = "10.87.1") -> str | None:
    ips = [f"{subnet_prefix}.{i}" for i in range(1, 255)]
    with ThreadPoolExecutor(max_workers=64) as executor:
        for result in executor.map(check_host, ips):
            if result:
                return result
    return None

if __name__ == "__main__":
    esp_ip = find_esp32_ip("10.87.1")
    print("พบ ESP32 ที่ IP:", esp_ip)
