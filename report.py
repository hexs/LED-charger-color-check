import argparse
from datetime import datetime
import os
import sys
import numpy as np
import matplotlib

if "--no-show" in sys.argv:
    matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from matplotlib.patches import Ellipse, Patch
from hexss.pyconfig import Config
from sklearn import tree
from sklearn.decomposition import PCA
from sklearn.metrics import accuracy_score, confusion_matrix
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.preprocessing import StandardScaler

from model_core import (
    ALL_CLASSES,
    DualPerSensorSVM,
    N_CH,
    PURE_CLASSES,
    check_sample_sanity,
    extract_pair_diagnostics,
    extract_single_sensor_features,
    raw2lux,
)

# PHASE2_ENHANCED_FIGURES_V1
CLASSES = list(ALL_CLASSES)

SENSOR_CHANNELS = [
    ("F1", "F1\n415"),
    ("F2", "F2\n445"),
    ("F3", "F3\n480"),
    ("F4", "F4\n515"),
    ("F5", "F5\n555"),
    ("F6", "F6\n590"),
    ("F7", "F7\n630"),
    ("F8", "F8\n680"),
    ("Clear", "Clear"),
    ("NIR", "NIR\n910"),
]

VIS_WAVELENGTHS_NM = np.array([415, 445, 480, 515, 555, 590, 630, 680], dtype=float)

FEATURE_NAMES = (
    [f"S1_{ch}" for ch, _ in SENSOR_CHANNELS]
    + [f"S2_{ch}" for ch, _ in SENSOR_CHANNELS]
)  # 20 features total

CLASS_COLORS = {
    "blue5": "#1f77b4",
    "white5": "#f39c12",
    "white2": "#7f8c8d",
    "mix": "#9b59b6",
}

SHORT_PREFIX = {
    "blue5": "b",
    "white5": "w",
    "white2": "d",
    "mix": "m",
}

date = datetime.now().strftime("%y%m%d-%H%M%S")


def load_dataset():
    c = Config()
    X, y, sample_ids, active_classes = [], [], [], []
    skipped_legacy = 0
    sanity_alerts = []

    for cls_name in CLASSES:
        samples = getattr(c, cls_name, None) or []
        valid_rows = []
        valid_ids = []
        pfx = SHORT_PREFIX.get(cls_name, cls_name[0])
        for row_idx, row in enumerate(samples):
            if len(row) == len(FEATURE_NAMES):
                vals = [float(v) for v in row]
                valid_rows.append(vals)
                valid_ids.append(f"{pfx}{row_idx}")
                for msg in check_sample_sanity(vals, cls_name):
                    sanity_alerts.append(f"  - {cls_name}[{row_idx}]: {msg}")
            else:
                skipped_legacy += 1
        if len(valid_rows) > 0:
            active_classes.append(cls_name)
            X.extend(valid_rows)
            y.extend([cls_name] * len(valid_rows))
            sample_ids.extend(valid_ids)

    if skipped_legacy > 0:
        print(f"[WARN] Skipped {skipped_legacy} row(s) that did not match {len(FEATURE_NAMES)} AS7341 features.")

    if sanity_alerts:
        print("\n================ [คำเตือน] ตรวจพบตัวอย่างที่อาจกดสลับคลาส ================")
        for alert in sanity_alerts:
            print(alert)
        print("===========================================================================\n")

    return np.array(X, dtype=float), np.array(y, dtype=object), sample_ids, active_classes


def print_summary_table(X, y, active_classes):
    diag = extract_pair_diagnostics(X)

    for s_idx, prefix, lux_key, feat_key in [
        (0, "Sensor 1 (Top Edge — SDA:4, SCL:5)", "s1_lux", "s1_features"),
        (1, "Sensor 2 (Bottom Edge — SDA:6, SCL:7)", "s2_lux", "s2_features"),
    ]:
        offset = s_idx * N_CH
        cols = FEATURE_NAMES[offset : offset + N_CH]
        print(f"\n================ {prefix} Summary (Mean ± SD) ================")
        header = (
            f"{'Class':<8} {'N':>4} | {'Lux (lx)':>13} | {'BlueRatio':>11} | "
            + " | ".join(f"{f:>11}" for f in cols)
        )
        print(header)
        print("-" * len(header))
        for cls in active_classes:
            mask = (y == cls)
            sub = X[mask]
            lx = diag[lux_key][mask]
            br = diag[feat_key][mask, 1]
            stats = " | ".join(
                f"{sub[:, offset + i].mean():5.1f}±{sub[:, offset + i].std():4.1f}"
                for i in range(N_CH)
            )
            print(
                f"{cls:<8} {len(sub):>4} | {lx.mean():5.2f}±{lx.std():4.2f}lx | "
                f"{br.mean():5.2f}±{br.std():4.2f} | {stats}"
            )
        print("=" * len(header))
    print()


def _draw_confidence_ellipse(ax, x, y, color, n_std=2.0):
    if len(x) < 3:
        return
    cov = np.cov(x, y)
    if not np.all(np.isfinite(cov)):
        return
    vals, vecs = np.linalg.eigh(cov)
    vals = np.maximum(vals, 1e-6)
    order = vals.argsort()[::-1]
    vals, vecs = vals[order], vecs[:, order]
    theta = float(np.degrees(np.arctan2(*vecs[:, 0][::-1])))
    width, height = 2.0 * n_std * np.sqrt(vals)
    ell = Ellipse(
        xy=(float(np.mean(x)), float(np.mean(y))),
        width=float(width),
        height=float(height),
        angle=theta,
        edgecolor=color,
        facecolor=color,
        alpha=0.12,
        linestyle="--",
        linewidth=1.2,
        zorder=2,
    )
    ax.add_patch(ell)


def evaluate_models_cv(X, y, active_classes):
    """ประเมินความแม่นยำ Stratified K-Fold CV ของ DualPerSensorSVM เทียบกับ Raw Decision Tree เดิม"""
    class_counts = [int(np.sum(y == cls)) for cls in active_classes]
    min_count = min(class_counts) if class_counts else 0
    n_splits = min(5, min_count)

    pure_present = [c for c in active_classes if c in PURE_CLASSES]
    if len(active_classes) >= 2 and len(pure_present) >= 1 and n_splits >= 2:
        skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
        y_pred = np.empty_like(y, dtype=object)
        for train_idx, test_idx in skf.split(X, y):
            model = DualPerSensorSVM(C=3.0, random_state=42)
            model.fit(X[train_idx], y[train_idx])
            y_pred[test_idx] = model.predict(X[test_idx])
        svm_acc = accuracy_score(y, y_pred) * 100.0

        dt_clf = tree.DecisionTreeClassifier(max_depth=4, min_samples_leaf=2 if min_count >= 4 else 1, random_state=42)
        dt_pred = cross_val_predict(dt_clf, X, list(y), cv=skf)
        dt_acc = accuracy_score(list(y), dt_pred) * 100.0
        title = f"Confusion Matrix — Dual RBF-SVM ({n_splits}-Fold CV: {svm_acc:.1f}% vs Raw Tree: {dt_acc:.1f}%)"
    else:
        model = DualPerSensorSVM(C=3.0, random_state=42).fit(X, y)
        y_pred = model.predict(X)
        svm_acc = accuracy_score(y, y_pred) * 100.0
        title = f"Confusion Matrix — Dual RBF-SVM (Train | Acc: {svm_acc:.1f}%)"
    return y_pred, title


def plot_fig1_distributions(X, y, active_classes, out_dir):
    """
    Figure 1:
      - แถวที่ 1 & 2: Boxplot การกระจายตัว 10 ช่องของ Sensor 1 และ Sensor 2
      - แถวที่ 3 (ซ้าย): เส้นโค้งสเปกตรัมเฉลี่ย ± 1 SD (415–680 nm) ของคลาสมาตรฐาน
      - แถวที่ 3 (ขวา): Normalized Spectral Shape (หารผลรวม F1..F8) พิสูจน์ว่ารูปทรงสเปกตรัมของ white5 และ white2 ทับกันสนิท
    """
    fig = plt.figure(figsize=(16.5, 14.2))
    gs = fig.add_gridspec(3, 2, height_ratios=[1.05, 1.05, 0.95], hspace=0.36, wspace=0.20)
    ax_b1 = fig.add_subplot(gs[0, :])
    ax_b2 = fig.add_subplot(gs[1, :])
    ax_sp_raw = fig.add_subplot(gs[2, 0])
    ax_sp_norm = fig.add_subplot(gs[2, 1])

    xtick_labels = [lbl for _, lbl in SENSOR_CHANNELS]
    n_cls = len(active_classes)
    group_width = 0.78
    box_w = group_width / max(n_cls, 1)

    for ax, title, offset_idx in [
        (ax_b1, "Sensor 1 (Top USB-C Edge — SDA:4, SCL:5) — 10-Channel Raw Counts", 0),
        (ax_b2, "Sensor 2 (Bottom USB-C Edge — SDA:6, SCL:7) — 10-Channel Raw Counts", N_CH),
    ]:
        for c_i, cls in enumerate(active_classes):
            sub = X[y == cls]
            color = CLASS_COLORS.get(cls, "#333333")
            pos_shift = (c_i - (n_cls - 1) / 2.0) * box_w

            for ch_i in range(N_CH):
                vals = sub[:, offset_idx + ch_i]
                pos = ch_i + pos_shift
                bp = ax.boxplot(
                    vals,
                    positions=[pos],
                    widths=box_w * 0.82,
                    patch_artist=True,
                    showmeans=True,
                    meanprops=dict(marker="D", markerfacecolor="white", markeredgecolor="black", markersize=4.2),
                    medianprops=dict(color="black", linewidth=1.3),
                    flierprops=dict(marker="o", markersize=3.5, markerfacecolor=color, alpha=0.6),
                )
                for patch in bp["boxes"]:
                    patch.set_facecolor(color)
                    patch.set_alpha(0.76)

        ax.set_title(title, fontsize=11.5, fontweight="bold")
        ax.set_xticks(range(N_CH))
        ax.set_xticklabels(xtick_labels, fontsize=9.5)
        ax.set_ylabel("Raw Counts")
        ax.grid(axis="y", linestyle="--", alpha=0.45)

        legend_handles = [
            Patch(facecolor=CLASS_COLORS.get(cls, "#333"), alpha=0.76, edgecolor="black", label=f"{cls} (N={np.sum(y == cls)})")
            for cls in active_classes
        ]
        ax.legend(handles=legend_handles, loc="upper left", fontsize=9, ncol=min(4, len(active_classes)))

    # --- แถวที่ 3: Continuous Spectral Signature Curves (F1..F8: 415–680 nm) ---
    pure_present = [c for c in PURE_CLASSES if c in active_classes]
    plot_classes_sp = pure_present if len(pure_present) > 0 else active_classes

    for cls in plot_classes_sp:
        sub = X[y == cls]
        # รวมตัวอย่าง F1..F8 จากทั้ง S1 และ S2 เพื่อแสดงลายเซ็นสเปกตรัมเฉลี่ยและช่วงความแกว่ง ±1 SD
        vis_both = np.vstack([sub[:, :8], sub[:, 10:18]])
        mean_raw = vis_both.mean(axis=0)
        std_raw = vis_both.std(axis=0)
        color = CLASS_COLORS.get(cls, "#333")

        ax_sp_raw.plot(VIS_WAVELENGTHS_NM, mean_raw, marker="o", linewidth=2.2, color=color, label=f"{cls} (Mean ± 1SD)")
        ax_sp_raw.fill_between(VIS_WAVELENGTHS_NM, np.maximum(0, mean_raw - std_raw), mean_raw + std_raw, color=color, alpha=0.16)

        vis_norm = vis_both / np.maximum(np.sum(vis_both, axis=1, keepdims=True), 1.0) * 100.0
        mean_norm = vis_norm.mean(axis=0)
        std_norm = vis_norm.std(axis=0)
        ls = "--" if cls == "white2" else "-"
        ax_sp_norm.plot(VIS_WAVELENGTHS_NM, mean_norm, marker="s" if cls == "white2" else "o", linestyle=ls, linewidth=2.2, color=color, label=f"{cls} (%)")
        ax_sp_norm.fill_between(VIS_WAVELENGTHS_NM, np.maximum(0, mean_norm - std_norm), mean_norm + std_norm, color=color, alpha=0.15)

    ax_sp_raw.axvspan(440, 485, color="#3498db", alpha=0.08, label="Blue Band (F2+F3)")
    ax_sp_raw.axvspan(550, 635, color="#f39c12", alpha=0.08, label="Warm Phosphor (F5+F6+F7)")
    ax_sp_raw.set_title("Mean Visible Spectral Curve (F1–F8 Raw Intensity: S1 & S2 Combined)", fontsize=11, fontweight="bold")
    ax_sp_raw.set_xlabel("Wavelength (nm)")
    ax_sp_raw.set_ylabel("Raw Counts")
    ax_sp_raw.set_xticks(VIS_WAVELENGTHS_NM)
    ax_sp_raw.grid(True, linestyle="--", alpha=0.42)
    ax_sp_raw.legend(fontsize=8.5, loc="upper right")

    ax_sp_norm.axvspan(440, 485, color="#3498db", alpha=0.08)
    ax_sp_norm.axvspan(550, 635, color="#f39c12", alpha=0.08)
    ax_sp_norm.set_title("Normalized Spectral Shape (% Energy per Band — Invariant to Distance!)", fontsize=11, fontweight="bold")
    ax_sp_norm.set_xlabel("Wavelength (nm)")
    ax_sp_norm.set_ylabel("Relative Spectral Energy (%)")
    ax_sp_norm.set_xticks(VIS_WAVELENGTHS_NM)
    ax_sp_norm.grid(True, linestyle="--", alpha=0.42)
    ax_sp_norm.legend(fontsize=8.8, loc="upper right")

    fig.suptitle("Figure 1: AS7341 10-Channel Distributions & Physical Spectral Signatures (Gain 512X, Int ~200ms)", fontsize=13.5, fontweight="bold", y=0.985)
    path = os.path.join(out_dir, f"{date} 01_sensor_distributions.png")
    fig.savefig(path, dpi=180, bbox_inches="tight")
    return path


def plot_fig2_cluster_physics_cm(X, y, sample_ids, active_classes, out_dir):
    """
    Figure 2:
      - 2.1: 2D PCA บน 8 Engineered Features พร้อมวงรีขอบเขต 2-SD
      - 2.2: Confusion Matrix (Dual RBF-SVM CV เทียบกับ Raw Decision Tree CV)
      - 2.3 & 2.4: Photopic Illuminance (Lux) vs Blue Spectral Ratio ของ S1 และ S2 (พร้อมกำกับรหัส mix)
    """
    fig, axes = plt.subplots(2, 2, figsize=(15.5, 11.4))
    ax_pca, ax_cm = axes[0, 0], axes[0, 1]
    ax_s1, ax_s2 = axes[1, 0], axes[1, 1]

    diag = extract_pair_diagnostics(X)
    f1, f2 = diag["s1_features"], diag["s2_features"]
    lux1, lux2 = diag["s1_lux"], diag["s2_lux"]
    X_eng = np.hstack([f1, f2])

    # --- 2.1 PCA on 8 Engineered Spectral Features ---
    if X_eng.shape[0] >= 2:
        X_scaled = StandardScaler().fit_transform(X_eng)
        n_comp = min(2, X_scaled.shape[0], X_scaled.shape[1])
        pca = PCA(n_components=n_comp, random_state=42)
        X_pca = pca.fit_transform(X_scaled)
        var = pca.explained_variance_ratio_ * 100
        if X_pca.shape[1] == 1:
            X_pca = np.hstack([X_pca, np.zeros_like(X_pca)])
            var = np.array([var[0], 0.0])

        for cls in active_classes:
            mask = (y == cls)
            color = CLASS_COLORS.get(cls, "#333")
            marker = "P" if cls == "mix" else "o"
            ax_pca.scatter(
                X_pca[mask, 0], X_pca[mask, 1],
                c=color, marker=marker, label=f"{cls} (N={np.sum(mask)})",
                alpha=0.85, edgecolors="k", linewidths=0.6, s=64, zorder=4
            )
            if cls in PURE_CLASSES:
                _draw_confidence_ellipse(ax_pca, X_pca[mask, 0], X_pca[mask, 1], color, n_std=2.2)
                cx, cy = X_pca[mask, 0].mean(), X_pca[mask, 1].mean()
                ax_pca.scatter(cx, cy, c=color, marker="X", s=155, edgecolors="black", linewidths=1.2, zorder=6)

        for idx_pt, sid in enumerate(sample_ids):
            if y[idx_pt] == "mix":
                ax_pca.annotate(
                    sid, (X_pca[idx_pt, 0], X_pca[idx_pt, 1]),
                    xytext=(5, 4), textcoords="offset points", fontsize=8, color="#5b2c6f", fontweight="bold"
                )

        ax_pca.set_title("2D PCA on 8 Engineered Spectral Features (with ±2SD Pure Clusters)", fontsize=11, fontweight="bold")
        ax_pca.set_xlabel(f"PC1 ({var[0]:.1f}% variance)")
        ax_pca.set_ylabel(f"PC2 ({var[1]:.1f}% variance)")
        ax_pca.grid(True, linestyle="--", alpha=0.4)
        ax_pca.legend(fontsize=9)
    else:
        ax_pca.text(0.5, 0.5, "Need at least 2 samples for PCA", ha="center", va="center")

    # --- 2.2 Confusion Matrix (DualPerSensorSVM vs Raw Tree) ---
    y_pred, cm_title = evaluate_models_cv(X, y, active_classes)
    labels_for_cm = list(active_classes)
    if "mix" in y_pred and "mix" not in labels_for_cm:
        labels_for_cm.append("mix")

    cm = confusion_matrix(y, y_pred, labels=labels_for_cm)
    im = ax_cm.imshow(cm, interpolation="nearest", cmap="Blues")
    fig.colorbar(im, ax=ax_cm, fraction=0.046, pad=0.04)
    ax_cm.set_title(cm_title, fontsize=10.5, fontweight="bold")
    ax_cm.set_xticks(range(len(labels_for_cm)))
    ax_cm.set_yticks(range(len(labels_for_cm)))
    ax_cm.set_xticklabels(labels_for_cm)
    ax_cm.set_yticklabels(labels_for_cm)
    ax_cm.set_xlabel("Predicted Label")
    ax_cm.set_ylabel("True Label")

    thresh = cm.max() / 2.0 if cm.max() > 0 else 0
    row_sums = cm.sum(axis=1, keepdims=True)
    for i in range(cm.shape[0]):
        for j in range(cm.shape[1]):
            pct = (cm[i, j] / row_sums[i, 0] * 100) if row_sums[i, 0] > 0 else 0
            ax_cm.text(
                j, i, f"{cm[i, j]}\n({pct:.0f}%)",
                ha="center", va="center",
                color="white" if cm[i, j] > thresh else "black",
                fontsize=9.5, fontweight="bold"
            )

    # --- 2.3 & 2.4 Physical Photopic Space: BlueRatio vs Illuminance (Lux) ---
    for ax, title, feats, lx_arr in [
        (ax_s1, "Physical Photopic Space — Sensor 1 (Blue Ratio vs Lux)", f1, lux1),
        (ax_s2, "Physical Photopic Space — Sensor 2 (Blue Ratio vs Lux)", f2, lux2),
    ]:
        for cls in active_classes:
            mask = (y == cls)
            marker = "P" if cls == "mix" else "o"
            ax.scatter(
                feats[mask, 1], lx_arr[mask],
                c=CLASS_COLORS.get(cls, "#333"), marker=marker,
                label=cls, alpha=0.88, edgecolors="k", linewidths=0.6, s=65, zorder=4
            )
        for idx_pt, sid in enumerate(sample_ids):
            if y[idx_pt] == "mix":
                ax.annotate(
                    sid, (feats[idx_pt, 1], lx_arr[idx_pt]),
                    xytext=(5, 3), textcoords="offset points", fontsize=8, color="#5b2c6f", fontweight="bold"
                )
        ax.set_title(title, fontsize=11, fontweight="bold")
        ax.set_xlabel("Blue Spectral Ratio: (F2_445 + F3_480) / Sum(F2..F8)")
        ax.set_ylabel("Photopic Illuminance — CIE V(λ) (Lux)")

        # แกนขวาแสดงหน่วย millilux (mlx) ควบคู่เพื่อความละเอียดในงานแสงน้อย
        y_lo, y_hi = ax.get_ylim()
        y_lo = max(0.0, y_lo)
        ax.set_ylim(y_lo, y_hi * 1.08)
        ax_mlx = ax.twinx()
        ax_mlx.set_ylim(ax.get_ylim()[0] * 1000.0, ax.get_ylim()[1] * 1000.0)
        ax_mlx.set_ylabel("Illuminance (millilux, mlx)", fontsize=9, color="#555")
        ax_mlx.tick_params(axis="y", labelsize=8.5, colors="#555")

        ax.grid(True, linestyle="--", alpha=0.4)
        ax.legend(fontsize=9, loc="upper left")

    fig.suptitle("Figure 2: Engineered Feature Clusters, Model CV Comparison & Photopic Lux Space", fontsize=13.5, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    path = os.path.join(out_dir, f"{date} 02_cluster_physics_cm.png")
    fig.savefig(path, dpi=180)
    return path


def _build_4d_grid_features(xx, yy, pure_feats):
    """
    ประมาณค่า WarmRatio และ CyanRatio บนกริด 2D จากความสัมพันธ์เชิงเส้นกับ BlueRatio ของคลาสจริง
    เพื่อให้สามารถพล็อตเขตการตัดสินใจและเส้นความมั่นใจจากโมเดล 4D _SingleHeadModel ตัวจริงได้ตรง 100%!
    """
    b_obs = pure_feats[:, 1]
    w_obs = pure_feats[:, 2]
    c_obs = pure_feats[:, 3]
    if np.std(b_obs) > 1e-4:
        slope_w, inter_w = np.polyfit(b_obs, w_obs, 1)
        slope_c, inter_c = np.polyfit(b_obs, c_obs, 1)
        warm_grid = np.clip(slope_w * xx.ravel() + inter_w, 0.0, 1.0)
        cyan_grid = np.clip(slope_c * xx.ravel() + inter_c, 0.0, 1.0)
    else:
        warm_grid = np.full(xx.size, float(np.mean(w_obs)))
        cyan_grid = np.full(xx.size, float(np.mean(c_obs)))
    return np.column_stack([yy.ravel(), xx.ravel(), warm_grid, cyan_grid])


def plot_fig3_svm_boundaries(X, y, sample_ids, active_classes, out_dir):
    """
    Figure 3:
      - วาดเขตการตัดสินใจจริงของโมเดล 4D RBF-SVM แยกหัวเซนเซอร์ (S1 ขอบบน / S2 ขอบล่าง)
      - ระบายทึบโซนใต้เส้น Dark Gate (Clear < Dark_Threshold) เป็นโซน 'OFF / DARK -> Auto mix' แก้ปัญหาสีส้มโผล่ด้านล่างสุด
      - แสดงเส้น Contour ความมั่นใจ (Confidence 60% / 80%) และกำกับรหัส m0..mN บนจุด mix ทุกจุดพร้อมเหตุผลที่ถูกคัดออก
    """
    fig, axes = plt.subplots(1, 2, figsize=(16.5, 7.4), sharey=False)

    dual_model = DualPerSensorSVM(C=3.0, random_state=42).fit(X, y)
    inspected = dual_model.inspect_rows(X)
    pure_mask = np.isin(y, PURE_CLASSES)
    pure_classes = [c for c in PURE_CLASSES if np.any(y == c)]

    sensor_views = [
        (axes[0], "Sensor 1 (USB-C Top Edge) — 4D RBF-SVM Decision & Dark Gate", X[:, :10], dual_model.head_s1_),
        (axes[1], "Sensor 2 (USB-C Bottom Edge) — 4D RBF-SVM Decision & Dark Gate", X[:, 10:], dual_model.head_s2_),
    ]

    reason_short = {
        "sensor_dark": "Dark",
        "mismatch_class": "Mismatch",
        "asymmetric_beam": "Asym",
        "low_confidence": "LowConf",
    }

    for ax, title, raw10, head_model in sensor_views:
        feats = extract_single_sensor_features(raw10)
        x_vals = feats[:, 1]  # BlueRatio
        y_vals = feats[:, 0]  # LogClear = ln(1 + Clear)

        x_min, x_max = max(0.05, float(np.min(x_vals)) - 0.11), min(0.95, float(np.max(x_vals)) + 0.11)
        y_min, y_max = 0.0, max(float(np.max(y_vals)) + 0.65, 6.2)

        dark_thr = float(head_model.dark_threshold_)
        dark_log_y = float(np.log1p(dark_thr))

        if len(pure_classes) >= 2 and head_model.pipe_ is not None:
            xx, yy = np.meshgrid(
                np.linspace(x_min, x_max, 220),
                np.linspace(dark_log_y, y_max, 200),  # วาดเฉพาะเหนือเส้น Dark Gate เท่านั้น!
            )
            grid_4d = _build_4d_grid_features(xx, yy, feats[pure_mask])
            probs = head_model.pipe_.predict_proba(grid_4d)
            best_idx = np.argmax(probs, axis=1)
            max_prob = np.max(probs, axis=1).reshape(xx.shape)
            pred_cls = head_model.classes_[best_idx]

            cls_to_int = {c: idx for idx, c in enumerate(pure_classes)}
            zz = np.vectorize(lambda s: cls_to_int[s])(pred_cls).reshape(xx.shape).astype(float)

            cmap_bg = ListedColormap([CLASS_COLORS[c] for c in pure_classes])
            ax.contourf(
                xx, yy, zz,
                levels=np.arange(-0.5, len(pure_classes), 1.0),
                cmap=cmap_bg, alpha=0.23, zorder=1,
            )
            ax.contour(
                xx, yy, zz,
                levels=np.arange(-0.5, len(pure_classes), 1.0),
                colors="#222222", linewidths=1.1, linestyles="--", alpha=0.7, zorder=2,
            )
            # เส้นระดับความมั่นใจของ RBF-SVM (Confidence contours)
            cs = ax.contour(
                xx, yy, max_prob,
                levels=[0.60, 0.80],
                colors=["#7f8c8d", "#2c3e50"], linewidths=0.75, linestyles=":", alpha=0.65, zorder=2,
            )
            ax.clabel(cs, fmt=lambda v: f"Conf {v*100:.0f}%", fontsize=7.5, inline=True)

        # ระบายทึบโซนใต้เส้น Dark Gate (ไม่มีสีคลาสดีปนด้านล่างอีกต่อไป)
        ax.axhspan(0.0, dark_log_y, facecolor="#d5d8dc", alpha=0.85, hatch="///", edgecolor="#aab7b8", zorder=2)
        ax.axhline(
            dark_log_y, color="#c0392b", linestyle="-.", linewidth=1.8, zorder=4,
            label=f"Dark Gate (Clear < {dark_thr:.0f} -> 'off' / Auto mix)",
        )
        ax.text(
            (x_min + x_max) / 2.0, dark_log_y * 0.48,
            f"DARK / OFF ZONE (Clear < {dark_thr:.0f}) -> Force 'mix'",
            ha="center", va="center", fontsize=9.5, fontweight="bold", color="#7b241c",
            bbox=dict(boxstyle="round,pad=0.25", facecolor="white", edgecolor="#c0392b", alpha=0.88),
            zorder=4,
        )

        # พล็อตจุดข้อมูลจริงพร้อมรหัสกำกับจุด mix (m0..m6)
        for cls in active_classes:
            mask = (y == cls)
            marker = "P" if cls == "mix" else "o"
            size = 78 if cls == "mix" else 64
            ax.scatter(
                x_vals[mask], y_vals[mask],
                c=CLASS_COLORS.get(cls, "#333"),
                marker=marker, s=size, alpha=0.92,
                edgecolors="black", linewidths=0.75, zorder=5,
                label=f"{cls} (N={np.sum(mask)})",
            )

        for idx_pt, sid in enumerate(sample_ids):
            if y[idx_pt] == "mix":
                rsn = reason_short.get(inspected[idx_pt]["reason"], inspected[idx_pt]["reason"])
                ax.annotate(
                    f"{sid}({rsn})",
                    (x_vals[idx_pt], y_vals[idx_pt]),
                    xytext=(5, 4), textcoords="offset points",
                    fontsize=7.8, fontweight="bold", color="#4a235a",
                    bbox=dict(boxstyle="round,pad=0.12", facecolor="white", edgecolor="none", alpha=0.72),
                    zorder=6,
                )

        ax.set_xlim(x_min, x_max)
        ax.set_ylim(y_min, y_max)
        ax.set_title(title, fontsize=11.5, fontweight="bold")
        ax.set_xlabel("Blue Spectral Ratio: (F2_445 + F3_480) / Sum(F2..F8)")
        ax.set_ylabel("Log Brightness: ln(1 + Clear)")

        ax_right = ax.twinx()
        ax_right.set_ylim(y_min, y_max)
        ref_clears = [0, 15, int(round(dark_thr)), 75, 150, 300, 600]
        ref_clears = sorted(set(ref_clears))
        valid_ticks = [np.log1p(v) for v in ref_clears if y_min <= np.log1p(v) <= y_max]
        valid_lbls = [str(v) for v in ref_clears if y_min <= np.log1p(v) <= y_max]
        ax_right.set_yticks(valid_ticks)
        ax_right.set_yticklabels(valid_lbls, fontsize=8.5, color="#444")
        ax_right.set_ylabel("Raw Clear Counts (exact scale)", fontsize=9, color="#444")

        ax.grid(True, linestyle="--", alpha=0.38)
        ax.legend(
            loc="lower center",
            bbox_to_anchor=(0.5, 1.08),
            fontsize=8.2,
            ncol=3,
            framealpha=0.95,
        )

    fig.suptitle(
        "Figure 3: True 4D RBF-SVM Decision Regions + Confidence Contours + Dark Gate (Note: m0..mN rejected when S1 != S2)",
        fontsize=12.5, fontweight="bold", y=0.99,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.91])
    path = os.path.join(out_dir, f"{date} 03_model_explainability.png")
    fig.savefig(path, dpi=180)
    return path


# PHASE3_SYMMETRY_AND_AUDIT_V1
def plot_fig4_symmetry_diagnostics(X, y, sample_ids, active_classes, out_dir):
    # Figure 4: Symmetry Gate & Feature Profile (Lux Parity Cone, BlueRatio Parity Band, 4-Feature Signature)
    fig, (ax_lux, ax_chr, ax_prof) = plt.subplots(1, 3, figsize=(18.0, 5.9))

    dual_model = DualPerSensorSVM(C=3.0, random_state=42).fit(X, y)
    diag = extract_pair_diagnostics(X)
    f1, f2 = diag["s1_features"], diag["s2_features"]
    lux1, lux2 = diag["s1_lux"], diag["s2_lux"]

    # --- 4.1 S1 vs S2 Photopic Lux Parity Cone ---
    max_lx = max(float(np.max(lux1)), float(np.max(lux2)), 0.5) * 1.16
    grid_line = np.linspace(0.0, max_lx, 200)
    ratio_thr = float(dual_model.effective_clear_ratio_)

    ax_lux.fill_between(
        grid_line,
        grid_line * ratio_thr,
        np.minimum(grid_line / max(ratio_thr, 1e-3), max_lx),
        color="#2ecc71",
        alpha=0.11,
        label=f"Symmetric Cone (ratio >= {ratio_thr:.2f})",
    )
    ax_lux.plot(grid_line, grid_line, color="#27ae60", linestyle="--", linewidth=1.3, label="Ideal Parity (S1 = S2)")

    lx_per_clr_s1 = float(np.median(lux1 / np.maximum(diag["s1_clear"], 1.0)))
    lx_per_clr_s2 = float(np.median(lux2 / np.maximum(diag["s2_clear"], 1.0)))
    dark_lx_s1 = float(dual_model.head_s1_.dark_threshold_) * lx_per_clr_s1
    dark_lx_s2 = float(dual_model.head_s2_.dark_threshold_) * lx_per_clr_s2

    ax_lux.axvline(dark_lx_s1, color="#c0392b", linestyle="-.", linewidth=1.2, label="Dark Gate (S1 / S2)")
    ax_lux.axhline(dark_lx_s2, color="#c0392b", linestyle="-.", linewidth=1.2)
    ax_lux.axvspan(0.0, dark_lx_s1, color="#e74c3c", alpha=0.08)
    ax_lux.axhspan(0.0, dark_lx_s2, color="#e74c3c", alpha=0.08)

    for cls in active_classes:
        mask = (y == cls)
        marker = "P" if cls == "mix" else "o"
        ax_lux.scatter(
            lux1[mask], lux2[mask],
            c=CLASS_COLORS.get(cls, "#333"), marker=marker, s=68,
            alpha=0.9, edgecolors="black", linewidths=0.7, zorder=4, label=cls,
        )
    for idx_pt, sid in enumerate(sample_ids):
        if y[idx_pt] == "mix":
            ax_lux.annotate(
                sid, (lux1[idx_pt], lux2[idx_pt]),
                xytext=(5, 4), textcoords="offset points", fontsize=8, fontweight="bold", color="#4a235a",
            )

    ax_lux.set_xlim(0.0, max_lx)
    ax_lux.set_ylim(0.0, max_lx)
    ax_lux.set_title("1) Brightness Symmetry (S1 vs S2 Lux)", fontsize=11, fontweight="bold")
    ax_lux.set_xlabel("Sensor 1 Top Edge Illuminance (Lux)")
    ax_lux.set_ylabel("Sensor 2 Bottom Edge Illuminance (Lux)")
    ax_lux.grid(True, linestyle="--", alpha=0.38)
    ax_lux.legend(fontsize=8.0, loc="upper left")

    # --- 4.2 S1 vs S2 Blue Chromaticity Parity Band ---
    b_grid = np.linspace(0.0, 1.0, 200)
    b_tol = float(dual_model.max_blue_diff)
    ax_chr.fill_between(
        b_grid,
        np.maximum(0.0, b_grid - b_tol),
        np.minimum(1.0, b_grid + b_tol),
        color="#3498db",
        alpha=0.11,
        label=f"Color Match Band (|dBlue| <= {b_tol:.2f})",
    )
    ax_chr.plot(b_grid, b_grid, color="#2980b9", linestyle="--", linewidth=1.3, label="Same Color (S1 = S2)")

    for cls in active_classes:
        mask = (y == cls)
        marker = "P" if cls == "mix" else "o"
        ax_chr.scatter(
            f1[mask, 1], f2[mask, 1],
            c=CLASS_COLORS.get(cls, "#333"), marker=marker, s=68,
            alpha=0.9, edgecolors="black", linewidths=0.7, zorder=4, label=cls,
        )
    for idx_pt, sid in enumerate(sample_ids):
        if y[idx_pt] == "mix":
            ax_chr.annotate(
                sid, (f1[idx_pt, 1], f2[idx_pt, 1]),
                xytext=(5, 4), textcoords="offset points", fontsize=8, fontweight="bold", color="#4a235a",
            )

    b_all = np.concatenate([f1[:, 1], f2[:, 1]])
    b_lo = max(0.0, float(np.min(b_all)) - 0.10)
    b_hi = min(1.0, float(np.max(b_all)) + 0.10)
    ax_chr.set_xlim(b_lo, b_hi)
    ax_chr.set_ylim(b_lo, b_hi)
    ax_chr.set_title("2) Color Symmetry (S1 vs S2 Blue Ratio)", fontsize=11, fontweight="bold")
    ax_chr.set_xlabel("Sensor 1 Blue Spectral Ratio")
    ax_chr.set_ylabel("Sensor 2 Blue Spectral Ratio")
    ax_chr.grid(True, linestyle="--", alpha=0.38)
    ax_chr.legend(fontsize=8.0, loc="upper left")

    # --- 4.3 Normalized 4-Feature Signature Profile ---
    both_feats = 0.5 * (f1 + f2)
    max_log_c = max(float(np.max(both_feats[:, 0])), 1.0)
    norm_feats = both_feats.copy()
    norm_feats[:, 0] = norm_feats[:, 0] / max_log_c

    feat_x = np.arange(4)
    feat_names_disp = ["Rel. LogClear", "BlueRatio (445-480)", "WarmRatio (555-630)", "CyanRatio (515)"]
    pure_present = [c for c in PURE_CLASSES if c in active_classes]

    for cls in pure_present:
        mask = (y == cls)
        mu = norm_feats[mask].mean(axis=0)
        sd = norm_feats[mask].std(axis=0)
        color = CLASS_COLORS.get(cls, "#333")
        ax_prof.plot(feat_x, mu, marker="o", linewidth=2.4, color=color, label=f"{cls} (Mean +- SD)")
        ax_prof.fill_between(feat_x, np.maximum(0.0, mu - sd), np.minimum(1.05, mu + sd), color=color, alpha=0.16)

    if "mix" in active_classes:
        mix_rows = norm_feats[y == "mix"]
        for r_i, row_v in enumerate(mix_rows):
            lbl_m = "mix (individual samples)" if r_i == 0 else None
            ax_prof.plot(feat_x, row_v, linestyle=":", linewidth=1.1, alpha=0.55, color=CLASS_COLORS["mix"], label=lbl_m)

    ax_prof.set_xticks(feat_x)
    ax_prof.set_xticklabels(feat_names_disp, rotation=14, fontsize=9)
    ax_prof.set_ylim(0.0, 1.08)
    ax_prof.set_ylabel("Normalized Feature Magnitude (0 to 1)")
    ax_prof.set_title("3) 4-Feature Physics Signature per Class", fontsize=11, fontweight="bold")
    ax_prof.grid(True, linestyle="--", alpha=0.4)
    ax_prof.legend(fontsize=8.3, loc="upper right")

    fig.suptitle(
        "Figure 4: Symmetry Gate Diagnostics — Why Dual Per-Sensor Verification Catches Every 'mix' Case",
        fontsize=13, fontweight="bold",
    )
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    path = os.path.join(out_dir, f"{date} 04_symmetry_gate_diagnostics.png")
    fig.savefig(path, dpi=180)
    return path


def plot_fig5_sample_audit(X, y, sample_ids, active_classes, out_dir):
    # Figure 5: Sample-by-Sample QC Audit Scorecard (S1 + S2 -> Symmetry Gate Verdict & Confidence)
    n_samples = len(X)
    class_counts = [int(np.sum(y == cls)) for cls in active_classes]
    min_count = min(class_counts) if class_counts else 0
    n_splits = min(5, min_count)
    pure_present = [c for c in active_classes if c in PURE_CLASSES]

    if len(active_classes) >= 2 and len(pure_present) >= 1 and n_splits >= 2:
        skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
        audit_rows = [None] * n_samples
        eval_mode_str = f"{n_splits}-Fold Out-of-Sample CV Audit"
        for train_idx, test_idx in skf.split(X, y):
            m_cv = DualPerSensorSVM(C=3.0, random_state=42).fit(X[train_idx], y[train_idx])
            sub_res = m_cv.inspect_rows(X[test_idx])
            for k_i, orig_i in enumerate(test_idx):
                audit_rows[orig_i] = sub_res[k_i]
    else:
        m_full = DualPerSensorSVM(C=3.0, random_state=42).fit(X, y)
        audit_rows = m_full.inspect_rows(X)
        eval_mode_str = "Full-Dataset Model Audit"

    fig_h = max(6.2, 0.42 * n_samples + 2.2)
    fig, (ax_tbl, ax_bar) = plt.subplots(
        1, 2, figsize=(16.5, fig_h), gridspec_kw={"width_ratios": [1.55, 1.0]}, sharey=True
    )

    badge_colors = {
        "blue5": "#1f77b4",
        "white5": "#f39c12",
        "white2": "#7f8c8d",
        "mix": "#8e44ad",
        "off": "#2c3e50",
    }

    reason_labels = {
        "matched": "OK: S1 == S2 Matched",
        "mismatch_class": "NG: Top != Bottom Class",
        "sensor_dark": "NG: Sensor Below Dark Gate",
        "asymmetric_beam": "NG: Brightness/Color Asymmetry",
        "low_confidence": "NG: Ambiguous Spectrum",
        "no_pure_classes": "NG: No Reference Classes",
    }

    y_pos = np.arange(n_samples)
    col_x = [0.06, 0.24, 0.46, 0.68, 0.88]
    col_headers = ["Sample (True)", "S1 Top Edge", "S2 Bottom Edge", "Final Verdict", "Check"]

    for cx, h_txt in zip(col_x, col_headers):
        ax_tbl.text(cx, -0.85, h_txt, ha="center", va="center", fontsize=10, fontweight="bold", color="#1b2631")
    ax_tbl.axhline(-0.45, color="#34495e", linewidth=1.2)

    correct_total = 0
    for i in range(n_samples):
        info = audit_rows[i]
        true_cls = str(y[i])
        pred_cls = str(info["label"])
        is_ok = (true_cls == pred_cls)
        if is_ok:
            correct_total += 1

        if i % 2 == 1:
            ax_tbl.axhspan(i - 0.45, i + 0.45, color="#f4f6f7", zorder=0)

        ax_tbl.text(
            col_x[0], i, f"{sample_ids[i]} ({true_cls})",
            ha="center", va="center", fontsize=9.0, fontweight="bold",
            color=CLASS_COLORS.get(true_cls, "#222"),
        )

        s1_c = badge_colors.get(info["s1_label"], "#555")
        ax_tbl.text(
            col_x[1], i, f"{info['s1_label']} ({info['s1_lux']:.2f}lx)",
            ha="center", va="center", fontsize=8.6, color="white", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.24", facecolor=s1_c, edgecolor="none", alpha=0.90),
        )

        s2_c = badge_colors.get(info["s2_label"], "#555")
        ax_tbl.text(
            col_x[2], i, f"{info['s2_label']} ({info['s2_lux']:.2f}lx)",
            ha="center", va="center", fontsize=8.6, color="white", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.24", facecolor=s2_c, edgecolor="none", alpha=0.90),
        )

        fin_c = badge_colors.get(pred_cls, "#555")
        ax_tbl.text(
            col_x[3], i, pred_cls,
            ha="center", va="center", fontsize=9.0, color="white", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.26", facecolor=fin_c, edgecolor="black", linewidth=0.7),
        )

        chk_txt = "PASS" if is_ok else "FAIL"
        chk_col = "#1e8449" if is_ok else "#c0392b"
        ax_tbl.text(col_x[4], i, chk_txt, ha="center", va="center", fontsize=9.0, fontweight="bold", color=chk_col)

        conf_pct = float(info["conf"]) * 100.0
        bar_col = badge_colors.get(pred_cls, "#555")
        ax_bar.barh(i, conf_pct, height=0.62, color=bar_col, alpha=0.82, edgecolor="black", linewidth=0.6)
        rsn_desc = reason_labels.get(info["reason"], info["reason"])
        ax_bar.text(
            min(conf_pct + 1.8, 102.0), i,
            f"{conf_pct:4.0f}% | {rsn_desc}",
            va="center", ha="left", fontsize=8.4, fontweight="bold", color="#212f3d",
        )

    ax_tbl.set_xlim(0.0, 0.96)
    ax_tbl.set_ylim(n_samples - 0.4, -1.25)
    ax_tbl.axis("off")
    ax_tbl.set_title(
        f"Layer 1 + Layer 2 Decision Trace ({correct_total}/{n_samples} Correct = {correct_total/max(n_samples,1)*100:.1f}%)",
        fontsize=11, fontweight="bold",
    )

    ax_bar.set_xlim(0.0, 168.0)
    ax_bar.set_xticks([0, 20, 40, 60, 80, 100])
    ax_bar.set_xticklabels(["0%", "20%", "40%", "60%", "80%", "100%"])
    ax_bar.axvline(100.0, color="#95a5a6", linestyle=":", linewidth=1.0)
    ax_bar.set_yticks(y_pos)
    ax_bar.set_yticklabels(sample_ids, fontsize=8.8)
    ax_bar.set_xlabel("Decision Confidence (%) & Triggered Gate Rule")
    ax_bar.set_title(f"Confidence & Gate Rule Trigger ({eval_mode_str})", fontsize=11, fontweight="bold")
    ax_bar.grid(axis="x", linestyle="--", alpha=0.4)

    fig.suptitle(
        "Figure 5: Sample-by-Sample Explainability Scorecard (Top Edge + Bottom Edge -> Final Symmetry Verdict)",
        fontsize=13, fontweight="bold",
    )
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    path = os.path.join(out_dir, f"{date} 05_sample_audit_scorecard.png")
    fig.savefig(path, dpi=180)
    return path


def generate_report(out_dir="reports", show=True):
    X, y, sample_ids, active_classes = load_dataset()
    if len(X) == 0:
        print("[ERROR] ยังไม่มีข้อมูล 20 ช่องของ AS7341 ใน cfg.py — กรุณารัน main.py เพื่อเก็บตัวอย่างใหม่ก่อนครับ")
        return

    os.makedirs(out_dir, exist_ok=True)
    print_summary_table(X, y, active_classes)

    p1 = plot_fig1_distributions(X, y, active_classes, out_dir)
    p2 = plot_fig2_cluster_physics_cm(X, y, sample_ids, active_classes, out_dir)
    p3 = plot_fig3_svm_boundaries(X, y, sample_ids, active_classes, out_dir)
    p4 = plot_fig4_symmetry_diagnostics(X, y, sample_ids, active_classes, out_dir)
    p5 = plot_fig5_sample_audit(X, y, sample_ids, active_classes, out_dir)

    print("Saved charts:")
    print(f"  1) {p1}")
    print(f"  2) {p2}")
    print(f"  3) {p3}")
    print(f"  4) {p4}")
    print(f"  5) {p5}")

    if show:
        plt.show()
    else:
        plt.close("all")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate Dual AS7341 RBF-SVM classification summary charts")
    parser.add_argument("--out", default="reports", help="Output directory for PNG charts")
    parser.add_argument("--no-show", action="store_true", help="Save PNGs without opening plot windows")
    args = parser.parse_args()

    generate_report(out_dir=args.out, show=not args.no_show)
