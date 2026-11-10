# Pack layout and clearances (phase-1 frame floor bay)

- **Cells:** 224 x Molicel P45B, 16S14P, lying across the vehicle (axis y) in three slabs A (left) / B / C (right) of 70.45 mm, hex pitch 22.2 mm, 5 rows of 16/15 (+ a 6th row of 8 cells in slab A under the lid hump). Spare positions: {'A': 2, 'B': 8, 'C': 8} (B / C top-row ends = cable channel; A / C top-row front positions removed under the front upper-cross gussets).
- **Segments (FS-Rules 2026 EV 5.3.2: <= 120 V, <= 6 MJ, <= 12 kg):** A: G1-G6 84 cells, 25.2 V max, 5.72 MJ, 5.67 kg OK; B: G7-G11 70 cells, 21.0 V max, 4.76 MJ, 4.73 kg OK; C: G12-G16 70 cells, 21.0 V max, 4.76 MJ, 4.73 kg OK. Whole pack 15.24 MJ.
- **Series path:** A runs front->rear (G1- = PACK- at the front), B rear->front, C front->rear (G16+ = PACK+ at the rear). Groups are 14-cell bands across the slab height; adjacent groups alternate polarity so one copper plate on a face joins G(n)+ to G(n+1)-. Segment ends go to two 2-pole maintenance plugs in the HV bay (MSD1 = PACK- and G6+/G7-; MSD2 = G11+/G12- and G16+); front-end terminals reach the HV bay through 25 mm2 cables in the top-row channel and the hump.
- **Envelope (vehicle coordinates, mm):** tub x 547.7..911.9, |y| <= 113.28, z 222.0..326.25; lid flange |y| <= 119.3, lid top z 330.25; hump x 615.0..820.5 to z 347.98; notch x 843.5..880.0 |y| > 100.0 z > 310.0; HV bay x 465.0..547.7 |y| <= 100.0 z 232.0..330.25, tower to x 518.0 z 390.0. Overall 447 x 239 x 168 mm.
- **Mass:** 22.09 kg (range 20.96-23.85), CoM [707.1, 2.4, 279.0] mm (frame_p1.yaml placeholder: 25 kg at [690, 0, 292]).

## Clearances to the frame (every tube and gusset plate of frame_p1.yaml rev 4, sampled at 1 mm)

Required: 5.0 mm static + 0.54 mm rubber-mount travel (1 g sag + S11 3 g vertical bump, 4 x 300 kN/m) = **5.54 mm**. Minimum found: **5.79 mm** -> PASS.

| item | clearance mm | nearest frame part | point (mm) |
|---|---|---|---|
| tub_front | 5.79 | G-fl_L-lower_chord_L | [913.0, 120.5, 247.4] |
| lid_rear | 6.00 | G-fu_L-upper_cross_front | [849.9, 117.4, 334.2] |
| tub_rear | 6.18 | pack_cross_rear | [560.0, 112.4, 203.1] |
| hump | 6.90 | upper_cross_front | [840.0, 112.6, 350.0] |
| hv_bay | 7.05 | upper_cross_rear | [540.0, 99.6, 350.0] |
| lid_notch | 7.35 | upper_cross_front | [840.0, 99.6, 350.0] |
| hv_tower | 9.30 | upper_cross_rear | [540.0, 99.6, 350.0] |
| segment_wall_AB | 9.75 | upper_cross_front | [840.0, 37.2, 350.0] |
| segment_wall_BC | 9.75 | upper_cross_front | [840.0, -37.2, 350.0] |
| holder_A+y | 10.37 | G-fu_L-upper_cross_front | [850.4, 110.1, 333.4] |
| holder_C-y | 10.37 | G-fu_R-upper_cross_front | [850.4, -110.1, 333.4] |
| tub_notch_mid | 10.81 | G-fu_L-upper_cross_front | [849.7, 109.2, 334.4] |
| holder_A+y_2 | 10.82 | G-fl_L-lower_chord_L | [911.2, 120.9, 245.8] |
| holder_C-y_2 | 10.82 | G-fl_R-lower_chord_R | [911.2, -120.9, 245.8] |
| cells (worst: cell 15) | 10.91 | G-fl_L-lower_chord_L | [909.3, 121.3, 244.2] |
| holder_A-y | 10.98 | pack_cross_rear | [560.0, 48.0, 203.1] |
| holder_B+y | 10.98 | pack_cross_rear | [560.0, 34.7, 203.1] |
| holder_B-y | 10.98 | pack_cross_rear | [560.0, -25.5, 203.1] |
| holder_C+y | 10.98 | pack_cross_rear | [560.0, -39.8, 203.1] |
| tub_notch_low | 11.55 | G-fu_L-upper_cross_front | [859.8, 123.3, 318.4] |
| hv_barrier_fr4 | 11.84 | upper_cross_rear | [540.0, 96.6, 350.0] |
| bms_board | 15.30 | upper_cross_rear | [540.0, 91.5, 350.0] |
| holder_A+y_1 | 16.45 | G-fl_L-lower_chord_L | [886.9, 126.1, 225.2] |
| holder_C-y_1 | 16.45 | G-fl_R-lower_chord_R | [886.9, -126.1, 225.2] |
| precharge_relay | 16.80 | upper_cross_rear | [540.0, 49.3, 350.0] |
| AIR+ | 18.07 | G-pv_L-rear_chord_L | [463.2, 83.7, 217.2] |
| AIR- | 18.07 | G-pv_R-rear_chord_R | [463.2, -83.7, 217.2] |
| MSD1 | 18.93 | upper_cross_rear | [540.0, 84.5, 350.0] |
| MSD2 | 18.93 | upper_cross_rear | [540.0, -5.0, 350.0] |
| holder_A_hump+y | 19.12 | upper_cross_front | [840.0, 108.6, 350.0] |
| holder_A_hump-y | 19.12 | upper_cross_front | [840.0, 48.3, 350.0] |
| lid_front | 19.67 | G-fu_L-upper_cross_front | [860.6, 124.4, 317.1] |
| main_fuse | 25.58 | upper_cross_rear | [540.0, 39.2, 350.0] |
| precharge_resistor | 26.80 | upper_cross_rear | [540.0, -20.1, 350.0] |
| shunt | 30.81 | pack_cross_rear | [560.0, -35.7, 203.1] |
| vent | 37.30 | upper_cross_rear | [540.0, -66.4, 350.0] |
| LV_connector | 45.15 | seat_post_L | [430.2, 129.9, 365.0] |
| HV_TS+ | 56.30 | upper_cross_rear | [540.0, 39.2, 350.0] |
| HV_TS- | 56.30 | upper_cross_rear | [540.0, -4.0, 350.0] |

**Crush margin:** pack lowest point z = 222.0 mm, bottom of the floor tubes (lower chords / pack crosses, z 190 - 12.7) = 177.3 mm: the pack sits **44.7 mm** above them (required >= 10) and entirely inside the floor truss, so a ground strike lands on the tubes first. Ground clearance (S1, 160 mm) is set by the tubes, not the pack.

## Rubber mounts

Four bonded pads dia 22.0 x 6.2 mm on the frame's M8 pack-cross bosses ([820, +-100, 190], [560, +-100, 203.1]); front pair on 13.1 mm 6061 spacers. Gent estimate 290 kN/m each (target 300 kN/m, frame_p1.yaml bush_k); buy to the supplier's curve. Static sag 0.18 mm; rebound washers retain the pack at the FS 60 deg tilt (S4) and under rebound.

## Sheet-metal parts (JLCCNC sheet metal: max 800 mm, 0.5-6 mm; 5052 at 2.5 / 3.0 / 4.0 mm; https://jlccnc.com/sheet-metal-fabrication)

| part | t mm | flat pattern mm | max mm | process | ok |
|---|---|---|---|---|---|
| tub floor | 4.0 | 364.2 x 226.6 | 364.2 | laser cut, PEM studs | yes |
| tub side wall L / R (with lid flange, x2) | 2.5 | 364.2 x 118.3 | 364.2 | laser cut, 2 bends (floor flange, lid flange) | yes |
| tub end walls front / rear (x2) | 2.5 | 242.6 x 118.3 | 242.6 | laser cut, 3 bends | yes |
| lid (main) | 2.5 | 364.2 x 238.6 | 364.2 | laser cut, hump cut-out, rivet-nut holes | yes |
| hump hat | 2.5 | 245.5 x 282.0 | 282.0 | laser cut, 4 bends, welded corners | yes |
| HV bay box (U-shell + 2 sides) | 2.5 | 598.7 x 102.7 | 598.7 | laser cut, bends, welded / sealed seams | yes |
| HV bay tower lid | 2.5 | 69.0 x 216.0 | 216.0 | laser cut (MSD + vent cut-outs) | yes |

## Busbars and fusing

- Per-cell fuse tabs: Ni201 0.2 mm, pad 8 x 13 mm on the cell cap (2 resistance welds), neck 2.0 x 3.0 mm to the group plate (see resistance_budget.md for the fusing estimate; pulse-test before release).
- Group plates: 0.5 mm nickel-plated C11000 copper, one hexagonal land per cell with a 10 mm weld window, bridges only between cells of the same plate (1.5 mm gaps to the next net). Series links carry the pack current across the band boundary: section ~49.6 mm2 -> 2.0 A/mm2 at 100 A.
- Inter-segment / terminal leads: 25 mm2 class-5 silicone (2.0 A/mm2 continuous at the 100 A bus limit here, 8.5 A/mm2 for 3 min at the LEV100 200 A rating).

## FS-EV-style HV safety (FS-Rules 2026 EV 5-6)

- AIRs (EV 5.6): 2 x TE KILOVAC LEV100A4ANG (12 V coil, bottom mount), NO, one per pole, in the HV bay; 100 A cont / 200 A 3 min; coil 5.5 W each at 12 V -> add an economiser (PWM hold) on the BMS driver
- pre-charge (EV 5.7): mechanical NO precharge relay, >= 100 Vdc / 10 A (FS EV 5.7.2); e.g. a second LEV-class or a small sealed DC relay + 47 Ohm; with the ASSUMED 2 mF controller DC link: tau 94 ms, 95 % in 0.28 s (1-4 mF: {'C=1mF': 0.141, 'C=2mF': 0.282, 'C=4mF': 0.563}), 4.5 J and 96 W peak in the resistor
- discharge (EV 6.1.5): 220 Ohm 25 W wirewound on a normally-closed relay (vehicle side of the AIRs) in the controller enclosure: < 60 V in 0.05 s (4 mF: 0.10 s), limit 5 s
- main fuse (EV 5.4.2): Eaton Bussmann FWX-150A (150 A, 250 V, high-speed, bolt-on), inside the TSAC on PACK+; 50 kA DC interrupting vs the ~2.5-4.5 kA prospective fault
- segments + maintenance plugs (EV 5.3.2, 5.4.4-5.4.6, 5.5.7): 3 segments (6S/5S/5S) separated by FR-4 walls up to the lid; 2 x two-pole tool-free maintenance plug (FS EV 5.4.4-5.4.5), automotive MSD class, >= 150 A in the tower lid (tool-free, keyed, visible)
- AIR / fuse barrier (EV 5.5.13): 1.5 mm FR-4 on the tub rear wall between the cells and the HV bay
- IMD (EV 6.3): Bender ISOMETER IR155-3204 (FS EV 6.3.2 listed IMD); outside the pack, in the controller enclosure (FS EV 6.3.5: vehicle side of the AIRs); not in the pack mass; response set >= 500 Ohm/V x 67.2 V = 33.6 kOhm
- TSAL / voltage indicator (EV 5.4.8-5.4.10): hard-wired red LED on the tower lid, supplied from the vehicle side of the AIRs; TSAL logic in the VCU
- HV connector (IP67): 2 x Amphenol SurLok Plus 8 mm panel receptacle (single pole, keyed TS+ / TS-), IP67 mated; SurLok Plus has no HVIL pin: add an HVIL loop through a separate LV connector or choose a 2-pole connector with HVIL (TE HVA 280 class)
- TSAC material (EV 5.5.5): aluminium: bottom 4.0 mm (>= 3.2), walls / lid 2.5 mm (>= 2.3)
- pressure relief (EV 5.5.19): FS EV 5.5.19 also wants a pressure relief for a sealed TSAC: a degassing vent (GORE battery-vent class) or a burst disc, to be chosen
