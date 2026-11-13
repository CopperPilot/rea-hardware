import argparse
import json

from . import DEFAULT_OUT, run_all


def main():
    ap = argparse.ArgumentParser(description="Run vehicle dynamic events (d1, d2, d3, d4, d7, d8, d9, d10)")
    ap.add_argument("events", nargs="*", default=["d1", "d2", "d3", "d4", "d7", "d8", "d9", "d10"])
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--params", default="rough_scooter")
    ap.add_argument("--d7-speeds", default="10,20,30,40")
    ap.add_argument("--band", action="store_true", help="also run the tyre-band corners (soft/low, stiff/high, wet)")
    ap.add_argument("--solo-only", action="store_true", help="skip the 2-up D7 runs")
    a = ap.parse_args()
    res = run_all(a.events, a.out, a.params, tuple(float(s) for s in a.d7_speeds.split(",")), band=a.band,
                  two_up=not a.solo_only)
    for k, v in res.items():
        print(k, "PASS" if v["pass"] else "FAIL", json.dumps(v.get("checks"), default=bool))


if __name__ == "__main__":
    main()
