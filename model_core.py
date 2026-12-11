import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

CHANNEL_KEYS = ("f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "clear", "nir")
N_CH = len(CHANNEL_KEYS)  # 10 channels per sensor
EXPECTED_FEATURES = N_CH * 2  # 20 features total
PURE_CLASSES = ("blue5", "white5", "white2")
ALL_CLASSES = ("blue5", "white5", "white2", "mix")

FEATURE_LABELS_SINGLE = ("LogClear", "BlueRatio", "WarmRatio", "CyanRatio")


def extract_single_sensor_features(arr10):
    """
    แปลงค่าดิบ 10 ช่องของ AS7341 1 หัวเซนเซอร์ [F1..F8, Clear, NIR]
    ให้เป็น 4 ฟีเจอร์เชิงฟิสิกส์ที่ทนต่อระยะวางชิ้นงานแกว่ง:
      0: LogClear  = ln(1 + Clear)
      1: BlueRatio = (F2_445 + F3_480) / max(sum(F2..F8), 1)
      2: WarmRatio = (F5_555 + F6_590 + F7_630) / max(sum(F2..F8), 1)
      3: CyanRatio = F4_515 / max(sum(F2..F8), 1)
    """
    a = np.asarray(arr10, dtype=float)
    single_input = (a.ndim == 1)
    if single_input:
        a = a.reshape(1, -1)

    vis_sum = np.maximum(np.sum(a[:, 1:8], axis=1), 1.0)
    log_clear = np.log1p(np.maximum(a[:, 8], 0.0))
    blue_ratio = (a[:, 1] + a[:, 2]) / vis_sum
    warm_ratio = (a[:, 4] + a[:, 5] + a[:, 6]) / vis_sum
    cyan_ratio = a[:, 3] / vis_sum

    feats = np.column_stack([log_clear, blue_ratio, warm_ratio, cyan_ratio])
    return feats[0] if single_input else feats


def check_sample_sanity(row20, intended_class):
    """
    ตรวจสอบเบื้องต้นว่าตัวอย่างที่เพิ่งกดบันทึกสอดคล้องกับฟิสิกส์ของคลาสหรือไม่
    คืนค่า list ของข้อความเตือน (ถ้าปกติคืน list ว่าง)
    """
    warnings = []
    r = np.asarray(row20, dtype=float)
    if r.shape[0] != EXPECTED_FEATURES:
        return [f"จำนวนช่องข้อมูลไม่ครบ {EXPECTED_FEATURES} ช่อง"]

    f_s1 = extract_single_sensor_features(r[:10])
    f_s2 = extract_single_sensor_features(r[10:])
    c1, c2 = r[8], r[18]
    b1, b2 = f_s1[1], f_s2[1]

    if intended_class in PURE_CLASSES:
        if c1 < 12 or c2 < 12:
            warnings.append(
                f"ค่าแสงมืดผิดปกติสำหรับคลาส '{intended_class}' (S1_Clear={c1:.0f}, S2_Clear={c2:.0f}) — ตรวจสอบตำแหน่งวางชิ้นงาน"
            )
        if intended_class == "blue5" and (b1 < 0.45 or b2 < 0.45):
            warnings.append(
                f"บันทึกเป็น 'blue5' แต่สัดส่วนสีน้ำเงินต่ำ (S1={b1:.2f}, S2={b2:.2f}) คล้ายแสงสีขาว!"
            )
        elif intended_class in ("white5", "white2") and (b1 > 0.48 or b2 > 0.48):
            warnings.append(
                f"บันทึกเป็น '{intended_class}' แต่สัดส่วนสีน้ำเงินสูง (S1={b1:.2f}, S2={b2:.2f}) คล้ายแสงสีน้ำเงิน!"
            )
    elif intended_class == "mix":
        if c1 >= 25 and c2 >= 25 and abs(b1 - b2) < 0.08 and min(c1, c2) / max(c1, c2) > 0.65:
            warnings.append(
                f"บันทึกเป็น 'mix' แต่ S1 และ S2 มีสเปกตรัมและความสว่างใกล้เคียงกันมาก (S1_B={b1:.2f}/C={c1:.0f}, S2_B={b2:.2f}/C={c2:.0f})"
            )
    return warnings


class _SingleHeadModel:
    """โมเดลจำแนกสถานะไฟต่อ 1 ขอบเซนเซอร์ (รองรับแม้มีแค่ 1 คลาส หรือตัวอย่างน้อย)"""

    def __init__(self, C=3.0, random_state=42):
        self.C = C
        self.random_state = random_state
        self.classes_ = np.array([])
        self.pipe_ = None
        self.center_ = None
        self.scale_ = None
        self.dark_threshold_ = 15.0
        self.n_samples_ = 0

    def fit(self, raw10, y_pure):
        X_feat = extract_single_sensor_features(raw10)
        y_arr = np.asarray(y_pure)
        self.classes_ = np.unique(y_arr)
        self.n_samples_ = len(y_arr)

        clears = np.asarray(raw10, dtype=float)[:, 8]
        positive_clears = clears[clears > 5]
        if len(positive_clears) > 0:
            self.dark_threshold_ = float(max(12.0, min(positive_clears) * 0.38))
        else:
            self.dark_threshold_ = 15.0

        if len(self.classes_) == 1:
            self.pipe_ = None
            self.center_ = np.mean(X_feat, axis=0)
            self.scale_ = np.maximum(np.std(X_feat, axis=0), np.array([0.35, 0.06, 0.06, 0.04]))
        else:
            min_per_cls = min(int(np.sum(y_arr == c)) for c in self.classes_)
            if min_per_cls >= 2:
                clf = SVC(
                    kernel="rbf",
                    C=self.C,
                    gamma="scale",
                    probability=True,
                    class_weight="balanced",
                    random_state=self.random_state,
                )
            else:
                clf = KNeighborsClassifier(n_neighbors=1, weights="distance")
            self.pipe_ = make_pipeline(StandardScaler(), clf)
            self.pipe_.fit(X_feat, y_arr)
            self.center_ = np.mean(X_feat, axis=0)
            self.scale_ = np.maximum(np.std(X_feat, axis=0), np.array([0.35, 0.06, 0.06, 0.04]))
        return self

    def predict_head(self, raw10):
        arr = np.asarray(raw10, dtype=float)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)

        feats = extract_single_sensor_features(arr)
        clears = arr[:, 8]
        n = len(arr)

        if len(self.classes_) == 0:
            return np.array(["off"] * n, dtype=object), np.zeros(n), np.zeros((n, 0))

        if self.pipe_ is None:
            z = np.linalg.norm((feats - self.center_) / self.scale_, axis=1)
            confs = np.exp(-0.25 * (z ** 2))
            labels = np.array([self.classes_[0]] * n, dtype=object)
            probs = confs.reshape(-1, 1)
        else:
            probs = self.pipe_.predict_proba(feats)
            best_idx = np.argmax(probs, axis=1)
            labels = self.classes_[best_idx].astype(object)
            confs = probs[np.arange(n), best_idx]

        dark_mask = clears < self.dark_threshold_
        labels[dark_mask] = "off"
        confs[dark_mask] = 0.99
        return labels, confs, probs


class DualPerSensorSVM(BaseEstimator, ClassifierMixin):
    """
    โมเดล 2 ชั้นสำหรับตรวจไฟขอบบน (S1) และขอบล่าง (S2) ของพอร์ต USB-C:
      1) ประเมิน S1 และ S2 แยกกันด้วย RBF-SVM บนฟีเจอร์สัดส่วนสเปกตรัม + LogClear
      2) Symmetry & Confidence Gate:
         - ถ้า S1 == S2 (เป็นคลาสดีเดียวกัน), ไม่มีฝั่งใดดับ ('off'), ความมั่นใจผ่านเกณฑ์,
           และสัดส่วนความสว่าง/สเปกตรัมบน-ล่างไม่เพี้ยนเกินเกณฑ์ -> ตอบคลาสนั้น
         - มิฉะนั้น -> ตอบ 'mix' อัตโนมัติ
    """

    def __init__(self, C=3.0, min_conf=0.52, min_clear_ratio=0.35, max_blue_diff=0.14, random_state=42):
        self.C = C
        self.min_conf = min_conf
        self.min_clear_ratio = min_clear_ratio
        self.max_blue_diff = max_blue_diff
        self.random_state = random_state

    def fit(self, X, y):
        X_arr = np.asarray(X, dtype=float)
        y_arr = np.asarray(y, dtype=object)

        present = [c for c in ALL_CLASSES if np.any(y_arr == c)]
        if "mix" not in present:
            present.append("mix")
        self.classes_ = np.array(present, dtype=object)

        pure_mask = np.isin(y_arr, PURE_CLASSES)
        self.has_pure_ = bool(np.any(pure_mask))

        self.head_s1_ = _SingleHeadModel(C=self.C, random_state=self.random_state)
        self.head_s2_ = _SingleHeadModel(C=self.C, random_state=self.random_state)

        if self.has_pure_:
            X_pure = X_arr[pure_mask]
            y_pure = y_arr[pure_mask]
            self.head_s1_.fit(X_pure[:, :10], y_pure)
            self.head_s2_.fit(X_pure[:, 10:], y_pure)

            c1 = np.maximum(X_pure[:, 8], 1.0)
            c2 = np.maximum(X_pure[:, 18], 1.0)
            observed_min_ratio = float(np.min(np.minimum(c1, c2) / np.maximum(c1, c2)))
            self.effective_clear_ratio_ = min(self.min_clear_ratio, observed_min_ratio * 0.72)
        else:
            self.effective_clear_ratio_ = self.min_clear_ratio

        self.pair_Fallback_ = None
        unique_all = np.unique(y_arr)
        if "mix" in unique_all and len(unique_all) >= 2:
            min_cnt = min(int(np.sum(y_arr == c)) for c in unique_all)
            if min_cnt >= 3:
                f1 = extract_single_sensor_features(X_arr[:, :10])
                f2 = extract_single_sensor_features(X_arr[:, 10:])
                diff_feat = np.abs(f1 - f2)
                pair_X = np.hstack([f1, f2, diff_feat])
                self.pair_Fallback_ = make_pipeline(
                    StandardScaler(),
                    SVC(kernel="rbf", C=self.C, probability=True, class_weight="balanced", random_state=self.random_state),
                )
                self.pair_Fallback_.fit(pair_X, y_arr)

        return self

    def inspect_rows(self, X):
        X_arr = np.asarray(X, dtype=float)
        if X_arr.ndim == 1:
            X_arr = X_arr.reshape(1, -1)

        n = len(X_arr)
        if not self.has_pure_:
            return [
                {
                    "label": "mix",
                    "conf": 1.0,
                    "s1_label": "off",
                    "s1_conf": 0.0,
                    "s2_label": "off",
                    "s2_conf": 0.0,
                    "reason": "no_pure_classes",
                }
                for _ in range(n)
            ]

        s1_lbl, s1_conf, _ = self.head_s1_.predict_head(X_arr[:, :10])
        s2_lbl, s2_conf, _ = self.head_s2_.predict_head(X_arr[:, 10:])

        f1 = extract_single_sensor_features(X_arr[:, :10])
        f2 = extract_single_sensor_features(X_arr[:, 10:])

        pair_mix_probs = np.zeros(n)
        if self.pair_Fallback_ is not None:
            pair_X = np.hstack([f1, f2, np.abs(f1 - f2)])
            p_mat = self.pair_Fallback_.predict_proba(pair_X)
            mix_idx = list(self.pair_Fallback_.classes_).index("mix")
            pair_mix_probs = p_mat[:, mix_idx]

        results = []
        n_pure_cls = len(self.head_s1_.classes_)
        # เมื่อจำนวนตัวอย่างต่อคลาสยังน้อย (เช่น < 5 ตัวอย่าง/คลาส) Platt scaling ของ SVC จะเกลี่ยความน่าจะเป็นต่ำกว่าปกติเล็กน้อย
        avg_per_cls = self.head_s1_.n_samples_ / max(n_pure_cls, 1)
        eff_min_conf = self.min_conf if (n_pure_cls >= 2 and avg_per_cls >= 5.0) else 0.40

        for i in range(n):
            l1, cf1 = str(s1_lbl[i]), float(s1_conf[i])
            l2, cf2 = str(s2_lbl[i]), float(s2_conf[i])
            c1, c2 = float(X_arr[i, 8]), float(X_arr[i, 18])
            clear_ratio = min(c1, c2) / max(c1, c2, 1.0)
            blue_diff = abs(float(f1[i, 1]) - float(f2[i, 1]))

            if l1 == "off" or l2 == "off":
                results.append({
                    "label": "mix",
                    "conf": 0.98,
                    "s1_label": l1,
                    "s1_conf": cf1,
                    "s2_label": l2,
                    "s2_conf": cf2,
                    "reason": "sensor_dark",
                })
            elif l1 != l2:
                mix_cf = max(0.85, (cf1 + cf2) / 2.0)
                results.append({
                    "label": "mix",
                    "conf": float(min(0.99, mix_cf)),
                    "s1_label": l1,
                    "s1_conf": cf1,
                    "s2_label": l2,
                    "s2_conf": cf2,
                    "reason": "mismatch_class",
                })
            elif clear_ratio < self.effective_clear_ratio_ or blue_diff > self.max_blue_diff:
                results.append({
                    "label": "mix",
                    "conf": 0.88,
                    "s1_label": l1,
                    "s1_conf": cf1,
                    "s2_label": l2,
                    "s2_conf": cf2,
                    "reason": "asymmetric_beam",
                })
            elif min(cf1, cf2) < eff_min_conf or pair_mix_probs[i] > 0.80:
                results.append({
                    "label": "mix",
                    "conf": float(max(1.0 - min(cf1, cf2), pair_mix_probs[i])),
                    "s1_label": l1,
                    "s1_conf": cf1,
                    "s2_label": l2,
                    "s2_conf": cf2,
                    "reason": "low_confidence",
                })
            else:
                joint_conf = float(np.sqrt(cf1 * cf2))
                results.append({
                    "label": l1,
                    "conf": joint_conf,
                    "s1_label": l1,
                    "s1_conf": cf1,
                    "s2_label": l2,
                    "s2_conf": cf2,
                    "reason": "matched",
                })
        return results

    def predict(self, X):
        info = self.inspect_rows(X)
        return np.array([r["label"] for r in info], dtype=object)

    def predict_proba(self, X):
        info = self.inspect_rows(X)
        n = len(info)
        k = len(self.classes_)
        cls_list = list(self.classes_)
        probs = np.zeros((n, k), dtype=float)

        for i, item in enumerate(info):
            lbl = item["label"]
            cf = float(np.clip(item["conf"], 0.01, 0.995))
            if lbl in cls_list:
                idx = cls_list.index(lbl)
                probs[i, idx] = cf
                rem = 1.0 - cf
                if k > 1:
                    for j in range(k):
                        if j != idx:
                            probs[i, j] = rem / (k - 1)
            else:
                probs[i, :] = 1.0 / max(k, 1)
        return probs
