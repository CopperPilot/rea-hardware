import argparse
from pathlib import Path

from .run import DEFAULT_OUT, run, videos

ap = argparse.ArgumentParser(prog="python -m rea_hardware.vehicle.battery")
ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
ap.add_argument("--no-video", action="store_true")
ap.add_argument("--videos-only", action="store_true", help="re-render the videos from results.json + h5")
ap.add_argument("--quick", action="store_true", help="coarse CAD and short thermal runs (smoke test)")
ap.add_argument("--layout", choices=("slab", "truss"), default="slab", help="slab: phase-1b flat pack (default)")
a = ap.parse_args()
if a.videos_only:
    videos(a.out)
else:
    run(a.out, video=not a.no_video, quick=a.quick, layout=a.layout)
