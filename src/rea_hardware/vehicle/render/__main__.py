"""Render event replays to MP4.

    python -m rea_hardware.vehicle.render [RUN_DIR] [--events d1_acceleration,d3_skidpad,...] [--stills]

Writes <RUN_DIR>/videos/<event>.mp4 (and a montage of all of them) plus a few PNG stills for review.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from ..events.common import DEFAULT_OUT
from . import montage, render_replay

DEFAULTS = {
    "d1_acceleration": dict(slowmo=1.0, stills=(0.5, 4.0, 8.0)),
    "d3_skidpad": dict(slowmo=1.0, stills=(8.0, 16.5, 22.0)),
    "d7_speed_breaker_30kmh": dict(slowmo=0.5, t_range=(0.6, 2.8), stills=(1.45, 1.62, 1.95)),
    "d7_speed_breaker_40kmh": dict(slowmo=0.5, t_range=(0.4, 2.2), stills=(1.05, 1.25, 1.5)),
}


def _one(run_dir, name, kw):
    out = Path(run_dir) / "videos" / f"{name}.mp4"
    return render_replay(Path(run_dir) / name / "replay.h5", out, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", nargs="?", default=str(DEFAULT_OUT))
    ap.add_argument("--events", default=",".join(DEFAULTS))
    a = ap.parse_args()
    names = [n for n in a.events.split(",") if (Path(a.run_dir) / n / "replay.h5").exists()]
    with ProcessPoolExecutor(max_workers=len(names)) as ex:
        futs = {n: ex.submit(_one, a.run_dir, n, DEFAULTS.get(n, {})) for n in names}
        vids = []
        for n in names:
            mp4, stills = futs[n].result()
            vids.append(mp4)
            print(mp4, *stills, sep="\n  ")
    if len(vids) > 1:
        print(montage(vids, Path(a.run_dir) / "videos" / "phase0_montage.mp4"))


if __name__ == "__main__":
    main()
