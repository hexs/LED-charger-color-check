# MAIN_WEB_AND_CLI_LAUNCHER_V1
import argparse
import time

import requests
from hexss.pyconfig import Config

from model_core import (
    CHANNEL_KEYS,
    EXPECTED_FEATURES,
    DualPerSensorSVM,
    check_sample_sanity,
    raw2lux,
)

BASE_URL = "http://10.87.1.90"
API_URL = f"{BASE_URL}/api/data"
CONFIG_URL = f"{BASE_URL}/api/config"
TARGET_GAIN = 512
TARGET_INT_MS = 200


def run_cli_mode() -> None:
    # โหมด Terminal แบบดั้งเดิม (เรียกผ่าน python main.py --cli เท่านั้น เพื่อป้องกัน Global Hotkey กวนตอนทำงานอื่น)
    from hexss import keyboard

    clf = None
    history_stack = []

    c = Config()
    if c.blue5 is None:
        c.blue5 = []
    if c.white5 is None:
        c.white5 = []
    if c.white2 is None:
        c.white2 = []
    if c.mix is None:
        c.mix = []

    def sync_esp32_config():
        try:
            r = requests.get(
                CONFIG_URL,
                params={"gain": TARGET_GAIN, "int_ms": TARGET_INT_MS},
                timeout=2,
            )
            if r.ok:
                print(f"[ESP32] ตั้งค่าเริ่มต้นสำเร็จ: Gain={TARGET_GAIN}X, Integration={TARGET_INT_MS}ms")
        except Exception:
            print("[ESP32] ยังไม่สามารถซิงค์ /api/config ได้ (จะอ่านค่าจาก /api/data เมื่อเชื่อมต่อสำเร็จ)")

    def req():
        while True:
            try:
                d = requests.get(API_URL, timeout=2.5).json()
                s1 = d["sensors"][0]["raw"]
                s2 = d["sensors"][1]["raw"]
                return tuple(int(s1[k]) for k in CHANNEL_KEYS) + tuple(int(s2[k]) for k in CHANNEL_KEYS)
            except Exception:
                print("req error, try again")
                time.sleep(0.3)

    def fit():
        nonlocal clf
        X, Y = [], []
        for cls_name, samples in (
            ("blue5", c.blue5),
            ("white5", c.white5),
            ("white2", c.white2),
            ("mix", c.mix),
        ):
            for row in samples or []:
                if len(row) == EXPECTED_FEATURES:
                    X.append(row)
                    Y.append(cls_name)

        pure_count = sum(1 for y in Y if y in ("blue5", "white5", "white2"))
        if pure_count == 0:
            clf = None
            return False

        clf = DualPerSensorSVM(C=3.0, random_state=42)
        clf.fit(X, Y)
        counts_str = ", ".join(
            f"{k}:{len(getattr(c, k) or [])}" for k in ("blue5", "white5", "white2", "mix")
        )
        print()
        print(f"[FIT OK] Dual RBF-SVM พร้อมใช้งาน ({counts_str})")
        return True

    def predict_live():
        nonlocal clf
        sample = req()
        s1_clr, s2_clr = sample[8], sample[18]
        s1_lx = raw2lux(sample[:10])
        s2_lx = raw2lux(sample[10:])
        if clf is None:
            if not fit():
                return None, 0.0, f"S1={s1_lx:.2f}lx(C={s1_clr}) S2={s2_lx:.2f}lx(C={s2_clr})"

        info = clf.inspect_rows([sample])[0]
        label = info["label"]
        conf = info["conf"] * 100.0
        detail = (
            f"S1:{info['s1_label']}({info['s1_conf']*100:3.0f}%,{info['s1_lux']:.2f}lx,C={s1_clr}) "
            f"S2:{info['s2_label']}({info['s2_conf']*100:3.0f}%,{info['s2_lux']:.2f}lx,C={s2_clr})"
        )
        return label, conf, detail

    def record_sample(cls_name, target_list):
        sample = req()
        warns = check_sample_sanity(sample, cls_name)
        target_list.append(sample)
        setattr(c, cls_name, list(target_list))
        if hasattr(c, "save"):
            c.save()
        history_stack.append(cls_name)
        s1_lx = raw2lux(sample[:10])
        s2_lx = raw2lux(sample[10:])
        print()
        print(
            f"[+RECORD] {cls_name}: รวม {len(target_list)} ตัวอย่าง "
            f"(S1={s1_lx:.2f}lx/C={sample[8]}, S2={s2_lx:.2f}lx/C={sample[18]})"
        )
        for w in warns:
            print(f"  [คำเตือน!] {w} (กด Z เพื่อยกเลิกแถวนี้ได้ทันที)")
        fit()

    def undo_last_sample():
        if not history_stack:
            print()
            print("[UNDO] ไม่มีประวัติการกดบันทึกในรอบนี้ให้ยกเลิก")
            return
        last_cls = history_stack.pop()
        target_list = getattr(c, last_cls, None)
        if target_list and len(target_list) > 0:
            removed = target_list.pop()
            setattr(c, last_cls, list(target_list))
            if hasattr(c, "save"):
                c.save()
            print()
            print(
                f"[-UNDO] ลบตัวอย่างล่าสุดของ '{last_cls}' ออกแล้ว "
                f"(คงเหลือ {len(target_list)} ตัวอย่าง | S1_C={removed[8]}, S2_C={removed[18]})"
            )
            fit()

    def on_press(key):
        if key.name == "B":
            record_sample("blue5", c.blue5)
        elif key.name == "W":
            record_sample("white5", c.white5)
        elif key.name == "D":
            record_sample("white2", c.white2)
        elif key.name == "M":
            record_sample("mix", c.mix)
        elif key.name == "Z":
            undo_last_sample()

    sync_esp32_config()
    l = keyboard.Listener(on_press=on_press)
    l.start()
    print("Dual AS7341 CLI Mode — กด [B]=blue5, [W]=white5, [D]=white2, [M]=mix, [Z]=Undo ล่าสุด")

    cr = chr(13)
    while True:
        try:
            label, conf, detail = predict_live()
            if label is None:
                print(f"รอเก็บตัวอย่างเริ่มต้น (กด B / W / D) | {detail}              " + cr, end="", flush=True)
            else:
                print(f"{label:<7} ({conf:5.1f}%) | {detail:<48}" + cr, end="", flush=True)
        except Exception:
            pass
        time.sleep(0.2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Dual AS7341 USB-C LED Color Check Launcher")
    parser.add_argument("--cli", action="store_true", help="รันในโหมด Terminal ดั้งเดิมแทนหน้าเว็บ Flask UI")
    parser.add_argument("--host", default="127.0.0.1", help="Host สำหรับ Flask Web UI (ค่าเริ่มต้น: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="Port สำหรับ Flask Web UI (ค่าเริ่มต้น: 5000)")
    parser.add_argument("--no-browser", action="store_true", help="ไม่ต้องเปิดหน้าเว็บอัตโนมัติเมื่อเริ่มรัน")
    args = parser.parse_args()

    if args.cli:
        run_cli_mode()
    else:
        from web_app import start_web_server
        start_web_server(host=args.host, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
