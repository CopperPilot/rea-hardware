"""Optional CalculiX cross-check (skipped when ccx is not installed)."""

import pytest

from rea_hardware.vehicle.structure import ccx

pytestmark = pytest.mark.skipif(ccx.find_ccx() is None, reason="CalculiX (ccx) not installed")


def test_portal_frame_vs_calculix(tmp_path):
    r = ccx.portal_crosscheck(tmp_path)
    assert r["ok"], r.get("reason")
    # CalculiX expands B32R beams into C3D20R bricks: ~1 % stiffer in plain bending (measured on a cantilever)
    # plus finite-size rigid knots at the frame corners, so its static answers are a few percent stiffer.
    assert abs(r["sway_err"]) < 0.06
    assert abs(r["mid_err"]) < 0.06
    assert all(abs(e) < 0.03 for e in r["freq_err"])
