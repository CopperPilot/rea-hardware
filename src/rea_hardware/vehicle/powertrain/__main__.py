"""CLI: run the powertrain events in parallel, write replays, metrics, a summary and dashboard videos."""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .events import DEFAULT_OUT, EVENTS, efficiency_map


def _map(out: Path) -> dict:
    path = out / "efficiency_map.npz"
    if path.exists():
        d = np.load(path)
        return {k: d[k] for k in d.files}
    m = efficiency_map()
    np.savez(path, **{k: np.asarray(v) for k, v in m.items()})
    return m


def _one(name: str, out: str, video: bool) -> dict:
    out_p = Path(out)
    t0 = time.time()
    metrics, _, _ = EVENTS[name](out_p)
    res = {"event": name, "pass": metrics["pass"], "sim_s": round(time.time() - t0, 1)}
    if video:
        from .dashboard import render

        t1 = time.time()
        res["video"] = str(render(out_p / name, _map(out_p)))
        res["render_s"] = round(time.time() - t1, 1)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rea_hardware.vehicle.powertrain")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--events", default=",".join(EVENTS))
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--jobs", type=int, default=5)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    _map(out)  # build once before the pool
    names = [n for n in a.events.split(",") if n]
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(_one, names, [str(out)] * len(names), [not a.no_video] * len(names)))
    summary = {}
    for r in results:
        m = json.loads((out / r["event"] / "metrics.json").read_text())
        summary[r["event"]] = {**r, "marks": m["marks"], "info": m["info"]}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    for r in results:
        print(f"{r['event']:16s} {'PASS' if r['pass'] else 'FAIL'}  sim {r['sim_s']} s  {r.get('video', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
