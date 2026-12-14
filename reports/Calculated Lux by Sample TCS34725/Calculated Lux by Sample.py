import numpy as np
import matplotlib.pyplot as plt

blue5_led = [
    (55, 236, 452, 738, 61, 295, 599, 1054),
    (55, 237, 454, 741, 60, 293, 595, 1047),
    (54, 232, 447, 730, 68, 333, 679, 1203),
    (56, 236, 452, 741, 68, 330, 663, 1151)
]
white5_led = [
    (110, 181, 201, 499, 89, 192, 237, 607),
    (111, 182, 201, 500, 88, 191, 237, 607),
    (103, 174, 193, 476, 91, 195, 238, 600),
    (119, 194, 215, 540, 75, 167, 211, 547)
]
white2_led = [
    (39, 60, 68, 168, 51, 95, 109, 275),
    (39, 61, 70, 171, 47, 89, 104, 265),
    (39, 61, 70, 171, 47, 89, 104, 264),
    (39, 61, 69, 169, 45, 84, 99, 254),
    (44, 65, 74, 188, 25, 50, 63, 169)
]
mix_led = [
    (2, 2, 2, 5, 1, 2, 1, 4),
    (43, 167, 313, 523, 10, 44, 85, 157),
    (69, 231, 412, 718, 100, 237, 317, 713),
    (25, 55, 62, 141, 109, 225, 269, 668),
    (108, 165, 182, 463, 22, 43, 49, 129),
    (59, 102, 117, 278, 90, 187, 226, 556),
    (65, 211, 364, 640, 124, 280, 361, 811),
    (120, 237, 320, 676, 87, 350, 629, 1111),
    (13, 70, 137, 217, 71, 341, 652, 1092),
    (13, 70, 137, 217, 71, 340, 649, 1086),
    (14, 75, 147, 234, 59, 278, 542, 921),
    (117, 225, 303, 646, 77, 304, 520, 885),
    (22, 49, 56, 127, 93, 196, 241, 616),
    (71, 241, 433, 749, 70, 174, 246, 582),
    (71, 241, 434, 750, 68, 169, 240, 569),
    (93, 188, 252, 534, 57, 261, 536, 1012)
]

datasets = {
    'blue5': blue5_led,
    'white5': white5_led,
    'white2': white2_led,
    'mix': mix_led,
}

labels = {
    'blue5': 'Blue 5 cd',
    'white5': 'White 5 cd',
    'white2': 'White 2.5 cd',
    'mix': 'Mix (NG part)',
}
sensor_labels = ['Sensor 1', 'Sensor 2']
X_LABEL = 'Calculated Lux [lx]'
Y_LABEL = 'Sample'
TITLE = 'Calculated Lux by Sample'

colors = {'blue5': 'tab:blue', 'white5': 'tab:gray',
          'white2': 'tab:olive', 'mix': 'tab:purple'}

SHOW_OK_RANGE = True  # True = แรเงาช่วง min-max ของกลุ่ม OK เพื่อให้เห็นว่า NG ทับทุกช่วง


def raw_sp(raw):
    return raw[0:4], raw[4:]


def rgb2lux(r, g, b, c):
    return (-0.32466 * r) + (1.57837 * g) + (-0.73191 * b)


fig, axes = plt.subplots(1, 2, figsize=(16, 6), sharey=True, sharex=True)

for s_idx, ax in enumerate(axes):
    print(f'===== {sensor_labels[s_idx]} =====')

    for y_pos, (key, data) in enumerate(datasets.items()):
        lux = np.array([rgb2lux(*raw_sp(raw)[s_idx]) for raw in data])

        offsets = np.linspace(-0.25, 0.25, len(lux)) if len(lux) > 1 else [0]
        y = y_pos + np.array(offsets)

        ax.scatter(lux, y, color=colors[key], s=60, alpha=0.85,
                   edgecolor='k', linewidth=0.5, label=labels[key])
        ax.vlines(lux.mean(), y_pos - 0.35, y_pos + 0.35,
                  color=colors[key], lw=2, linestyle='--')

        if SHOW_OK_RANGE and key != 'mix':
            ax.axvspan(lux.min(), lux.max(), color=colors[key], alpha=0.12)

        print(f'{labels[key]:14s} min={lux.min():7.1f}  max={lux.max():7.1f}  mean={lux.mean():7.1f}')

    ax.axvline(0, color='red', lw=0.8)
    ax.set_title(sensor_labels[s_idx], fontsize=13)
    ax.set_xlabel(X_LABEL)
    ax.set_yticks(range(len(datasets)))
    ax.set_yticklabels([labels[k] for k in datasets])
    ax.grid(axis='x', alpha=0.3)
    ax.legend(loc='best')

axes[0].set_ylabel(Y_LABEL)
axes[0].invert_yaxis()

fig.text(0.5, 0.005, 'Dashed line = mean value of each sample group',
         ha='center', fontsize=9, color='dimgray')
fig.suptitle(TITLE, fontsize=15)
fig.tight_layout(rect=(0, 0.03, 1, 1))
fig.savefig('lux_by_sample.png', dpi=150)
plt.show()
