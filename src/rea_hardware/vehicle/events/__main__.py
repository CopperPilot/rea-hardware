import argparse
import json

from . import DEFAULT_OUT, run_all


def main():
    ap = argparse.ArgumentParser(description="Run vehicle dynamic events (phase 0: d1, d3, d7)")
    ap.add_argument("events", nargs="*", default=["d1", "d3", "d7"])
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--params", default="rough_scooter")
    ap.add_argument("--d7-speeds", default="10,20,30,40")
    a = ap.parse_args()
    res = run_all(a.events, a.out, a.params, tuple(float(s) for s in a.d7_speeds.split(",")))
    for k, v in res.items():
        print(k, "PASS" if v["pass"] else "FAIL", json.dumps(v.get("checks")))


if __name__ == "__main__":
    main()
