"""Optional CalculiX (ccx) cross-check of the beam FEM.

CalculiX is installed user-space (no sudo) with micromamba:
    micromamba create -p /media/NG/rea-hardware/envs/ccx -c conda-forge calculix      (the build server)
    sudo apt-get install calculix-ccx                                                 (any Debian/Ubuntu; `ccx` on PATH)
    or point REA_CCX at the binary
The binary is found from $REA_CCX, then that env, then $PATH.

The cross-check writes a tube portal frame as quadratic B32R beams (PIPE section), runs a static step and a
frequency step, and compares displacements and the first frequencies with the same frame in beam.py.
CalculiX expands B32R beams into C3D20R bricks, so it carries shear flexibility and rotary inertia; small
differences in the higher modes are expected for that reason.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from . import beam as B

DEFAULT_CCX = "/media/NG/rea-hardware/envs/ccx/bin/ccx"


def find_ccx() -> str | None:
    for cand in (os.environ.get("REA_CCX"), DEFAULT_CCX, shutil.which("ccx")):
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _portal_geometry(h, L, n):
    """Corner points and per-member straight lines, n B32 elements per member."""
    lines = {"col_L": ((0, 0, 0), (0, 0, h)), "beam": ((0, 0, h), (L, 0, h)), "col_R": ((L, 0, 0), (L, 0, h))}
    return lines


def write_portal_inp(path: Path, h, L, od, t, mat: B.Material, H, P, n=8, n_modes=6):
    """Static (lateral H at left knee, vertical P at mid-beam) then *FREQUENCY step."""
    nodes: dict[tuple, int] = {}
    coords: list[tuple] = []

    def nid(x):
        key = tuple(np.round(x, 9))
        if key not in nodes:
            coords.append(key)
            nodes[key] = len(coords)
        return nodes[key]

    elems = []
    for a, b in _portal_geometry(h, L, n).values():
        a, b = np.array(a, float), np.array(b, float)
        for k in range(n):
            p0 = a + (b - a) * k / n
            p2 = a + (b - a) * (k + 1) / n
            pm = 0.5 * (p0 + p2)
            elems.append((nid(p0), nid(pm), nid(p2)))
    base = [nodes[(0.0, 0.0, 0.0)], nodes[(float(L), 0.0, 0.0)]]
    knee_l = nodes[(0.0, 0.0, float(h))]
    knee_r = nodes[(float(L), 0.0, float(h))]
    mid = nodes[(float(L / 2), 0.0, float(h))]
    out = ["*HEADING", "rea-hardware portal frame cross-check", "*NODE, NSET=NALL"]
    out += [f"{i + 1}, {x:.9g}, {y:.9g}, {z:.9g}" for i, (x, y, z) in enumerate(coords)]
    out.append("*ELEMENT, TYPE=B32R, ELSET=EALL")
    out += [f"{k + 1}, {a}, {m}, {b}" for k, (a, m, b) in enumerate(elems)]
    out += [
        "*MATERIAL, NAME=STEEL",
        "*ELASTIC",
        f"{mat.E:.6g}, {mat.nu:.4g}",
        "*DENSITY",
        f"{mat.rho:.6g}",
        "*BEAM SECTION, ELSET=EALL, MATERIAL=STEEL, SECTION=PIPE",
        f"{od / 2:.9g}, {t:.9g}",
        "0., 1., 0.",
        "*BOUNDARY",
        f"{base[0]}, 1, 6",
        f"{base[1]}, 1, 6",
        "*STEP",
        "*STATIC",
        "*CLOAD",
        f"{knee_l}, 1, {H:.9g}",
        f"{mid}, 3, {-P:.9g}",
        "*NODE PRINT, NSET=NALL",
        "U",
        "*END STEP",
        "*STEP",
        "*FREQUENCY",
        f"{n_modes}",
        "*END STEP",
    ]
    path.write_text("\n".join(out) + "\n")
    return {"knee_l": knee_l, "knee_r": knee_r, "mid": mid}


def _parse_dat(dat: Path):
    txt = dat.read_text()
    disp = {}
    block = re.search(r"displacements \(vx,vy,vz\).*?\n\n(.*?)(?:\n\s*\n|\Z)", txt, re.S)
    if block:
        for line in block.group(1).strip().splitlines():
            parts = line.split()
            if len(parts) == 4:
                disp[int(parts[0])] = np.array([float(v) for v in parts[1:]])
    freqs = []
    fb = re.search(r"E I G E N V A L U E   O U T P U T.*?MODE NO.*?\n\n(.*?)\n\n", txt, re.S)
    if fb:
        for line in fb.group(1).strip().splitlines():
            parts = line.split()
            if len(parts) >= 4:
                freqs.append(float(parts[3]))  # CYCLES/TIME
    return disp, np.array(freqs)


def rea_portal(h, L, od, t, mat, H, P, n=16, shear=True):
    sec = B.circ_tube(od, t, nu=mat.nu)
    m = B.Model()
    a = m.add_node([0, 0, 0])
    d = m.add_node([L, 0, 0])
    kl = m.add_node([0, 0, h])
    kr = m.add_node([L, 0, h])
    m.mesh_polyline([[0, 0, 0], [0, 0, h]], sec, mat, max_len=h / n, start_node=a, end_node=kl, shear=shear)
    ids = m.mesh_polyline([[0, 0, h], [L, 0, h]], sec, mat, max_len=L / n, start_node=kl, end_node=kr,
                          shear=shear)
    m.mesh_polyline([[L, 0, 0], [L, 0, h]], sec, mat, max_len=h / n, start_node=d, end_node=kr, shear=shear)
    mid = ids[len(ids) // 2]
    fixed = np.r_[6 * a + np.arange(6), 6 * d + np.arange(6)]
    F = np.zeros(m.ndof)
    F[6 * kl] = H
    F[6 * mid + 2] = -P
    r = m.solve_static(F, fixed=fixed)
    f, _ = m.solve_modal(6, fixed=fixed)
    u = r["u"]
    return {"knee_l": u[6 * kl:6 * kl + 3], "knee_r": u[6 * kr:6 * kr + 3], "mid": u[6 * mid:6 * mid + 3],
            "freqs": f}


def portal_crosscheck(workdir: Path, ccx: str | None = None, h=0.5, L=0.6, od=0.0381, t=0.002, H=800.0,
                      P=1500.0, mat_name="STKM13A"):
    """Run the cross-check; returns a dict of rea vs ccx numbers (or {'available': False, ...})."""
    ccx = ccx or find_ccx()
    if not ccx:
        return {"available": False, "reason": "ccx not found ($REA_CCX, env, PATH)"}
    mat = B.MATERIALS[mat_name]
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    ids = write_portal_inp(workdir / "portal.inp", h, L, od, t, mat, H, P)
    env = dict(os.environ, OMP_NUM_THREADS="2")
    p = subprocess.run([ccx, "-i", "portal"], cwd=workdir, capture_output=True, text=True, env=env, timeout=300)
    if p.returncode != 0 or not (workdir / "portal.dat").exists():
        return {"available": True, "ok": False, "reason": p.stdout[-2000:] + p.stderr[-2000:]}
    disp, freqs = _parse_dat(workdir / "portal.dat")
    rea = rea_portal(h, L, od, t, mat, H, P)
    out = {"available": True, "ok": True, "ccx": ccx, "case": dict(h=h, L=L, od=od, t=t, H=H, P=P, mat=mat_name)}
    for key in ("knee_l", "knee_r", "mid"):
        out[f"{key}_ccx"] = disp[ids[key]].tolist()
        out[f"{key}_rea"] = rea[key].tolist()
    out["freqs_ccx"] = freqs.tolist()
    out["freqs_rea"] = rea["freqs"].tolist()
    sway_c, sway_r = disp[ids["knee_l"]][0], rea["knee_l"][0]
    mid_c, mid_r = disp[ids["mid"]][2], rea["mid"][2]
    out["sway_err"] = float(sway_r / sway_c - 1)
    out["mid_err"] = float(mid_r / mid_c - 1)
    n = min(len(freqs), 3)
    out["freq_err"] = (rea["freqs"][:n] / freqs[:n] - 1).tolist()
    return out
