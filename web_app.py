# WEB_APP_PHASE3_V1
import csv
from datetime import datetime
import io
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from hexss.pyconfig import Config
import requests

from model_core import (
    ALL_CLASSES,
    CHANNEL_KEYS,
    EXPECTED_FEATURES,
    PURE_CLASSES,
    DualPerSensorSVM,
    check_sample_sanity,
    extract_single_sensor_features,
    raw2lux,
)

ROOT_DIR = Path(__file__).resolve().parent
REPORTS_DIR = ROOT_DIR / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

ESP_BASE_URL = "http://10.87.1.90"
ESP_DATA_URL = f"{ESP_BASE_URL}/api/data"
ESP_CONFIG_URL = f"{ESP_BASE_URL}/api/config"
ESP_LED_URL = f"{ESP_BASE_URL}/api/led"

DEFAULT_GAIN = 512.0
DEFAULT_INT_MS = 200

# เกณฑ์ดักจับแสงไฟห้องรั่วเข้ากล่อง (Box Open / Ambient Light Guard)
AMBIENT_NIR_THRESHOLD = 35
AMBIENT_CLEAR_THRESHOLD = 1200

# เกณฑ์ตรวจจับเมื่อถอดชิ้นงานออก (ช่องว่างมืดทั้งคู่) เพื่อรีเซ็ตพร้อมนับชิ้นถัดไปอัตโนมัติ
PART_ABSENT_CLEAR_MAX = 14
AUTO_SETTLE_READS = 2

app = Flask(
    __name__,
    template_folder=str(ROOT_DIR / "templates"),
    static_folder=str(ROOT_DIR / "static"),
)


class AppState:
    def __init__(self):
        self.lock = threading.Lock()
        self.cfg = Config()
        for cls_name in ALL_CLASSES:
            if getattr(self.cfg, cls_name, None) is None:
                setattr(self.cfg, cls_name, [])

        self.clf = None
        self.history_stack = []
        self.paused = False

        # สถานะล่าสุดจาก ESP32
        self.esp_online = False
        self.esp_error = "กำลังเริ่มต้นเชื่อมต่อ ESP32..."
        self.esp_wifi = {}
        self.esp_config = {
            "gain": DEFAULT_GAIN,
            "integration_ms": DEFAULT_INT_MS,
            "atime": 71,
            "astep": 999,
            "sat_limit": 64224,
        }
        self.esp_led = {"mode": "auto", "r": 0, "g": 0, "b": 0}
        self.last_raw20 = None
        self.s1_connected = False
        self.s2_connected = False
        self.s1_rgb = {"r": 0, "g": 0, "b": 0}
        self.s2_rgb = {"r": 0, "g": 0, "b": 0}
        self.s1_saturated = False
        self.s2_saturated = False
        self.last_update_ts = 0.0

        # สถานะตัวนับสถิติงานผ่าน/เสียประจำกะ (QC Session Counter & CSV Log)
        self.auto_count_enabled = False
        self._armed_for_next_part = True
        self._stable_reads = 0
        self._candidate_label = None
        self.session_logs = []
        self.session_stats = {
            "total": 0,
            "ok": 0,
            "ng": 0,
            "blue5": 0,
            "white5": 0,
            "white2": 0,
            "mix": 0,
        }

        # สถานะงานสร้างกราฟรายงานเบื้องหลัง (ซิงค์อัตโนมัติเมื่อรีเฟรชหน้าเว็บ)
        self.report_job = {
            "running": False,
            "started_at": None,
            "finished_at": None,
            "last_error": None,
            "charts": self._scan_latest_charts(),
        }

        self.fit_model_locked()

    def _save_cfg_locked(self) -> None:
        if hasattr(self.cfg, "save"):
            self.cfg.save()

    def _scan_latest_charts(self) -> list[str]:
        if not REPORTS_DIR.is_dir():
            return []
        pngs = sorted([p.name for p in REPORTS_DIR.glob("*.png")])
        if not pngs:
            return []
        latest_prefix = pngs[-1].split(" ")[0]
        latest_set = [name for name in pngs if name.startswith(latest_prefix)]
        return latest_set if latest_set else pngs[-5:]

    def get_counts_locked(self) -> dict[str, int]:
        return {
            cls_name: len(getattr(self.cfg, cls_name, None) or [])
            for cls_name in ALL_CLASSES
        }

    def fit_model_locked(self) -> bool:
        X, Y = [], []
        for cls_name in ALL_CLASSES:
            rows = getattr(self.cfg, cls_name, None) or []
            for r in rows:
                if len(r) == EXPECTED_FEATURES:
                    X.append(r)
                    Y.append(cls_name)

        pure_cnt = sum(1 for y in Y if y in PURE_CLASSES)
        if pure_cnt == 0:
            self.clf = None
            return False

        model = DualPerSensorSVM(C=3.0, random_state=42)
        model.fit(X, Y)
        self.clf = model
        return True

    def is_ambient_contaminated(self, row20) -> bool:
        s1_c, s1_nir = row20[8], row20[9]
        s2_c, s2_nir = row20[18], row20[19]
        return (
            s1_c >= AMBIENT_CLEAR_THRESHOLD
            or s2_c >= AMBIENT_CLEAR_THRESHOLD
            or s1_nir >= AMBIENT_NIR_THRESHOLD
            or s2_nir >= AMBIENT_NIR_THRESHOLD
        )

    def _evaluate_raw20_locked(self, raw20):
        gain = float(self.esp_config.get("gain", DEFAULT_GAIN) or DEFAULT_GAIN)
        atime = int(self.esp_config.get("atime", 71) or 71)
        astep = int(self.esp_config.get("astep", 999) or 999)

        s1_raw = list(raw20[:10])
        s2_raw = list(raw20[10:])
        s1_lx = raw2lux(s1_raw, gain=gain, atime=atime, astep=astep)
        s2_lx = raw2lux(s2_raw, gain=gain, atime=atime, astep=astep)
        f1 = extract_single_sensor_features(s1_raw)
        f2 = extract_single_sensor_features(s2_raw)
        ambient_alert = self.is_ambient_contaminated(raw20)

        if self.clf is not None:
            info = self.clf.inspect_rows([raw20])[0]
            verdict = "ambient_open" if ambient_alert else info["label"]
            reason = "ambient_light_leak" if ambient_alert else info["reason"]
            conf_pct = 99.0 if ambient_alert else round(float(info["conf"]) * 100.0, 1)
            pred_obj = {
                "label": verdict,
                "raw_model_label": info["label"],
                "conf_pct": conf_pct,
                "reason": reason,
                "ambient_alert": ambient_alert,
                "s1_label": info["s1_label"],
                "s1_conf_pct": round(float(info["s1_conf"]) * 100.0, 1),
                "s2_label": info["s2_label"],
                "s2_conf_pct": round(float(info["s2_conf"]) * 100.0, 1),
                "clear_ratio": round(float(info["clear_ratio"]), 3),
                "blue_diff": round(float(info["blue_diff"]), 3),
                "dark_thr_s1": round(float(info["dark_thr_s1"]), 1),
                "dark_thr_s2": round(float(info["dark_thr_s2"]), 1),
            }
        else:
            pred_obj = {
                "label": "ambient_open" if ambient_alert else "untrained",
                "raw_model_label": None,
                "conf_pct": 0.0,
                "reason": "ambient_light_leak" if ambient_alert else "waiting_samples",
                "ambient_alert": ambient_alert,
                "s1_label": "-",
                "s1_conf_pct": 0.0,
                "s2_label": "-",
                "s2_conf_pct": 0.0,
                "clear_ratio": 0.0,
                "blue_diff": 0.0,
                "dark_thr_s1": 15.0,
                "dark_thr_s2": 15.0,
            }

        sensors_obj = {
            "s1": {
                "connected": self.s1_connected,
                "saturated": self.s1_saturated,
                "rgb": self.s1_rgb,
                "channels": dict(zip(CHANNEL_KEYS, s1_raw)),
                "raw_list": s1_raw,
                "lux": round(float(s1_lx), 3),
                "blue_ratio": round(float(f1[1]), 3),
                "warm_ratio": round(float(f1[2]), 3),
            },
            "s2": {
                "connected": self.s2_connected,
                "saturated": self.s2_saturated,
                "rgb": self.s2_rgb,
                "channels": dict(zip(CHANNEL_KEYS, s2_raw)),
                "raw_list": s2_raw,
                "lux": round(float(s2_lx), 3),
                "blue_ratio": round(float(f2[1]), 3),
                "warm_ratio": round(float(f2[2]), 3),
            },
        }
        return pred_obj, sensors_obj

    def append_session_log_locked(self, pred_obj: dict, sensors_obj: dict, trigger_mode: str = "manual") -> dict | None:
        lbl = pred_obj["label"]
        if lbl not in ALL_CLASSES:
            return None

        is_ok = lbl in PURE_CLASSES
        self.session_stats["total"] += 1
        if is_ok:
            self.session_stats["ok"] += 1
        else:
            self.session_stats["ng"] += 1
        self.session_stats[lbl] = self.session_stats.get(lbl, 0) + 1

        entry = {
            "seq": self.session_stats["total"],
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "time_short": datetime.now().strftime("%H:%M:%S"),
            "trigger": trigger_mode,
            "result": "OK" if is_ok else "NG",
            "verdict": lbl,
            "conf_pct": pred_obj["conf_pct"],
            "reason": pred_obj["reason"],
            "s1_label": pred_obj["s1_label"],
            "s1_lux": sensors_obj["s1"]["lux"],
            "s1_clear": sensors_obj["s1"]["channels"]["clear"],
            "s1_blue": sensors_obj["s1"]["blue_ratio"],
            "s2_label": pred_obj["s2_label"],
            "s2_lux": sensors_obj["s2"]["lux"],
            "s2_clear": sensors_obj["s2"]["channels"]["clear"],
            "s2_blue": sensors_obj["s2"]["blue_ratio"],
        }
        self.session_logs.append(entry)
        return entry

    def process_auto_counter_locked(self, raw20) -> None:
        if not self.auto_count_enabled or self.clf is None:
            return

        c1, c2 = raw20[8], raw20[18]
        # เมื่อถอดชิ้นงานออกจนมืดทั้งสองฝั่ง (หรือเปิดกล่องแล้วปิดใหม่) ให้รีเซ็ตสถานะเตรียมนับชิ้นถัดไป
        if c1 <= PART_ABSENT_CLEAR_MAX and c2 <= PART_ABSENT_CLEAR_MAX:
            self._armed_for_next_part = True
            self._stable_reads = 0
            self._candidate_label = None
            return

        if self.is_ambient_contaminated(raw20):
            self._stable_reads = 0
            self._candidate_label = None
            return

        if not self._armed_for_next_part:
            return

        pred_obj, sensors_obj = self._evaluate_raw20_locked(raw20)
        lbl = pred_obj["label"]
        if lbl in ALL_CLASSES:
            if lbl == self._candidate_label:
                self._stable_reads += 1
            else:
                self._candidate_label = lbl
                self._stable_reads = 1

            if self._stable_reads >= AUTO_SETTLE_READS:
                self.append_session_log_locked(pred_obj, sensors_obj, trigger_mode="auto")
                self._armed_for_next_part = False
                self._stable_reads = 0

    def reset_session_locked(self) -> None:
        self.session_logs.clear()
        for k in self.session_stats:
            self.session_stats[k] = 0
        self._armed_for_next_part = True
        self._stable_reads = 0
        self._candidate_label = None

    def build_session_summary_locked(self) -> dict:
        tot = self.session_stats["total"]
        ok = self.session_stats["ok"]
        yield_pct = round((ok / tot) * 100.0, 1) if tot > 0 else 0.0
        return {
            "auto_count": self.auto_count_enabled,
            "armed": self._armed_for_next_part,
            "stats": dict(self.session_stats),
            "yield_pct": yield_pct,
            "recent_logs": list(reversed(self.session_logs[-25:])),
        }

    def build_live_payload(self) -> dict:
        with self.lock:
            counts = self.get_counts_locked()
            raw20 = self.last_raw20
            session_obj = self.build_session_summary_locked()

            if raw20 is None:
                return {
                    "esp_online": self.esp_online,
                    "esp_error": self.esp_error,
                    "paused": self.paused,
                    "wifi": self.esp_wifi,
                    "config": self.esp_config,
                    "led": self.esp_led,
                    "model_ready": self.clf is not None,
                    "counts": counts,
                    "can_undo": len(self.history_stack) > 0,
                    "prediction": None,
                    "sensors": None,
                    "session": session_obj,
                    "report_job": dict(self.report_job),
                    "updated_at": self.last_update_ts,
                }

            pred_obj, sensors_obj = self._evaluate_raw20_locked(raw20)
            return {
                "esp_online": self.esp_online,
                "esp_error": self.esp_error,
                "paused": self.paused,
                "wifi": self.esp_wifi,
                "config": self.esp_config,
                "led": self.esp_led,
                "model_ready": self.clf is not None,
                "counts": counts,
                "can_undo": len(self.history_stack) > 0,
                "prediction": pred_obj,
                "sensors": sensors_obj,
                "session": session_obj,
                "report_job": dict(self.report_job),
                "updated_at": self.last_update_ts,
            }


state = AppState()


def sync_esp32_initial() -> None:
    try:
        r = requests.get(
            ESP_CONFIG_URL,
            params={"gain": int(DEFAULT_GAIN), "int_ms": int(DEFAULT_INT_MS)},
            timeout=2.0,
        )
        if r.ok:
            print(f"[ESP32] ซิงค์ค่าเริ่มต้น Gain={int(DEFAULT_GAIN)}X, Int={DEFAULT_INT_MS}ms สำเร็จ")
    except Exception:
        pass


def esp_polling_worker() -> None:
    sync_esp32_initial()
    while True:
        if state.paused:
            time.sleep(0.25)
            continue
        try:
            resp = requests.get(ESP_DATA_URL, timeout=2.2)
            resp.raise_for_status()
            d = resp.json()
            s1_node = d["sensors"][0]
            s2_node = d["sensors"][1]
            s1_raw = s1_node["raw"]
            s2_raw = s2_node["raw"]
            raw20 = tuple(int(s1_raw[k]) for k in CHANNEL_KEYS) + tuple(
                int(s2_raw[k]) for k in CHANNEL_KEYS
            )
            with state.lock:
                state.esp_online = True
                state.esp_error = ""
                state.esp_wifi = d.get("wifi", {})
                if "config" in d:
                    state.esp_config = d["config"]
                if "led" in d:
                    state.esp_led = d["led"]
                state.s1_connected = bool(s1_node.get("connected", False))
                state.s2_connected = bool(s2_node.get("connected", False))
                state.s1_rgb = s1_node.get("rgb", {"r": 0, "g": 0, "b": 0})
                state.s2_rgb = s2_node.get("rgb", {"r": 0, "g": 0, "b": 0})
                state.s1_saturated = bool(s1_node.get("saturated", False))
                state.s2_saturated = bool(s2_node.get("saturated", False))
                state.last_raw20 = raw20
                state.last_update_ts = time.time()
                state.process_auto_counter_locked(raw20)
        except Exception as exc:
            with state.lock:
                state.esp_online = False
                state.esp_error = f"เชื่อมต่อ ESP32 ({ESP_BASE_URL}) ไม่สำเร็จ: {exc}"
            time.sleep(0.6)
            continue

        time.sleep(0.22)


# ==================== Flask Routes ====================

@app.route("/")
def index_page():
    tpl_file = ROOT_DIR / "templates" / "index.html"
    if tpl_file.is_file():
        return render_template("index.html")
    return "<h2>Dual AS7341 Flask Backend Ready</h2>"


@app.route("/api/live", methods=["GET"])
def api_live():
    return jsonify(state.build_live_payload())


@app.route("/api/pause", methods=["POST"])
def api_pause():
    body = request.get_json(silent=True) or {}
    with state.lock:
        if "paused" in body:
            state.paused = bool(body["paused"])
        else:
            state.paused = not state.paused
        paused_now = state.paused
    return jsonify({"status": "ok", "paused": paused_now})


@app.route("/api/esp_config", methods=["POST"])
def api_esp_config():
    body = request.get_json(silent=True) or {}
    gain = body.get("gain", DEFAULT_GAIN)
    int_ms = body.get("int_ms", DEFAULT_INT_MS)
    try:
        r = requests.get(
            ESP_CONFIG_URL,
            params={"gain": gain, "int_ms": int_ms},
            timeout=2.5,
        )
        r.raise_for_status()
        return jsonify({"status": "ok", "esp_response": r.json()})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


@app.route("/api/esp_led", methods=["POST"])
def api_esp_led():
    body = request.get_json(silent=True) or {}
    params = {"mode": body.get("mode", "auto")}
    if params["mode"] == "manual":
        params["r"] = int(body.get("r", 0))
        params["g"] = int(body.get("g", 0))
        params["b"] = int(body.get("b", 0))
    try:
        r = requests.get(ESP_LED_URL, params=params, timeout=2.5)
        r.raise_for_status()
        return jsonify({"status": "ok", "esp_response": r.json()})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


# ==================== QC Session Counter & CSV Export Routes ====================

@app.route("/api/session/log", methods=["POST"])
def api_session_log_manual():
    with state.lock:
        if not state.esp_online or state.last_raw20 is None:
            return jsonify({"status": "error", "message": "ยังไม่มีสัญญาณสดจาก ESP32"}), 503
        if state.clf is None:
            return jsonify({"status": "error", "message": "โมเดลยังไม่ได้เทรนข้อมูล"}), 400
        pred_obj, sensors_obj = state._evaluate_raw20_locked(state.last_raw20)
        if pred_obj["ambient_alert"]:
            return jsonify({"status": "error", "message": "ไม่สามารถบันทึกผล QC ขณะฝากล่องเปิด (แสงรั่ว)"}), 409
        entry = state.append_session_log_locked(pred_obj, sensors_obj, trigger_mode="manual")
        summary = state.build_session_summary_locked()
    return jsonify({"status": "ok", "entry": entry, "session": summary})


@app.route("/api/session/toggle_auto", methods=["POST"])
def api_session_toggle_auto():
    body = request.get_json(silent=True) or {}
    with state.lock:
        if "enabled" in body:
            state.auto_count_enabled = bool(body["enabled"])
        else:
            state.auto_count_enabled = not state.auto_count_enabled
        state._armed_for_next_part = True
        state._stable_reads = 0
        summary = state.build_session_summary_locked()
    return jsonify({"status": "ok", "session": summary})


@app.route("/api/session/reset", methods=["POST"])
def api_session_reset():
    with state.lock:
        state.reset_session_locked()
        summary = state.build_session_summary_locked()
    return jsonify({"status": "ok", "session": summary})


@app.route("/api/session/export_csv", methods=["GET"])
def api_session_export_csv():
    with state.lock:
        rows = list(state.session_logs)

    buf = io.StringIO()
    # เขียน UTF-8 BOM เพื่อให้เปิดใน Microsoft Excel บน Windows แล้วภาษาไทย/คอลัมน์ไม่เพี้ยน
    buf.write("\ufeff")
    fieldnames = [
        "seq",
        "timestamp",
        "trigger",
        "result",
        "verdict",
        "conf_pct",
        "reason",
        "s1_label",
        "s1_lux",
        "s1_clear",
        "s1_blue",
        "s2_label",
        "s2_lux",
        "s2_clear",
        "s2_blue",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow(r)

    ts_name = datetime.now().strftime("%y%m%d-%H%M%S")
    filename = f"qc_inspection_log_{ts_name}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ==================== Dataset & Report Routes ====================

@app.route("/api/dataset", methods=["GET"])
def api_dataset():
    with state.lock:
        classes_data = {}
        ambient_count = 0
        total_count = 0
        for cls_name in ALL_CLASSES:
            rows = getattr(state.cfg, cls_name, None) or []
            items = []
            for idx, r in enumerate(rows):
                if len(r) != EXPECTED_FEATURES:
                    continue
                total_count += 1
                s1_lx = raw2lux(r[:10])
                s2_lx = raw2lux(r[10:])
                f1 = extract_single_sensor_features(r[:10])
                f2 = extract_single_sensor_features(r[10:])
                is_amb = state.is_ambient_contaminated(r)
                if is_amb:
                    ambient_count += 1
                warns = check_sample_sanity(r, cls_name)
                if is_amb:
                    warns = [
                        f"ตรวจพบค่าแสงสูงผิดปกติ/NIR สูง (S1_C={r[8]}, NIR={r[9]}) คาดว่าเปิดฝากล่องขณะบันทึก!"
                    ] + warns
                items.append({
                    "index": idx,
                    "s1_clear": int(r[8]),
                    "s1_nir": int(r[9]),
                    "s2_clear": int(r[18]),
                    "s2_nir": int(r[19]),
                    "s1_lux": round(float(s1_lx), 3),
                    "s2_lux": round(float(s2_lx), 3),
                    "s1_blue": round(float(f1[1]), 3),
                    "s2_blue": round(float(f2[1]), 3),
                    "ambient_leak": is_amb,
                    "warnings": warns,
                    "raw": list(r),
                })
            classes_data[cls_name] = items

        return jsonify({
            "status": "ok",
            "total_samples": total_count,
            "ambient_contaminated_count": ambient_count,
            "counts": state.get_counts_locked(),
            "classes": classes_data,
        })


@app.route("/api/record", methods=["POST"])
def api_record():
    body = request.get_json(silent=True) or {}
    cls_name = str(body.get("class_name", "")).strip()
    force_save = bool(body.get("force", False))

    if cls_name not in ALL_CLASSES:
        return jsonify({"status": "error", "message": f"ไม่รู้จักคลาส: {cls_name}"}), 400

    with state.lock:
        if not state.esp_online or state.last_raw20 is None:
            return jsonify({"status": "error", "message": "ยังไม่ได้รับข้อมูลสดจาก ESP32"}), 503

        sample = tuple(state.last_raw20)
        is_amb = state.is_ambient_contaminated(sample)
        if is_amb and not force_save:
            return jsonify({
                "status": "blocked_ambient",
                "message": (
                    f"ป้องกันการบันทึกอัตโนมัติ: ตรวจพบแสงภายนอกรั่วเข้ากล่อง "
                    f"(S1_Clear={sample[8]}, NIR={sample[9]}) กรุณาปิดฝากล่องให้สนิทก่อนบันทึก!"
                ),
            }), 409

        warns = check_sample_sanity(sample, cls_name)
        cur_list = list(getattr(state.cfg, cls_name, None) or [])
        cur_list.append(sample)
        setattr(state.cfg, cls_name, cur_list)
        state._save_cfg_locked()
        state.history_stack.append(cls_name)
        state.fit_model_locked()
        counts = state.get_counts_locked()

    return jsonify({
        "status": "ok",
        "class_name": cls_name,
        "new_count": counts[cls_name],
        "counts": counts,
        "warnings": warns,
        "s1_lux": round(float(raw2lux(sample[:10])), 3),
        "s2_lux": round(float(raw2lux(sample[10:])), 3),
    })


@app.route("/api/undo", methods=["POST"])
def api_undo():
    with state.lock:
        if not state.history_stack:
            return jsonify({"status": "empty", "message": "ไม่มีประวัติการกดบันทึกในรอบนี้ให้ยกเลิก"}), 400
        last_cls = state.history_stack.pop()
        cur_list = list(getattr(state.cfg, last_cls, None) or [])
        removed = cur_list.pop() if cur_list else None
        setattr(state.cfg, last_cls, cur_list)
        state._save_cfg_locked()
        state.fit_model_locked()
        counts = state.get_counts_locked()

    return jsonify({
        "status": "ok",
        "undone_class": last_cls,
        "counts": counts,
        "removed_s1_clear": removed[8] if removed else None,
    })


@app.route("/api/delete_sample", methods=["POST"])
def api_delete_sample():
    body = request.get_json(silent=True) or {}
    cls_name = str(body.get("class_name", "")).strip()
    idx = body.get("index", None)

    if cls_name not in ALL_CLASSES or not isinstance(idx, int):
        return jsonify({"status": "error", "message": "ข้อมูล class_name หรือ index ไม่ถูกต้อง"}), 400

    with state.lock:
        cur_list = list(getattr(state.cfg, cls_name, None) or [])
        if idx < 0 or idx >= len(cur_list):
            return jsonify({"status": "error", "message": f"ไม่พบแถวที่ {idx} ในคลาส {cls_name}"}), 404
        cur_list.pop(idx)
        setattr(state.cfg, cls_name, cur_list)
        state._save_cfg_locked()
        state.fit_model_locked()
        counts = state.get_counts_locked()

    return jsonify({"status": "ok", "class_name": cls_name, "counts": counts})


@app.route("/api/clean_ambient", methods=["POST"])
def api_clean_ambient():
    removed_summary = {}
    total_removed = 0
    with state.lock:
        for cls_name in ALL_CLASSES:
            cur_list = list(getattr(state.cfg, cls_name, None) or [])
            kept = [r for r in cur_list if len(r) == EXPECTED_FEATURES and not state.is_ambient_contaminated(r)]
            diff = len(cur_list) - len(kept)
            if diff > 0:
                removed_summary[cls_name] = diff
                total_removed += diff
                setattr(state.cfg, cls_name, kept)
        if total_removed > 0:
            state._save_cfg_locked()
            state.fit_model_locked()
        counts = state.get_counts_locked()

    return jsonify({
        "status": "ok",
        "total_removed": total_removed,
        "removed_by_class": removed_summary,
        "counts": counts,
    })


def _run_report_background() -> None:
    try:
        proc = subprocess.run(
            [sys.executable, str(ROOT_DIR / "report.py"), "--no-show", "--out", str(REPORTS_DIR)],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            timeout=120,
        )
        with state.lock:
            state.report_job["running"] = False
            state.report_job["finished_at"] = datetime.now().strftime("%H:%M:%S")
            if proc.returncode == 0:
                state.report_job["last_error"] = None
                state.report_job["charts"] = state._scan_latest_charts()
            else:
                err_msg = (proc.stderr or proc.stdout or "Unknown error").strip()
                state.report_job["last_error"] = err_msg[-500:]
    except Exception as exc:
        with state.lock:
            state.report_job["running"] = False
            state.report_job["finished_at"] = datetime.now().strftime("%H:%M:%S")
            state.report_job["last_error"] = str(exc)


@app.route("/api/generate_report", methods=["POST"])
def api_generate_report():
    with state.lock:
        if state.report_job["running"]:
            return jsonify({"status": "running", "report_job": dict(state.report_job)})
        state.report_job["running"] = True
        state.report_job["started_at"] = datetime.now().strftime("%H:%M:%S")
        state.report_job["last_error"] = None

    t = threading.Thread(target=_run_report_background, daemon=True)
    t.start()
    return jsonify({"status": "started", "report_job": dict(state.report_job)})


@app.route("/api/report_status", methods=["GET"])
def api_report_status():
    with state.lock:
        state.report_job["charts"] = state._scan_latest_charts()
        return jsonify({"status": "ok", "report_job": dict(state.report_job)})


@app.route("/reports/<path:filename>")
def serve_report_image(filename: str):
    return send_from_directory(str(REPORTS_DIR), filename)


def start_web_server(host: str = "127.0.0.1", port: int = 5000, open_browser: bool = True) -> None:
    poller = threading.Thread(target=esp_polling_worker, daemon=True)
    poller.start()

    url = f"http://{host}:{port}"
    print("=" * 64)
    print(" Dual AS7341 USB-C Color Check — Flask Web UI พร้อมใช้งานแล้ว!")
    print(f" เปิดเบราว์เซอร์ไปที่: {url}")
    print("=" * 64)

    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    app.run(host=host, port=port, debug=False, use_reloader=False)


if __name__ == "__main__":
    start_web_server()
