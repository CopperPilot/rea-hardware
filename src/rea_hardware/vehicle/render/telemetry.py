"""Telemetry panel (matplotlib, light engineering theme, blitted per frame).

Layout, top to bottom: suspension travel bars (with the bump-stop zone and bottom-out mark), sensor readouts
(seat / helmet accelerometers), then the configured plots: full-run curves, a moving cursor, live values in the
legend, and shaded min / max bands from ghost (tyre-band) runs.
"""

from __future__ import annotations

import numpy as np

THEME = {
    "light": dict(bg="#f4f2ed", ax="#fbfaf7", fg="#25282c", grid="#dedad2", spine="#bdb7ab", band="#9aa7b4",
                  cursor="#25282c", bar_bg="#e4e0d8"),
}


class Panel:
    def __init__(self, rp, cfg, width, height, ghosts=(), slowmo=()):
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import rcParams

        rcParams["font.family"] = "DejaVu Sans"
        self.rp, self.cfg = rp, cfg
        tel = cfg.telemetry
        th = THEME.get(tel.theme, THEME["light"])
        self.th = th
        dpi = 100
        self.W, self.H = width, height
        fs = tel.font_px * 72 / dpi  # px -> pt at this dpi
        self.fs = fs
        self.fig = plt.figure(figsize=(width / dpi, height / dpi), dpi=dpi)
        self.fig.patch.set_facecolor(th["bg"])
        plots = tel.plots
        n = len(plots)
        top_h = 0.215 if cfg.overlays.suspension_bars else 0.06
        gap = 0.035
        avail = 0.93 - top_h - 0.05
        ph = (avail - gap * (n - 1)) / max(n, 1)
        t = rp.t
        self.t = t
        self.axes, self.cursors, self.dots, self.legends, self.series = [], [], [], [], []
        for k, plot in enumerate(plots):
            y0 = 0.05 + (n - 1 - k) * (ph + gap)
            ax = self.fig.add_axes([0.14, y0, 0.82, ph])
            ax.set_facecolor(th["ax"])
            for sp in ax.spines.values():
                sp.set_color(th["spine"])
            ax.tick_params(colors=th["fg"], labelsize=fs * 0.86, length=3)
            ax.grid(color=th["grid"], lw=0.8)
            ax.set_xlim(t[0], t[-1])
            ax.set_title(plot.title, color=th["fg"], fontsize=fs, loc="left", pad=3, fontweight="bold")
            units = sorted({c.unit for c in plot.channels if c.unit})
            ax.set_ylabel(", ".join(units), color=th["fg"], fontsize=fs * 0.86)
            ss = []
            for c in plot.channels:
                y = rp.value(c.expr)
                col = c.color or None
                if ghosts and cfg.band_from_ghosts:
                    gy = [np.where(t <= g.t[-1], np.interp(t, g.t, g.value(c.expr)), np.nan) for g in ghosts]
                    lo = np.nanmin(np.vstack([y] + gy), axis=0)  # a ghost run that ended (fell) leaves the band
                    hi = np.nanmax(np.vstack([y] + gy), axis=0)
                    ax.fill_between(t, lo, hi, color=col or th["band"], alpha=0.22, lw=0)
                ln, = ax.plot(t, y, color=col, lw=1.9, label=c.label)
                d, = ax.plot([t[0]], [y[0]], "o", color=ln.get_color(), ms=6, zorder=5)
                ss.append((y, c, ln))
                self.dots.append((d, y))
            for v, lab in plot.hlines:
                ax.axhline(v, color="#b03a2e", lw=1.1, ls="--")
                ax.text(t[-1], v, f" {lab}", color="#b03a2e", fontsize=fs * 0.75, va="bottom", ha="right")
            if plot.ylim:
                ax.set_ylim(*plot.ylim)
            else:  # headroom for the live-value row
                lo, hi = ax.get_ylim()
                ax.set_ylim(lo, hi + 0.30 * (hi - lo))
            for w in slowmo:
                ax.axvspan(w.t0, w.t1, color="#e6d6a8", alpha=0.35, lw=0)
            if k < n - 1:
                ax.tick_params(labelbottom=False)
            else:
                ax.set_xlabel("time [s]", color=th["fg"], fontsize=fs * 0.86)
            # live values as a colour-keyed legend row under the title (monospace: fixed widths, no jitter)
            texts = []
            for j, (y, c, ln) in enumerate(ss):
                texts.append(ax.text(0.01 + j * (0.98 / max(len(ss), 1)), 0.965, "", transform=ax.transAxes,
                                     ha="left", va="top", fontsize=fs * 0.8, color=ln.get_color(),
                                     family="DejaVu Sans Mono", fontweight="bold",
                                     bbox=dict(boxstyle="round,pad=0.18", fc=th["ax"], ec="none", alpha=0.85)))
            self.legends.append((texts, ss))
            self.cursors.append(ax.axvline(t[0], color=th["cursor"], lw=1.2))
            self.axes.append(ax)
            self.series.append(ss)
        # header + suspension bars + sensor readouts
        self.header = self.fig.text(0.04, 0.975, "", color=th["fg"], fontsize=fs * 1.05, va="top", fontweight="bold")
        self.bars = []
        if cfg.overlays.suspension_bars:
            m = rp.model
            sf, sr = m["suspension"]["front"], m["suspension"]["rear"]
            specs = [("fork", "fork_travel", sf), ("rear wheel", "rear_travel", sr)]
            if "shock" in sr and "shock_travel" in rp.ch:  # the rear stop is the shock stroke (geometric MR)
                specs[1] = ("rear shock", "shock_travel", sr["shock"] | {"travel": sr["shock"]["stroke"]})
            for k, (lab, chn, s) in enumerate(specs):
                y0 = 0.905 - k * 0.05
                ax = self.fig.add_axes([0.22, y0, 0.58, 0.030])
                ax.set_xlim(0, s["travel"] * 1000 * 1.06)
                ax.set_ylim(0, 1)
                ax.axis("off")
                trav = s["travel"] * 1000
                bs = (s["travel"] - s["bumpstop_gap"]) * 1000
                ax.add_patch(_rect(0, 0, trav, 1, th["bar_bg"]))
                ax.add_patch(_rect(bs, 0, trav - bs, 1, "#f2c9c3", hatch="///"))
                ax.axvline(trav, color="#7b1d14", lw=2.2)
                bar = _rect(0, 0.15, 0, 0.7, "#2e6f9e")
                ax.add_patch(bar)
                peak = ax.axvline(0, color="#25282c", lw=1.4, ls=":")
                self.fig.text(0.04, y0 + 0.015, lab, color=th["fg"], fontsize=fs * 0.86, va="center")
                txt = self.fig.text(0.85, y0 + 0.015, "", color=th["fg"], fontsize=fs * 0.86, va="center",
                                    family="DejaVu Sans Mono")
                self.bars.append((ax, bar, peak, txt, rp.ch[chn] * 1000, bs, trav))
            self.fig.text(0.24, 0.875 - 0.05, "travel [mm]   hatched: bump-stop zone   line: full travel   dots: peak",
                          color="#6b6f75", fontsize=fs * 0.68)
        self.sensor_txt = self.fig.text(0.04, 0.79 if cfg.overlays.suspension_bars else 0.93, "", color=th["fg"],
                                        fontsize=fs * 0.86, family="DejaVu Sans Mono", va="top")
        self.fig.canvas.draw()
        self.bg = self.fig.canvas.copy_from_bbox(self.fig.bbox)
        self._peak = {}

    def frame(self, tt, header=""):
        cv = self.fig.canvas
        cv.restore_region(self.bg)
        i = int(np.clip(np.searchsorted(self.t, tt), 0, len(self.t) - 1))
        for cur, ax in zip(self.cursors, self.axes, strict=True):
            cur.set_xdata([tt, tt])
            ax.draw_artist(cur)
        for d, y in self.dots:
            d.set_data([self.t[i]], [y[i]])
            d.axes.draw_artist(d)
        for texts, ss in self.legends:
            for txt, (y, c, _) in zip(texts, ss, strict=True):
                v = y[i]
                txt.set_text(f"{c.label} {v:+6.1f}" if abs(v) >= 10 else f"{c.label} {v:+5.2f}")
                txt.axes.draw_artist(txt)
        for k, (ax, bar, peak, txt, y, bs, trav) in enumerate(self.bars):
            v = max(y[i], 0.0)
            pk = max(self._peak.get(k, 0.0), v)
            self._peak[k] = pk
            bar.set_width(v)
            bar.set_facecolor("#c0392b" if v >= bs else "#2e6f9e")
            peak.set_xdata([pk, pk])
            ax.draw_artist(bar)
            ax.draw_artist(peak)
            warn = " BOTTOM" if v >= trav else (" STOP" if v >= bs else "")
            txt.set_text(f"{v:4.0f}/{trav:.0f}{warn}")
            txt.set_color("#b03a2e" if warn else self.th["fg"])
            self.fig.draw_artist(txt)
        ch = self.rp.ch
        if self.cfg.overlays.sensors and "helmet_az" in ch:
            s = (f"seat accel    {ch['seat_az'][i] / 9.81:+5.2f} g vert  {ch['seat_ax'][i] / 9.81:+5.2f} g long\n"
                 f"helmet accel  {ch['helmet_az'][i] / 9.81:+5.2f} g vert  {ch['helmet_ax'][i] / 9.81:+5.2f} g long")
            self.sensor_txt.set_text(s)
            self.fig.draw_artist(self.sensor_txt)
        self.header.set_text(header)
        self.fig.draw_artist(self.header)
        buf = np.asarray(cv.buffer_rgba())[:, :, :3]
        return buf.copy()


def _rect(x, y, w, h, color, hatch=None):
    from matplotlib.patches import Rectangle

    return Rectangle((x, y), w, h, facecolor=color, edgecolor="#b03a2e" if hatch else "none", hatch=hatch, lw=0.0)
