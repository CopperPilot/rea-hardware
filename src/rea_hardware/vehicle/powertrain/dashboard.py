"""Animated dashboard MP4 per event: replay.h5 -> matplotlib (Agg, blitted) -> ffmpeg.

Panels: speed (with the cycle trace), battery power, SoC, pack voltage, pack current, motor+inverter efficiency
map with the moving operating point, and one small multiple per temperature with its DESIGN.md limit.
Colours follow the dataviz reference palette (light surface, one hue per single-series chart, status red only
for limits, always with a text label).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
SERIES = "#2a78d6"  # slot 1
SERIES2 = "#eb6834"  # slot 2 (regen / second series)
CRITICAL = "#d03b3b"
GOOD = "#0ca30c"
SEQ_BLUE = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf",
            "#1c5cab", "#184f95", "#104281", "#0d366b"]

TEMP_PANELS = [
    ("t_cell_hot", "Cells (hot spot)", 55.0),
    ("t_winding", "Motor winding", 150.0),
    ("t_magnet", "Magnets (rotor)", 120.0),
    ("t_junction", "Inverter junction", 125.0),
    ("t_gearbox", "Gearbox oil", 120.0),
]

TITLES = {
    "D1_accel": "D1  Acceleration: 0-40 km/h, 1-up, 25 °C",
    "D5_endurance": "D5  Endurance: ~22 km WOT laps, 2-up (280 kg), 45 °C ambient",
    "D6_range": "D6  Range: Indian Driving Cycle (IDC) repeated, 1-up, 25 °C",
    "D11_hill_start": "D11  Hill start: 16° at GVW 280 kg",
    "D12_top_speed": "D12  Top speed: flat, 1-up, 25 °C",
}
DURATION_S = {"D1_accel": 12, "D5_endurance": 40, "D6_range": 45, "D11_hill_start": 12, "D12_top_speed": 20}


def load(h5_path: Path) -> tuple[dict, dict]:
    import h5py

    with h5py.File(h5_path, "r") as f:
        ch = {k: f["channels"][k][()] for k in f["channels"]}
        metrics = json.loads(f.attrs["metrics"])
    return ch, metrics


def _style(ax, title: str, unit: str):
    ax.set_facecolor(SURFACE)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(AXIS)
    ax.tick_params(colors=MUTED, labelsize=9, length=3)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_title(f"{title}", loc="left", fontsize=11, color=INK, pad=4)
    if unit:
        ax.set_ylabel(unit, fontsize=9, color=INK2)


def _time_axis(t: np.ndarray) -> tuple[np.ndarray, str]:
    if t[-1] > 3 * 3600:
        return t / 3600.0, "time [h]"
    if t[-1] > 300:
        return t / 60.0, "time [min]"
    return t, "time [s]"


def eff_cmap():
    return LinearSegmentedColormap.from_list("seqblue", SEQ_BLUE)


def render(event_dir: Path, map_data: dict, fps: int = 30, duration_s: float | None = None,
           snapshots: tuple = (0.12, 0.5, 0.97), out_name: str = "dashboard.mp4", p_cap_w: float = 4700.0) -> Path:
    ch, metrics = load(event_dir / "replay.h5")
    event = metrics["event"]
    duration_s = duration_s or DURATION_S.get(event, 20)
    n_frames = int(duration_s * fps)
    t = ch["t"]
    tx, tlabel = _time_axis(t)

    # Long runs: fast channels (speed, power, current) get a rolling window so single cycles stay readable;
    # slow channels (SoC, voltage, temperatures) show the whole run.
    window = None
    if t[-1] > 1200:
        window = (10.0 if t[-1] > 3 * 3600 else 5.0) * 60.0  # seconds
    fig = plt.figure(figsize=(19.2, 10.8), dpi=100, facecolor=SURFACE)
    gs = fig.add_gridspec(3, 10, left=0.045, right=0.985, top=0.855, bottom=0.06, hspace=0.55, wspace=0.9)
    ax_v = fig.add_subplot(gs[0, 0:4])
    ax_p = fig.add_subplot(gs[0, 4:7])
    ax_soc = fig.add_subplot(gs[0, 7:10])
    ax_u = fig.add_subplot(gs[1, 0:3])
    ax_i = fig.add_subplot(gs[1, 3:6])
    ax_map = fig.add_subplot(gs[1, 6:10])
    ax_t = [fig.add_subplot(gs[2, 2 * k:2 * k + 2]) for k in range(5)]

    # ---- static layer ----------------------------------------------------------------------------------
    series_axes = []
    t_min = t / 60.0

    def ts_panel(ax, key, title, unit, scale=1.0, color=SERIES, windowed=False):
        y = ch[key] * scale
        xs = t_min if windowed else tx
        _style(ax, title + (f"  (last {window/60:.0f} min)" if windowed else ""), unit)
        ax.plot(xs, y, color=GRID, linewidth=1.2, zorder=1)
        ax.set_xlim(xs[0], xs[-1] if xs[-1] > xs[0] else 1)
        lo, hi = np.nanmin(y), np.nanmax(y)
        pad = 0.08 * (hi - lo if hi > lo else 1.0)
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_xlabel("time [min]" if windowed else tlabel, fontsize=9, color=INK2, labelpad=1)
        (line,) = ax.plot([], [], color=color, linewidth=2.0, zorder=3, animated=True)
        (dot,) = ax.plot([], [], "o", color=color, markersize=8, markeredgecolor=SURFACE, markeredgewidth=2,
                         zorder=4, animated=True)
        if windowed:
            ax.set_animated(True)  # redrawn every frame (ticks move)
        series_axes.append((ax, xs, y, line, dot, windowed))
        return ax

    win = window is not None
    has_ref = np.isfinite(ch["v_ref_kmh"]).any()
    if has_ref:
        ax_v.plot(t_min if win else tx, ch["v_ref_kmh"], color=MUTED, linewidth=1.2, linestyle=(0, (3, 2)),
                  zorder=2, label="target / cycle trace")
    ts_panel(ax_v, "v_kmh", "Vehicle speed", "km/h", windowed=win)
    vmax_plot = max(np.nanmax(ch["v_kmh"]), np.nanmax(np.nan_to_num(ch["v_ref_kmh"])), 10)
    ax_v.set_ylim(0, vmax_plot * (1.25 if has_ref else 1.08))
    if event in ("D12_top_speed", "D1_accel"):
        ax_v.axhline(70 if event == "D12_top_speed" else 40, color=MUTED, linewidth=1, linestyle=":")
    if has_ref:
        ax_v.plot([], [], color=SERIES, linewidth=2, label="simulated")
        ax_v.legend(loc="upper left", fontsize=9, frameon=False, labelcolor=INK2, ncol=2)
    ts_panel(ax_p, "p_bat", "Battery power (+ discharge, - regen)", "kW", 1e-3, windowed=win)
    ax_p.axhline(0, color=AXIS, linewidth=1)
    ts_panel(ax_soc, "soc", "State of charge", "%", 100.0)
    ts_panel(ax_u, "v_pack", "Pack voltage (16S)", "V")
    ts_panel(ax_i, "i_pack", "Pack current (+ discharge)", "A", windowed=win)
    ax_i.axhline(0, color=AXIS, linewidth=1)

    # Temperatures: one small multiple each, limit as a labelled status line.
    temp_dots = []
    t_amb = float(np.nanmin([np.nanmin(ch[k]) for k, _, _ in TEMP_PANELS]))
    for ax, (key, title, lim) in zip(ax_t, TEMP_PANELS, strict=True):
        ts_panel(ax, key, title, "°C")
        hi = max(lim + 8, np.nanmax(ch[key]) + 5)
        ax.set_ylim(t_amb - 5, hi)
        ax.axhline(lim, color=CRITICAL, linewidth=1.5, linestyle=(0, (4, 2)), zorder=2)
        ax.text(tx[0], lim, f"  limit {lim:.0f} °C", color=CRITICAL, fontsize=8.5, va="bottom", ha="left")
        temp_dots.append((ax, key, lim))

    # Efficiency map.
    _style(ax_map, "Motor + inverter efficiency (57.6 V, 80 °C winding)", "shaft torque [N m]")
    rpm, tq, eta = map_data["rpm"], map_data["torque"], map_data["eta"]
    levels = [0.5, 0.6, 0.7, 0.75, 0.8, 0.84, 0.87, 0.89, 0.91, 0.92, 0.93, 0.94]
    cf = ax_map.contourf(rpm, tq, eta, levels=levels, cmap=eff_cmap(), extend="both")
    cs = ax_map.contour(rpm, tq, eta, levels=[0.8, 0.87, 0.91, 0.93], colors=[SURFACE], linewidths=0.8)
    ax_map.clabel(cs, fmt=lambda v: f"{v*100:.0f}%", fontsize=8, colors=INK)
    ax_map.plot(rpm, map_data["envelope"], color=INK2, linewidth=1.5, label="motor envelope")
    rr = np.linspace(500, rpm[-1], 200)
    pc = np.minimum(p_cap_w / (rr * 2 * np.pi / 60), tq[-1])
    ax_map.plot(rr, pc, color=MUTED, linewidth=1.2, linestyle=(0, (3, 2)), label="4.7 kW VCU cap")
    ax_map.set_xlim(0, rpm[-1])
    ax_map.set_ylim(0, tq[-1] * 1.05)
    ax_map.set_xlabel("motor speed [rpm]", fontsize=9, color=INK2, labelpad=1)
    cb = fig.colorbar(cf, ax=ax_map, fraction=0.04, pad=0.01)
    cb.ax.tick_params(labelsize=8, colors=MUTED)
    cb.outline.set_visible(False)
    (trail,) = ax_map.plot([], [], color=SERIES2, linewidth=1.2, alpha=0.8, animated=True)
    (op_dot,) = ax_map.plot([], [], "o", color=SERIES2, markersize=10, markeredgecolor=SURFACE,
                            markeredgewidth=2, animated=True)
    ax_map.plot([], [], "o", color=SERIES2, markersize=8, label="operating point (|T|, hollow = regen)")
    ax_map.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=3, fontsize=8.5, frameon=False,
                  labelcolor=INK2, handlelength=2.0, columnspacing=1.5)
    cb.ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v*100:.0f}%"))

    # Header.
    verdict = "PASS" if metrics["pass"] else "FAIL"
    fig.text(0.045, 0.962, TITLES.get(event, event), fontsize=19, color=INK, weight="bold", va="center")
    fig.text(0.985, 0.962, f"gate: {verdict}", fontsize=15, color=GOOD if metrics["pass"] else CRITICAL,
             ha="right", va="center", weight="bold")
    shown = [m for m in metrics["marks"] if m["value"] is not None][:5]
    marks_txt = "    ".join(
        f"{'✓' if m['pass'] else ('✗' if m['pass'] is False else '·')} {m['name']}: {m['value']:.4g} {m['unit']}"
        for m in shown)
    fig.text(0.045, 0.895, marks_txt, fontsize=10, color=INK2, va="center")
    live = fig.text(0.045, 0.927, "", fontsize=12.5, color=INK, ha="left", va="center", animated=True,
                    family="DejaVu Sans Mono")

    fig.canvas.draw()
    bg = fig.canvas.copy_from_bbox(fig.bbox)

    w, h = fig.canvas.get_width_height()
    out = event_dir / out_name
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r",
         str(fps), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
         str(out)], stdin=subprocess.PIPE)
    snap_frames = {int(s * (n_frames - 1)): s for s in snapshots}
    rpm_s, tm_s = ch["motor_rpm"], ch["t_motor"]
    trail_n = max(2, int(len(t) / n_frames * 2))
    for f_i in range(n_frames):
        frac = f_i / (n_frames - 1)
        k = int(round(frac * (len(t) - 1)))
        fig.canvas.restore_region(bg)
        for ax, xs, y, line, dot, windowed in series_axes:
            if windowed:
                w_min = window / 60.0
                ax.set_xlim(xs[k] - w_min, xs[k] + 0.08 * w_min)
                k0 = int(np.searchsorted(xs, xs[k] - 1.1 * w_min))
                fig.draw_artist(ax)
            else:
                k0 = 0
            line.set_data(xs[k0: k + 1], y[k0: k + 1])
            dot.set_data([xs[k]], [y[k]])
            ax.draw_artist(line)
            ax.draw_artist(dot)
        k0 = max(0, k - trail_n * 15)
        trail.set_data(rpm_s[k0:k + 1], np.abs(tm_s[k0:k + 1]))
        op_dot.set_data([rpm_s[k]], [abs(tm_s[k])])
        regen = tm_s[k] < -0.05
        op_dot.set_markerfacecolor(SURFACE if regen else SERIES2)
        op_dot.set_markeredgecolor(SERIES2 if regen else SURFACE)
        ax_map.draw_artist(trail)
        ax_map.draw_artist(op_dot)
        tt = t[k]
        clock = f"{int(tt // 3600)}:{int(tt % 3600 // 60):02d}:{tt % 60:04.1f}"
        live.set_text(f"t {clock}   {ch['v_kmh'][k]:5.1f} km/h   {ch['x_km'][k]:6.2f} km   "
                      f"SoC {ch['soc'][k]*100:5.1f} %   {ch['p_bat'][k]/1000:5.2f} kW")
        fig.draw_artist(live)
        fig.canvas.blit(fig.bbox)
        buf = np.asarray(fig.canvas.buffer_rgba())
        proc.stdin.write(buf.tobytes())
        if f_i in snap_frames:
            plt.imsave(event_dir / f"frame_{int(snap_frames[f_i]*100):02d}.png", buf)
    proc.stdin.close()
    proc.wait()
    plt.close(fig)
    if proc.returncode:
        raise RuntimeError(f"ffmpeg failed for {event}")
    return out
