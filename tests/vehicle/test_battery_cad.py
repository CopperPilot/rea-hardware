"""Pack CAD: solids build, cell mass is the datasheet mass, mass block for the mass budget is complete."""

import numpy as np
import pytest

from rea_hardware.vehicle.battery import cad as CAD
from rea_hardware.vehicle.battery import layout as LY
from rea_hardware.vehicle.battery import run as RUN


@pytest.fixture(scope="module")
def built():
    L = LY.build()
    B = CAD.build_bodies(L, detail=False)
    return L, B, CAD.mass_properties(B)


def test_cells_mass_and_bodies(built):
    L, B, mp = built
    cells = sum(b["kg"] for b in mp["bodies"] if b["group"] == "cells")
    assert abs(cells - 224 * 0.0675) < 0.01
    assert {b.group for b in B} >= {"cells", "holder", "busbar", "enclosure", "switchgear", "bms", "connector",
                                    "mount", "cable", "pad"}


def test_mass_block(built):
    L, B, mp = built
    mb = RUN.mass_block(mp)
    assert 18.0 < mb["mass_kg"] < 28.0
    lo, hi = mb["mass_range_kg"]
    assert lo < mb["mass_kg"] < hi
    x = L.info["x"]
    assert LY.P["hv_x0"] < mb["com_mm"][0] < x["x1"] and abs(mb["com_mm"][1]) < 20
    J = np.array(mb["inertia_kgm2"])
    assert np.allclose(J, J.T, atol=1e-6) and (np.linalg.eigvalsh(J) > 0).all()
    assert all(it["basis"] in ("cad", "catalogue", "datasheet", "estimate") for it in mb["items"])
