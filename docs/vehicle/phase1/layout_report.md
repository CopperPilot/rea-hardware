# Pack layout and clearances: flat slab in the rev-6 EL floor (phase 1b)

- **Cells:** 224 x Molicel P45B, 16S14P, upright (axis z) in ONE hex layer of 21 rows x 11 cells across the vehicle (pitch 22.2 mm; 7 spare positions at the rear of the last row).
- **Series path:** groups of 14 follow the rows front -> rear in a serpentine; odd groups + up, even + down. Top plates join G(2k-1)+/G(2k)-, bottom plates G(2k)+/G(2k+1)-. PACK- (G1-, front, bottom) returns along a 20 x 1.25 mm copper strip in the -y side lane; PACK+ (G16+, rear, bottom) goes straight up into the HV box.
- **Envelope (vehicle mm):** tub x 408.0..886.0, |y| <= 135.32 (flange 141.32, R 15 plan corners), z 199.85..276.00; lid top z 280.0 (floor level: rail top 300.25); raised HV box x 411.0..471.0 |y| <= 132.0 to z 280.0 (connectors to z 356). Overall 490 x 283 x 80.2 mm slab (+ HV box).
- **Mass:** 21.34 kg (range 20.35-22.92), CoM [665.2, -2.2, 240.0] mm.

## Clearances to the frame (frame_p1_rev6.yaml: every tube, gusset and the swingarm, plus the swingarm cross's swept radius; sampled at 1 mm)

Required 5.0 mm static + 0.52 mm mount travel (1 g sag + 3 g bump on 4 x 300 kN/m) = **5.52 mm**; minimum found **7.13 mm** -> PASS. Pack half-width 141.32 mm vs the rails' inner face 153.85 mm: between the rails.

| item | clearance mm | nearest frame part | point (mm) |
|---|---|---|---|
| flange_lid | 7.13 | floor_loop | [900.1, 180.5, 262.0] |
| mount0L_lug | 8.34 | floor_loop | [864.1, 189.5, 262.0] |
| mount0R_lug | 8.34 | floor_loop | [864.1, -189.5, 262.0] |
| tub | 8.99 | floor_loop | [903.8, 179.0, 262.0] |
| mount1L_lug | 9.95 | floor_loop | [500.4, 192.0, 262.0] |
| mount1R_lug | 9.95 | floor_loop | [539.4, -192.0, 262.0] |
| mount0L_rubber | 11.50 | floor_loop | [855.0, 190.7, 262.0] |
| mount0R_rubber | 11.50 | floor_loop | [855.0, -190.7, 262.0] |
| mount1L_rubber | 12.22 | floor_loop | [509.7, 192.0, 262.0] |
| mount1R_rubber | 12.22 | floor_loop | [530.2, -192.0, 262.0] |
| HV_connector | 13.65 | swingarm_cross (swept) | [355.0, 8.0, 325.0] |
| holder_top | 16.40 | floor_loop | [903.8, 179.0, 262.0] |
| main_contactor | 19.53 | G-pv_R-pivot_cross | [401.2, -146.1, 262.0] |
| HV_plug | 20.57 | swingarm_cross (swept) | [355.0, 0.0, 325.0] |
| bay_barrier_fr4 | 21.53 | floor_loop | [471.5, 192.0, 262.0] |
| precharge_resistor | 22.36 | G-pv_L-pivot_cross | [399.7, 145.2, 262.0] |
| precharge_relay | 32.02 | pivot_lug_L | [355.0, 132.0, 262.0] |
| LV_connector | 32.31 | swingarm_cross (swept) | [355.0, 98.0, 325.0] |
| vent | 32.31 | floor_loop | [429.1, 192.0, 262.0] |
| holder_bottom | 34.24 | floor_loop | [903.8, 179.0, 262.0] |
| hv_pole_barrier_fr4 | 36.47 | swingarm_cross (swept) | [355.0, -27.0, 325.0] |
| main_fuse | 41.57 | pivot_cross | [355.0, 8.6, 262.0] |
| hv_cable_bend_TS+ | 50.98 | swingarm_cross | [355.0, -40.0, 325.0] |
| hv_cable_bend_TS- | 50.98 | swingarm_cross | [355.0, -16.7, 325.0] |
| bms_board | 63.85 | floor_loop | [459.1, 192.0, 262.0] |
| shunt | 75.56 | pivot_cross | [355.0, 71.3, 262.0] |

## Ground clearance and crush margin

Static frame drop from the topped-out reference (loads: kerb 129 kg ~45 % front;
    rider 75 kg ~45 % front; pillion 75 kg 13 % front; unsprung 10 kg front / 21 kg rear. Front: fork 14 kN/m along
    the axis, 400 N preload, rake 26 deg; rear: model.shock.rear_shock() (progressive spring) at the frame's mean
    motion ratio, solo / 2-up preload settings of model.shock; tyres 110 / 125 (145 2-up) kN/m).).

| state | front drop mm | rear drop mm | pack bottom z mm | margin to the 160 mm S1 line |
|---|---|---|---|---|
| reference_topped_out | 0 | 0 | 199.8 | 39.8 |
| kerb | 13.2 | 18.4 | 183.0 | 23.0 |
| kerb_rider | 39.8 | 34.6 | 161.8 | 1.8 |
| two_up | 47.5 | 43.7 | 153.7 | -6.3 |

The pack floor (3.0 mm 5052, flat, no penetrations) is the lowest point of the chassis between the wheels: it is the skid face. A ground strike loads the tub floor in bending between the four rubber mounts; a 2 mm PP under-guard (body panels) is the sacrificial layer.
Other low points at the reference: {'floor rails bottom': 223.85, 'mount brackets bottom': 214.8, 'motor envelope bottom': 243.5, 'gearbox case bottom (axle -140 mm floor step radius)': "~102 behind the axle at the wheel; inside the rear wheel's 242 mm radius"}.

## Mounts and retention (S4)

Four 5052 lugs TIG-welded to the tub side walls sit on bonded rubber pads dia 22.0 x 6.2 mm (Gent 290 kN/m, target 300 kN/m) on SS400 L-brackets dropped from the floor-rail undersides at x 840 and 520 mm (pads at [[840.0, 146.825, 225.0], [840.0, -146.825, 225.0], [520.0, 146.825, 225.0], [520.0, -146.825, 225.0]]); M8 8.8 through-bolts with steel sleeves and rebound washers. Static sag 0.17 mm. At the S4 60 deg tilt the lateral load is 181 N (~45 N per bolt, against an M8 8.8 shear capacity of ~15 kN): the rebound washers retain the pack. The frame FEM's pack-mount nodes are at x 860 / 520: the front pads sit 10 mm aft of the 860 node.

## Sheet-metal parts (JLCCNC sheet metal: max 800 mm, 0.5-6 mm; https://jlccnc.com/sheet-metal-fabrication)

| part | t mm | flat pattern mm | max mm | process | ok |
|---|---|---|---|---|---|
| tub blank (floor + 4 walls, corner seams TIG-welded) | 3.0 | 630.3 x 422.9 | 630.3 | laser cut, 4 bends (box brake), TIG corner seams, PEM studs | yes |
| flange frame (welded on the wall tops) | 3.0 | 490.0 x 282.6 | 490.0 | laser cut picture frame, TIG-welded to the wall tops | yes |
| lid | 2.5 | 490.0 x 282.6 | 490.0 | laser cut, rivet-nut / bolt holes, recessed connector openings | yes |
| mount lugs (x4) | 4.0 | 40.0 x 31.7 | 40.0 | laser cut, TIG-welded to the side walls | yes |

## HV safety (scooter-grade, DESIGN.md 11)

- main contactor: 1 x TE KILOVAC LEV100A4ANG (12 V coil, bottom mount) on PACK+, inside the rear floor bay under the z = 280 mm lid; 100 A cont / 200 A 3 min; coil 5.5 W at 12 V (PWM economiser on the BMS driver)
- precharge: mechanical NO precharge relay, >= 100 Vdc / 10 A (FS EV 5.7.2); e.g. a second LEV-class or a small sealed DC relay + 47 Ohm across the contactor; with the ASSUMED 2 mF controller DC link: tau 94 ms, 95 % in 0.28 s (1-4 mF: {'C=1mF': 0.141, 'C=2mF': 0.282, 'C=4mF': 0.563}), 4.5 J and 96 W peak
- discharge (S9): 220 Ohm 25 W wirewound on a normally-closed relay (vehicle side of the AIRs) in the controller enclosure: < 60 V in 0.05 s (4 mF: 0.10 s), limit 5 s
- main fuse: Eaton Bussmann FWX-150A (150 A, 250 V, high-speed, bolt-on) on PACK+ in the rear floor bay; 50 kA DC interrupting vs the ~2.5-4.5 kA prospective fault (layout.prospective_fault_current)
- BMS: our BMS: TI BQ76952 (16S monitor, passive balance), MCU, AIR / precharge drivers, CAN, isolated TSAL voltage indicator (FS EV 5.4.8): cell voltages / temperatures, contactor + precharge drivers, coulomb counting on the shunt, HVIL last-mate/first-break loop from the HVSL800022A16I auxiliary pins; opens the contactor on any fault, HVIL break, kill switch, side stand or VCU request (shutdown chain)
- insulation (S9): Bender ISOMETER IR155-3204 (FS EV 6.3.2 listed IMD) in the controller enclosure; >= 500 Ohm/V x 67.2 V = 33.6 kOhm pack to chassis
- dropped (owner, 10 Nov): FS EV segments + FR-4 segment walls, second AIR, two maintenance plugs (MSDs), TSAL tower; the pack is one 16S block
- HV connector (IP67 + HVIL): Amphenol Excel|Mate S HVSL800022A16I 2-pole HV panel receptacle + HVSL800062A125 straight plug (built-in HVIL, IP67/IP6K9K); order with dummy dust/IP67 cap for unmated pack storage; confirm 90-deg plug HVSL800082A125 as harness option
