# Pack resistance budget (TS- to TS+, 20 degC)

| Item | nominal mOhm | range mOhm | basis |
|---|---|---|---|
| cell fuse tabs + welds (2 ends per cell, 14 in parallel, 16 groups) | 2.448 | 2.219-2.790 | calc (Ni201 0.2 mm, neck 2.0 x 3.0 mm) + weld estimate |
| group-plate series links (13, 0.5 mm Cu) | 0.267 | 0.133-0.267 | calc, upper bound (centroid-to-centroid) |
| cables 25 mm2 class 5, 1.72 m in series | 1.367 | 1.186-1.367 | IEC 60228 max (lo: IACS) |
| crimp lugs + bolted joints (22) | 0.660 | 0.220-1.100 | estimate |
| maintenance plugs (4 contacts in series) | 0.800 | 0.400-1.200 | estimate (class) |
| main fuse FWX-150A | 0.698 | 0.349-0.698 | catalogue: 15.7 W at 150 A (hot); cold resistance lower |
| AIRs (2 x LEV100) | 0.700 | 0.400-1.000 | estimate (not published) |
| shunt | 0.250 | 0.250-0.250 | design value |
| HV connectors (2 x SurLok Plus 8 mm) | 0.600 | 0.200-1.000 | datasheet max 0.5 mOhm each; nominal estimate 0.3 |

**Interconnect total: 7.79 mOhm** (range 5.36-9.67); powertrain/pack.py assumes 6.0 mOhm.
Cells: 16 x DCIR / 14 = 19.31 mOhm (1 s DC, cell.py fit) or 7.09 mOhm (1 kHz ACIR, batterydesign.net). Pack total (DC): 27.10 mOhm; interconnect share 29 %.

Loss at 100 A (controller bus limit): interconnect 77.9 W, cells 193.1 W.
Loss at the IDC rms current 14.54 A: interconnect 1.65 W, cells 4.08 W.

## Per-cell fuse tab (Ni201 0.2 mm, neck 2.0 x 3.0 mm)
Neck 0.638 mOhm, body 0.283 mOhm per end. Adiabatic melt I2t 3350-6030 A2s (order of magnitude): blows in 3.3-6.0 ms at 1 kA (internal-short feed from 13 parallel cells). Steady neck temperature rise by 1-D conduction to the cell cap and plate (Ni201 k = 70 W/m K): 0.9 K at 7.1 A (100 A pack), 35 K at 45 A (datasheet max), so it does not open in service. A pack-level fault cleared by the FWX-150A loads each tab with 35 A2s, below the tab's melt I2t: selective. Pulse-test 10 tabs before release.

## Prospective bolted-fault current at the pack terminals
- acir_6.2m: 4518 A
- acir_8m: 3969 A
- dcir_16.9m: 2479 A

Littelfuse CNN150E (80 Vdc) interrupts only 2.5 kA, so the main fuse is the 250 V / 50 kA-DC Bussmann FWX-150A.
