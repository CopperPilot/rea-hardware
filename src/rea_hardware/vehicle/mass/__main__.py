import argparse
from pathlib import Path

from .budget import DEFAULT_OUT, run

ap = argparse.ArgumentParser(prog="python -m rea_hardware.vehicle.mass")
ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
ap.add_argument("--no-video", action="store_true")
a = ap.parse_args()
run(a.out, video=not a.no_video)
