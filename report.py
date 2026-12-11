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
from matplotlib.patches import Patch
from hexss.pyconfig import Config
from sklearn.decomposition import PCA
from sklearn.metrics import accuracy_score, confusion_matrix
from sklearn.model_selection import StratifiedKFold
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

from model_core import (
    ALL_CLASSES,
    DualPerSensorSVM,
    N_CH,
    PURE_CLASSES,
    check_sample_sanity,
    extract_single_sensor_features,
)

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

date = datetime.now().strftime("%y%m%d-%H%M%S")


def load_dataset():
    c = Config()
    X, y, active_classes = [], [], []
    skipped_legacy = 0
    sanity_alerts = []

    for cls_name in CLASSES:
        samples = getattr(c, cls_name, None) or []
        valid_rows = []
        for row_idx, row in enumerate(samples):
            if len(row) == len(FEATURE_NAMES):
                vals = [float(v) for v in row]
                valid_rows.append(vals)
                for msg in check_sample_sanity(vals, cls_name):
                    sanity_alerts.append(f"  - {cls_name}[{row_idx}]: {msg}")
            else:
                skipped_legacy += 1
        if len(valid_rows) > 0:
            active_classes.append(cls_name)
            X.extend(valid_rows)
            y.extend([cls_name] * len(valid_rows))

    if skipped_legacy > 0:
        print(f"[WARN] Skipped {skipped_legacy} row(s) that did not match {len(FEATURE_NAMES)} AS7341 features.")

    if sanity_alerts:
        print("\n================ [คำเตือน] ตรวจพบตัวอย่างที่อาจกดสลับคลาส ================")
        for alert in sanity_alerts:
            print(alert)
        print("===========================================================================\n")

    return np.array(X, dtype=float), np.array(y, dtype=object), active_classes


def print_summary_table(X, y, active_classes):
    for s_idx, prefix in [(0, "Sensor 1 (SDA:4, SCL:5)"), (1, "Sensor 2 (SDA:6, SCL:7)")]:
        offset = s_idx * N_CH
        cols = FEATURE_NAMES[offset : offset + N_CH]
        print(f"\n================ {prefix} Summary (Mean ± SD) ================")
        header = f"{'Class':<8} {'N':>4} | " + " | ".join(f"{f:>13}" for f in cols)
        print(header)
        print("-" * len(header))
        for cls in active_classes:
            sub = X[y == cls]
            stats = " | ".join(
                f"{sub[:, offset + i].mean():6.1f}±{sub[:, offset + i].std():5.1f}"
                for i in range(N_CH)
            )
            print(f"{cls:<8} {len(sub):>4} | {stats}")
        print("=" * len(header))
    print()


def evaluate_dual_svm_cv(X, y, active_classes):
    """ประเมินความแม่นยำด้วย Stratified K-Fold CV บนโมเดล DualPerSensorSVM ตัวจริง"""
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
        acc = accuracy_score(y, y_pred) * 100.0
        title = f"Confusion Matrix — Dual RBF-SVM ({n_splits}-Fold CV | Acc: {acc:.1f}%)"
    else:
        model = DualPerSensorSVM(C=3.0, random_state=42).fit(X, y)
        y_pred = model.predict(X)
        acc = accuracy_score(y, y_pred) * 100.0
        title = f"Confusion Matrix — Dual RBF-SVM (Train | Acc: {acc:.1f}%)"
    return y_pred, title


def plot_fig1_distributions(X, y, active_classes, out_dir):
    fig, axes = plt.subplots(2, 1, figsize=(16, 10.5), sharey=False)
    xtick_labels = [lbl for _, lbl in SENSOR_CHANNELS]
    n_cls = len(active_classes)
    group_width = 0.78
    box_w = group_width / max(n_cls, 1)

    sensor_configs = [
        (axes[0], "Sensor 1 — AS7341 (SDA:4, SCL:5) — 10-Channel Distributions", 0),
        (axes[1], "Sensor 2 — AS7341 (SDA:6, SCL:7) — 10-Channel Distributions", N_CH),
    ]

    for ax, title, offset_idx in sensor_configs:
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
                    meanprops=dict(marker="D", markerfacecolor="white", markeredgecolor="black", markersize=4.5),
                    medianprops=dict(color="black", linewidth=1.3),
                    flierprops=dict(marker="o", markersize=3.5, markerfacecolor=color, alpha=0.6),
                )
                for patch in bp["boxes"]:
                    patch.set_facecolor(color)
                    patch.set_alpha(0.75)

        ax.set_title(title, fontsize=12, fontweight="bold")
        ax.set_xticks(range(N_CH))
        ax.set_xticklabels(xtick_labels, fontsize=10)
        ax.set_xlabel("AS7341 Spectral Channel / Wavelength (nm)")
        ax.set_ylabel("Raw Counts")
        ax.grid(axis="y", linestyle="--", alpha=0.45)

        legend_handles = [
            Patch(facecolor=CLASS_COLORS.get(cls, "#333"), alpha=0.75, edgecolor="black", label=f"{cls} (N={np.sum(y == cls)})")
            for cls in active_classes
        ]
        ax.legend(handles=legend_handles, loc="upper left", fontsize=9)

    fig.suptitle("Figure 1: AS7341 10-Channel Distributions (Box = IQR, Line = Median, Diamond = Mean)", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    path = os.path.join(out_dir, f"{date} 01_sensor_distributions.png")
    fig.savefig(path, dpi=180)
    return path


def plot_fig2_cluster_physics_cm(X, y, active_classes, out_dir):
    fig, axes = plt.subplots(2, 2, figsize=(15, 11))
    ax_pca, ax_cm = axes[0, 0], axes[0, 1]
    ax_s1, ax_s2 = axes[1, 0], axes[1, 1]

    # --- 2.1 PCA on Engineered Spectral Features (8 features: 4 per sensor) ---
    f1 = extract_single_sensor_features(X[:, :10])
    f2 = extract_single_sensor_features(X[:, 10:])
    X_eng = np.hstack([f1, f2])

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
            ax_pca.scatter(
                X_pca[mask, 0], X_pca[mask, 1],
                c=color, label=f"{cls} (N={np.sum(mask)})",
                alpha=0.8, edgecolors="k", linewidths=0.5, s=58
            )
            cx, cy = X_pca[mask, 0].mean(), X_pca[mask, 1].mean()
            ax_pca.scatter(cx, cy, c=color, marker="X", s=160, edgecolors="black", linewidths=1.2, zorder=6)

        ax_pca.set_title("2D PCA on Dual Spectral Ratio Features (8 Engineered Features)", fontsize=11, fontweight="bold")
        ax_pca.set_xlabel(f"PC1 ({var[0]:.1f}% variance)")
        ax_pca.set_ylabel(f"PC2 ({var[1]:.1f}% variance)")
        ax_pca.grid(True, linestyle="--", alpha=0.4)
        ax_pca.legend(fontsize=9)
    else:
        ax_pca.text(0.5, 0.5, "Need at least 2 samples for PCA", ha="center", va="center")

    # --- 2.2 Confusion Matrix (DualPerSensorSVM) ---
    y_pred, cm_title = evaluate_dual_svm_cv(X, y, active_classes)
    labels_for_cm = list(active_classes)
    if "mix" in y_pred and "mix" not in labels_for_cm:
        labels_for_cm.append("mix")

    cm = confusion_matrix(y, y_pred, labels=labels_for_cm)
    im = ax_cm.imshow(cm, interpolation="nearest", cmap="Blues")
    fig.colorbar(im, ax=ax_cm, fraction=0.046, pad=0.04)
    ax_cm.set_title(cm_title, fontsize=11, fontweight="bold")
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
                fontsize=9, fontweight="bold"
            )

    # --- 2.3 & 2.4 Physical Space: BlueRatio vs Clear ---
    for ax, title, feats, clears in [
        (ax_s1, "Physical Space — Sensor 1 (Blue Ratio vs Clear)", f1, X[:, 8]),
        (ax_s2, "Physical Space — Sensor 2 (Blue Ratio vs Clear)", f2, X[:, 18]),
    ]:
        for cls in active_classes:
            mask = (y == cls)
            ax.scatter(
                feats[mask, 1], clears[mask],
                c=CLASS_COLORS.get(cls, "#333"),
                label=cls, alpha=0.82, edgecolors="k", linewidths=0.5, s=58
            )
        ax.set_title(title, fontsize=11, fontweight="bold")
        ax.set_xlabel("Blue Spectral Ratio: (F2_445 + F3_480) / Sum(F2..F8)")
        ax.set_ylabel("Clear Broadband Intensity (Raw Counts)")
        ax.grid(True, linestyle="--", alpha=0.4)
        ax.legend(fontsize=9)

    fig.suptitle("Figure 2: Engineered Feature Clusters, Dual RBF-SVM Accuracy & Spectral Space", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    path = os.path.join(out_dir, f"{date} 02_cluster_physics_cm.png")
    fig.savefig(path, dpi=180)
    return path


def plot_fig3_svm_boundaries(X, y, active_classes, out_dir):
    """
    Figure 3: แสดงเขตการตัดสินใจ (2D Decision Boundary) ของ RBF-SVM แยกรายหัวเซนเซอร์ (S1 ขอบบน / S2 ขอบล่าง)
    บนระนาบ BlueRatio (แกนนอน) vs LogClear (แกนตั้ง) พร้อมเส้นกั้นไฟดับ (Dark Gate)
    """
    fig, axes = plt.subplots(1, 2, figsize=(16, 6.8), sharey=False)

    pure_mask = np.isin(y, PURE_CLASSES)
    pure_classes = [c for c in PURE_CLASSES if np.any(y == c)]

    sensor_views = [
        (axes[0], "Sensor 1 (USB-C Top Edge) — RBF-SVM Decision Regions", X[:, :10]),
        (axes[1], "Sensor 2 (USB-C Bottom Edge) — RBF-SVM Decision Regions", X[:, 10:]),
    ]

    for ax, title, raw10 in sensor_views:
        feats = extract_single_sensor_features(raw10)
        clears = raw10[:, 8]

        x_vals = feats[:, 1]  # BlueRatio
        y_vals = feats[:, 0]  # LogClear = ln(1 + Clear)

        x_min, x_max = max(0.0, float(np.min(x_vals)) - 0.12), min(1.0, float(np.max(x_vals)) + 0.12)
        y_min, y_max = 0.0, max(float(np.max(y_vals)) + 0.65, 5.5)

        pos_clears = clears[pure_mask & (clears > 5)] if np.any(pure_mask) else clears[clears > 5]
        dark_thr = float(max(12.0, np.min(pos_clears) * 0.38)) if len(pos_clears) > 0 else 15.0
        dark_log_y = float(np.log1p(dark_thr))

        if len(pure_classes) >= 2:
            X_2d = np.column_stack([x_vals[pure_mask], y_vals[pure_mask]])
            y_2d = y[pure_mask]
            min_cnt = min(int(np.sum(y_2d == c)) for c in pure_classes)
            if min_cnt >= 2:
                clf_2d = make_pipeline(
                    StandardScaler(),
                    SVC(kernel="rbf", C=3.0, gamma="scale", class_weight="balanced", random_state=42),
                )
            else:
                clf_2d = make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=1))
            clf_2d.fit(X_2d, y_2d)

            xx, yy = np.meshgrid(
                np.linspace(x_min, x_max, 220),
                np.linspace(y_min, y_max, 220),
            )
            grid_pred = clf_2d.predict(np.c_[xx.ravel(), yy.ravel()]).reshape(xx.shape)
            cls_to_int = {c: idx for idx, c in enumerate(pure_classes)}
            zz = np.vectorize(lambda s: cls_to_int[s])(grid_pred).astype(float)

            cmap_bg = ListedColormap([CLASS_COLORS[c] for c in pure_classes])
            ax.contourf(
                xx, yy, zz,
                levels=np.arange(-0.5, len(pure_classes), 1.0),
                cmap=cmap_bg, alpha=0.22,
            )
            ax.contour(
                xx, yy, zz,
                levels=np.arange(-0.5, len(pure_classes), 1.0),
                colors="#333333", linewidths=0.9, linestyles="--", alpha=0.55,
            )

        ax.axhspan(0.0, dark_log_y, color="#2c3e50", alpha=0.14, zorder=2)
        ax.axhline(dark_log_y, color="#c0392b", linestyle="-.", linewidth=1.4, zorder=3,
                   label=f"Dark Gate (Clear < {dark_thr:.0f} -> off/mix)")

        for cls in active_classes:
            mask = (y == cls)
            marker = "P" if cls == "mix" else "o"
            size = 72 if cls == "mix" else 62
            ax.scatter(
                x_vals[mask], y_vals[mask],
                c=CLASS_COLORS.get(cls, "#333"),
                marker=marker, s=size, alpha=0.9,
                edgecolors="black", linewidths=0.7, zorder=5,
                label=f"{cls} (N={np.sum(mask)})",
            )

        ax.set_xlim(x_min, x_max)
        ax.set_ylim(y_min, y_max)
        ax.set_title(title, fontsize=11.5, fontweight="bold")
        ax.set_xlabel("Blue Spectral Ratio: (F2_445 + F3_480) / Sum(F2..F8)")
        ax.set_ylabel("Log Brightness: ln(1 + Clear)")

        ax_right = ax.twinx()
        ax_right.set_ylim(y_min, y_max)
        ref_clears = [0, 15, 40, 100, 250, 600, 1500]
        valid_ticks = [np.log1p(v) for v in ref_clears if y_min <= np.log1p(v) <= y_max]
        valid_lbls = [str(v) for v in ref_clears if y_min <= np.log1p(v) <= y_max]
        ax_right.set_yticks(valid_ticks)
        ax_right.set_yticklabels(valid_lbls, fontsize=8.5, color="#555")
        ax_right.set_ylabel("Raw Clear Counts (approx)", fontsize=9, color="#555")

        ax.grid(True, linestyle="--", alpha=0.38)
        ax.legend(loc="lower right", fontsize=8.8)

    fig.suptitle(
        "Figure 3: Per-Sensor RBF-SVM Decision Boundaries + Symmetry Gate (Top & Bottom USB-C Edges must match)",
        fontsize=12.5, fontweight="bold",
    )
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    path = os.path.join(out_dir, f"{date} 03_model_explainability.png")
    fig.savefig(path, dpi=180)
    return path


def generate_report(out_dir="reports", show=True):
    X, y, active_classes = load_dataset()
    if len(X) == 0:
        print("[ERROR] ยังไม่มีข้อมูล 20 ช่องของ AS7341 ใน cfg.py — กรุณารัน main.py เพื่อเก็บตัวอย่างใหม่ก่อนครับ")
        return

    os.makedirs(out_dir, exist_ok=True)
    print_summary_table(X, y, active_classes)

    p1 = plot_fig1_distributions(X, y, active_classes, out_dir)
    p2 = plot_fig2_cluster_physics_cm(X, y, active_classes, out_dir)
    p3 = plot_fig3_svm_boundaries(X, y, active_classes, out_dir)

    print("Saved charts:")
    print(f"  1) {p1}")
    print(f"  2) {p2}")
    print(f"  3) {p3}")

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
