# mushak-e-scooter phase-1b mass budget (kerb, no rider), rev-7 EL frame

Kerb mass **132.4 kg** (min-max 113.1-157.7 kg, 1-sigma +-2.7 kg) vs target 129 kg (S2 pass <= 132 kg): **+3.4 kg**.
CoM (kerb) x 528, y 22, z 425 mm; front/rear 51.7/80.7 kg (39.1 % front).
Kerb + 75 kg rider: 207.4 kg, CoM x 518 z 640 mm (38.3 % front).
Dynamics model (rough_scooter.yaml) assumes kerb 129.0 kg, CoM x 620 z 393 mm.

Subsystem sources: battery_pack: battery/results.json; gearbox: gearbox/results.json

## By subsystem

| Subsystem | kg | range kg | share | CoM x / y / z mm | basis |
|---|---:|---:|---:|---|---|
| frame | 21.80 | 21.2-22.8 | 16.5 % | 562 / -1 / 470 | cad, estimate |
| battery pack | 21.34 | 20.4-22.9 | 16.1 % | 665 / -2 / 240 | cad |
| body panels | 18.70 | 13.5-25.6 | 14.1 % | 614 / 0 / 522 | estimate |
| wheels + tyres | 14.31 | 13.1-15.7 | 10.8 % | 685 / 9 / 251 | cad, catalogue |
| gearbox | 9.22 | 8.7-9.8 | 7.0 % | 15 / 134 / 280 | cad |
| motor | 9.00 | 7.0-11.0 | 6.8 % | 69 / 248 / 279 | estimate |
| steering + suspension | 7.62 | 6.7-8.5 | 5.8 % | 870 / -28 / 577 | cad |
| controller + charger | 5.85 | 4.3-8.2 | 4.4 % | 306 / -85 / 660 | estimate, listing |
| swingarm | 4.15 | 2.8-6.2 | 3.1 % | 225 / 15 / 291 | estimate |
| chassis hardware | 3.65 | 2.3-5.3 | 2.8 % | 427 / 0 / 510 | estimate |
| harness | 3.50 | 2.5-5.2 | 2.6 % | 612 / -46 / 512 | estimate |
| electronics + lights | 3.15 | 2.2-4.5 | 2.4 % | 753 / -8 / 845 | estimate |
| seat | 2.72 | 2.3-3.2 | 2.1 % | 339 / 0 / 721 | cad |
| controls | 2.56 | 2.2-2.9 | 1.9 % | 874 / -0 / 1111 | cad |
| brakes | 2.31 | 1.9-2.8 | 1.8 % | 732 / 52 / 445 | cad, estimate |
| stands | 2.10 | 1.7-2.5 | 1.6 % | 340 / 65 / 204 | cad |
| controls + cables | 0.45 | 0.3-0.7 | 0.3 % | 1000 / -60 / 850 | estimate |
| **total** | **132.43** | 113.1-157.7 | 100 % | 528 / 22 / 425 | |

## Dynamics bodies: budget vs rough_scooter.yaml

| Body | budget kg | dynamics kg | delta | budget CoM mm | dynamics CoM mm | budget Ixx/Iyy/Izz | dynamics Ixx/Iyy/Izz |
|---|---:|---:|---:|---|---|---|---|
| chassis | 81.55 | 80.50 | +1.05 | 556 / -9 / 446 | 620 / 0 / 420 | 4.661 / 11.701 / 8.954 | 7.500 / 16.000 / 12.000 |
| steer | 9.23 | 8.00 | +1.23 | 1014 / -4 / 900 | 1160 / 0 / 780 | 0.642 / 0.654 / 0.303 | 0.550 / 0.450 / 0.300 |
| forklow | 2.92 | 3.50 | -0.58 | 1295 / 24 / 342 | 1320 / 0 / 330 | 0.037 / 0.038 / 0.009 | 0.050 / 0.050 / 0.020 |
| swingarm | 24.43 | 20.00 | +4.43 | 69 / 143 / 286 | 270 / 0 / 260 | 0.396 / 0.316 / 0.554 | 0.350 / 0.500 / 0.500 |
| fwheel | 7.25 | 8.00 | -0.75 | 1352 / 8 / 259 | 1352 / 0 / 259 | 0.121 / 0.228 / 0.121 | 0.140 / 0.260 / 0.140 |
| rwheel | 7.06 | 9.00 | -1.94 | -0 / 10 / 242 | 0 / 0 / 242 | 0.103 / 0.189 / 0.103 | 0.140 / 0.250 / 0.140 |

Wheel rows: Iyy is the spin inertia about the axle; Ixx diametral about the wheel CoM.

## Biggest levers (if over target)

| Subsystem | now kg | lever | saving kg | consequence |
|---|---:|---|---:|---|
| body panels | 18.7 | thin-wall PP (2.0-2.3 mm) with ribs instead of 2.5-3 mm ABS; floorboard = pack lid | 2.0-5.0 | tooling cost; panel stiffness / rattles |
| battery pack | 21.3 | enclosure + tray: 5052 sheet 1.5 mm instead of 2-3 mm, structural pack lid as the floorboard (deletes a body panel), potted holder instead of separate frames | 1.5-4.0 | IP67 + crush tests must still pass; floorboard integration couples body and pack design |
| gearbox | 9.2 | 4 mm ribbed walls instead of 6 mm, lighter web-pocketed wheels, pressure-die-cast case at volume (owner accepted 9.4 kg for the prototype) | 1.5-3.0 | re-check case stiffness / bearing seats; die tooling |
| frame | 21.8 | members with SF > 3 and lives > 1e6 km down one gauge (1.6 -> 1.2 mm) after the S11 re-run; drop gussets where the joint SCF allows | 1.0-2.5 | re-run S11 statics + weld fatigue; frame shop gauge |
| motor | 9.0 | higher-speed motor (lighter for the same power) or a QS138 without the V3 internal gear housing | 1.0-2.5 | motor option A is decided; this is a QS question, not a redesign |
| controller + charger | 5.8 | drop the onboard charger (offboard 450 W only) or share one enclosure heat sink | 1.0-2.5 | owner decided 450 W onboard (DESIGN.md 11): owner question only |
| harness | 3.5 | CAN-only body network, shortest HV runs (controller next to the pack) | 0.5-1.2 | harness phase |
| chassis hardware | 3.6 | aluminium grab rail / pillion pegs on the frame peg stubs | 0.3-0.8 | cost |
| wheels + tyres | 14.3 | lighter 12-in rear (non-integral drum) is not possible with the Jupiter hub; front wheel is already light | 0.0-0.5 | small |

## Items

| Item | subsystem | body | kg | range | CoM mm | basis | source |
|---|---|---|---:|---|---|---|---|
| frame tubes + lug plates (STKM 13A / SS400) | frame | chassis | 20.608 | 20.20-21.23 | 569, -2, 472 | cad | structure beam model of frame_p1_rev6.yaml rev 7: tubes + lugs scaled x0.985 so tubes + gussets (0.45 kg) + weld (0.44 kg) = as-built 21.50 kg (/media/NG/rea-hardware/runs/mushak-phase1b/structure/results.json fab_mass) |
| gusset plates + weld metal | frame | chassis | 0.892 | 0.80-1.11 | 404, 7, 450 | cad | structure beam model of frame_p1_rev6.yaml rev 7: tubes + lugs scaled x0.985 so tubes + gussets (0.45 kg) + weld (0.44 kg) = as-built 21.50 kg (/media/NG/rea-hardware/runs/mushak-phase1b/structure/results.json fab_mass) |
| front_tyre | wheels + tyres | fwheel | 3.668 | 3.39-3.95 | 1352, 0, 259 | cad | CAD of catalogue part 'front_tyre' (CEAT Lyfe Max 90/90-14 52P tubeless (bias)); mass basis estimate |
| rear_tyre | wheels + tyres | rwheel | 3.574 | 3.32-3.83 | -0, 0, 242 | cad | CAD of catalogue part 'rear_tyre' (MRF Zapper D 100/90-12 59J tubeless (bias)); mass basis estimate |
| front_wheel | wheels + tyres | fwheel | 2.740 | 2.47-3.01 | 1352, 5, 259 | cad | CAD of catalogue part 'front_wheel' (Honda PCX125 / PCX150 (2018-20) front cast alloy wheel, 14M/C x MT2.15, 4-bolt 220 mm disc); mass basis estimate |
| rear_wheel | wheels + tyres | rwheel | 2.317 | 2.10-2.62 | -0, 1, 242 | cad | CAD of catalogue part 'rear_wheel' (Honda MSX125 / Grom (2014-20, non-ABS, 4-bolt disc) front cast wheel, 12 x MT2.75, used at the rear); mass basis estimate |
| rear_drive_hub | wheels + tyres | rwheel | 1.166 | 1.06-1.32 | 0, 60, 242 | cad | CAD of catalogue part 'rear_drive_hub' (Rear drive hub with integral 130 mm brake drum (our part: CNC 6061-T6 + shrunk-in grey-iron liner)); mass basis estimate |
| front_disc | wheels + tyres | fwheel | 0.741 | 0.64-0.82 | 1352, 61, 259 | cad | CAD of catalogue part 'front_disc' (220 mm front brake disc, 4-bolt on PCD 125, 3.5 mm, solid (Honda PCX125 2018-20 pattern)); mass basis estimate |
| front_caliper | brakes | forklow | 0.964 | 0.86-1.07 | 1256, 71, 242 | cad | CAD of catalogue part 'front_caliper' (Stage6 R/T MK2 radial 4-piston front caliper (4 x 25 mm) on our axial-to-radial bracket); mass basis estimate |
| rear_brake_shoes | brakes | swingarm | 0.303 | 0.25-0.35 | 0, 76, 242 | cad | CAD of catalogue part 'rear_brake_shoes' (TVS 130 x 28 mm rear brake shoe pair with springs); mass basis estimate |
| front_master_cylinder | brakes | steer | 0.340 | 0.30-0.38 | 881, -166, 1100 | cad | CAD of catalogue part 'front_master_cylinder' (Front brake master cylinder with lever (right bar), 11 mm bore, integral reservoir); mass basis estimate |
| cbs_lever | brakes | steer | 0.207 | 0.17-0.26 | 890, 188, 1098 | cad | CAD of catalogue part 'cbs_lever' (Left rear-brake / CBS lever and perch (cable), with mirror boss); mass basis estimate |
| front_fork (stanchions, bridge, stem, springs) | steering + suspension | steer | 4.071 | 3.66-4.48 | 1104, 2, 717 | cad | CAD of catalogue part 'front_fork' (Front telescopic fork assembly, 30 mm stanchions, with bottom bridge and steering stem); mass basis estimate |
| front_fork lowers (sliders, seals, oil, axle) | steering + suspension | forklow | 1.560 | 1.40-1.72 | 1304, 0, 358 | cad | CAD of catalogue part 'front_fork' (Front telescopic fork assembly, 30 mm stanchions, with bottom bridge and steering stem); mass basis estimate |
| steering_bearing_upper | steering + suspension | chassis | 0.031 | 0.02-0.05 | 964, 0, 975 | cad | CAD of catalogue part 'steering_bearing_upper' (Upper steering bearing assy (cup + cone + caged 1/8in balls)); mass basis estimate; at the head-tube bearing centre (hardpoints.json) |
| steering_bearing_lower | steering + suspension | chassis | 0.042 | 0.03-0.06 | 1117, 0, 661 | cad | CAD of catalogue part 'steering_bearing_lower' (Lower steering bearing (cup + cone + caged 1/4in balls), Piaggio 56003R family); mass basis estimate; at the head-tube bearing centre (hardpoints.json) |
| rear_shock (upper half) | steering + suspension | chassis | 0.960 | 0.80-1.12 | 20, -115, 519 | cad | CAD of catalogue part 'rear_shock' (Öhlins STX 36 rear shock HO 227 (single tube, piggyback, rebound adj.), one unit of the pair); mass basis estimate; mass split 50/50 between the eyes |
| rear_shock (lower half) | steering + suspension | swingarm | 0.960 | 0.80-1.12 | 6, -115, 382 | cad | CAD of catalogue part 'rear_shock' (Öhlins STX 36 rear shock HO 227 (single tube, piggyback, rebound adj.), one unit of the pair); mass basis estimate; mass split 50/50 between the eyes |
| handlebar | controls | steer | 1.751 | 1.56-1.95 | 899, -1, 1074 | cad | CAD of catalogue part 'handlebar' (Handlebar with instrument-panel mount, 22 mm, one piece, with grips); mass basis estimate |
| switch_left | controls | steer | 0.131 | 0.12-0.15 | 865, 213, 1044 | cad | CAD of catalogue part 'switch_left' (Left handlebar switch housing (dip, horn, indicator, pass)); mass basis estimate |
| switch_right | controls | steer | 0.130 | 0.11-0.15 | 866, -213, 1044 | cad | CAD of catalogue part 'switch_right' (Right handlebar switch housing (start, kill / ready, park assist)); mass basis estimate |
| mirror_left | controls | steer | 0.273 | 0.23-0.32 | 800, 259, 1263 | cad | CAD of catalogue part 'mirror_left' (Varroc rear-view mirror, left, ABS + shatterproof glass, M10x1.25); mass basis estimate |
| mirror_right | controls | steer | 0.273 | 0.23-0.32 | 800, -259, 1263 | cad | CAD of catalogue part 'mirror_right' (Varroc rear-view mirror, right, ABS + shatterproof glass, M10x1.25 LH); mass basis estimate |
| seat | seat | chassis | 2.722 | 2.27-3.18 | 339, 0, 721 | cad | CAD of catalogue part 'seat' (Dual seat assembly with front hinge and rear latch striker); mass basis estimate |
| side_stand | stands | chassis | 0.662 | 0.53-0.80 | 462, 153, 215 | cad | CAD of catalogue part 'side_stand' (Side stand kit with sensor provision (ERW tube, powder coated)); mass basis estimate |
| centre_stand | stands | chassis | 1.437 | 1.21-1.67 | 284, 25, 199 | cad | CAD of catalogue part 'centre_stand' (Main (centre) stand, ERW tube, with pivot pin and lift pedal); mass basis estimate |
| battery pack (battery/results.json) | battery pack | chassis | 21.343 | 20.35-22.92 | 665, -2, 240 | cad | battery/results.json mass_properties |
| gearbox (gearbox/results.json) | gearbox | swingarm | 9.216 | 8.72-9.76 | 15, 134, 280 | cad | gearbox/results.json mass_properties; moved y +58.0 mm with the drum plane |
| motor, QS138-class rewound PMSM (58 V winding, no internal reduction) | motor | swingarm | 9.000 | 7.00-11.00 | 69, 248, 279 | estimate | QS publishes no motor mass; endless-sphere.com QS138 threads quote ~10 kg for the 138 70H (https://endless-sphere.com/sphere/threads/qs-138-70h-with-gearbox.110723/latest); frame_p1.yaml uses 9.5 kg; the gearbox concept  |
| swingarm left arm (cast A356): pivot to the gear-case lugs (3 x M8) and motor | swingarm | swingarm | 1.500 | 1.00-2.20 | 215, 150, 290 | estimate | beam equivalent 50x80x5 A356 pivot-to-motor part ~0.85 kg (frame_p1.yaml) + bosses; the gear case (gearbox results) takes the load from the motor to the axle |
| swingarm right arm (cast A356), axle-side boss | swingarm | swingarm | 1.100 | 0.80-1.60 | 170, -125, 271 | estimate | beam equivalent 30x50x4 A356 = 0.62 kg (structure frame_p1.yaml) + bosses; class estimate |
| swingarm pivot cross / hanger link, bushes, pivot bolt M12 | swingarm | swingarm | 1.200 | 0.80-1.80 | 355, 0, 325 | estimate | beam equivalent cross 60x60x5 A356 = 0.65 kg + 2 rubber-bonded bushes + M12 bolt 0.15 kg |
| rear stub axle / right bearing, spacers, nut | swingarm | swingarm | 0.350 | 0.20-0.55 | 0, -70, 242 | estimate | Jupiter-style splined hub; right-side stub |
| rear brake panel, cam, lever, return springs | brakes | swingarm | 0.500 | 0.35-0.75 | 0, 90, 242 | estimate | 130 mm drum panel class (shoes are in the catalogue) |
| rear hugger / inner mudguard | body panels | swingarm | 0.300 | 0.20-0.45 | -30, 0, 420 | estimate | PP moulding, class estimate |
| motor controller, Fardriver ND72450 class (180 x 118 x 60 mm) | controller + charger | chassis | 2.500 | 2.10-3.00 | 300, -85, 640 | listing | listings: 2.1 kg (retailer, 179.9 x 117.9 x 59.9 mm); ~3 kg (manuals.plus/asin/B0F3NJRMRW); size per Fardriver NS-series manual (manuals.plus/ae/1005007827697652); mounted on right side (-y) under the seat |
| onboard charger 450 W (sealed module) | controller + charger | chassis | 1.600 | 1.00-2.50 | 300, -85, 690 | estimate | low bound Mean Well NPB-450 (open, fan-cooled) 1.02 kg (RS 0424836 / bravoelectro NPB-450-48); an IP67 potted 450 W module is heavier; mounted on right side (-y) under the seat |
| controller + charger enclosure (our design, Al), mounts, thermal pads | controller + charger | chassis | 1.300 | 0.90-2.00 | 300, -85, 665 | estimate | DESIGN.md: controller and charger in one enclosure we design; 2 mm 5052 sheet + cast lid class, right side (-y) |
| DC-DC 60 V -> 12 V, ~150 W, isolated, potted | controller + charger | chassis | 0.450 | 0.30-0.70 | 380, -90, 650 | estimate | EV scooter 48-72 V -> 12 V 10-15 A converters, class estimate; right side (-y) under the seat |
| LV harness (lighting, switches, VCU, dash, CAN, sensors) | harness | chassis | 2.000 | 1.40-3.00 | 650, -40, 520 | estimate | 110-125 cc scooter LV harness class; routed along right rail (-y); no published mass |
| HV cables: pack -> controller 2 x 25 mm2 ~1.2 m, phases 3 x 16 mm2 ~0.8 m, lugs, sleeves | harness | chassis | 1.100 | 0.80-1.60 | 420, -45, 450 | estimate | Cu 0.22 kg/m at 25 mm2, 0.14 kg/m at 16 mm2 + insulation ~40 %; pack rear bay to right-side controller |
| AC charge inlet IP67 + cable to charger | harness | chassis | 0.400 | 0.25-0.60 | 950, -75, 640 | estimate | IEC 60320-style IP67 inlet + 1 m 3 x 1.0 mm2, right side |
| VCU board + housing | electronics + lights | chassis | 0.300 | 0.20-0.45 | 420, -80, 610 | estimate | our PCB in a sealed enclosure, right side (-y) |
| 7 in dashboard (Bluetooth) | electronics + lights | steer | 0.700 | 0.50-0.90 | 1010, 0, 1000 | estimate | 7 in TFT + housing, scooter class |
| LED headlamp assembly (on the handlebar cover) | electronics + lights | steer | 0.900 | 0.60-1.30 | 1090, 0, 960 | estimate | scooter LED headlamp class |
| tail / brake lamp | electronics + lights | chassis | 0.300 | 0.20-0.45 | -270, 0, 700 | estimate | class estimate |
| indicators x 4, horn, number-plate lamp | electronics + lights | chassis | 0.550 | 0.40-0.80 | 450, 0, 700 | estimate | class estimate |
| ignition/steering lock + seat lock + key | electronics + lights | chassis | 0.400 | 0.30-0.60 | 980, 0, 800 | estimate | mechanical key (DESIGN.md 11) |
| hall throttle + cables (rear brake, CBS link), front brake hose | controls + cables | steer | 0.450 | 0.30-0.70 | 1000, -60, 850 | estimate | class estimate |
| front: leg shield, front panel, inner rack, handlebar covers | body panels | chassis | 5.000 | 3.50-7.00 | 1000, 0, 650 | estimate | frame_p1.yaml front_body 6 kg incl. headlamp (headlamp listed separately) |
| front fender | body panels | forklow | 0.400 | 0.30-0.60 | 1352, 0, 520 | estimate | PP moulding |
| floorboard, side skirts, under-guard (skid plate under the pack) | body panels | chassis | 7.000 | 5.00-9.00 | 680, 0, 300 | estimate | frame_p1.yaml floor_body 8 kg; skid plate 1-2 mm steel or 3 mm PP |
| rear body, side panels, 31 L boot, tail cowl | body panels | chassis | 6.000 | 4.50-8.50 | 200, 0, 680 | estimate | frame_p1.yaml seat_boot 9 kg incl. the seat (seat is catalogue, 2.7 kg) |
| pillion footpegs + brackets (pair), grab rail | chassis hardware | chassis | 1.200 | 0.80-1.70 | 250, 0, 600 | estimate | class estimate |
| fasteners, brackets, clips, rubber mounts (not in a subsystem) | chassis hardware | chassis | 2.000 | 1.20-3.00 | 600, 0, 450 | estimate | ~1.5 % of kerb, class estimate |
| frame e-coat + powder coat | frame | chassis | 0.300 | 0.20-0.45 | 560, 0, 420 | estimate | ~2.2 m2 frame surface x 60-120 um powder at 1.5 g/cm3 |
| number plate + holder | chassis hardware | chassis | 0.300 | 0.20-0.40 | -260, 0, 560 | estimate | class estimate |
| front wheel bearings 6201-2RS x 2 + spacer | wheels + tyres | fwheel | 0.100 | 0.08-0.14 | 1352, 0, 259 | catalogue | 6201-2RS 0.037 kg each (SKF product page class); spacer estimate |
| fluids: brake fluid, tyre valves, balance weights | chassis hardware | chassis | 0.150 | 0.10-0.25 | 900, 0, 500 | estimate | class estimate |

## Notes

- Frame coordinates are the structure's (frame_p1_rev6.yaml, rev 6 EL layout); the dynamics pivot is [355.0, 0.0, 325.0] mm (from structure/frame_p1_rev6.yaml); the swingarm CoM is in vehicle coordinates.
- Rev 6 inputs: frame from the phase-1b structure run (fab mass as built), the flat-slab pack from the phase-1b battery run, the gearbox concept from phase 1 moved in y with the rear-wheel drum plane (+58.0 mm for the catalogue rear_drive_hub), bought parts from the catalogue CAD (Ohlins HO 227 shock, Grom rear wheel + drive hub, PCX front wheel).
- Frame / dynamics reference heights: both put the axles at the tyre radius (the reference is the topped-out / unloaded pose); a kerb-sag CoM is ~10-20 mm lower.
- Ranges: 'range_kg' is the arithmetic min/max sum (every item at its bound); 'sigma_kg' is the 1-sigma band if each item is independent and uniform on its range.
