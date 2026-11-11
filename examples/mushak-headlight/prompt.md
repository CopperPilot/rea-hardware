Build the rev A Headlamp, DRL & Front Turn-Indicator Board (`mushak-headlight`) for the `mushak-e-scooter`. In the
reference images (`headlight.png`, `finished_3q.png` in `src/rea_hardware/vehicle/parity/references.yaml`) and
`render/vehicle_geom.py`, the headlamp is a wide horizontal handlebar-mounted pod centred at `[958.1, 0.0, 1060.0] mm`
(housing `120 x 220 x 130 mm`, clear lens `30 x 190 x 100 mm`). Fabricated and assembled at JLCPCB using live in-stock
LCSC parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md`):**
- **Form factor and thermal design:** `160 x 70 mm`, 2-layer `1.6 mm` FR-4 (2 oz copper with dense stitched thermal
  via arrays under every `3030` LED thermal pad to conduct heat to a rear aluminium heatsink plate inside the IP65
  headlamp housing). Mounting via `4 x M4` slotted holes matching the headlamp reflector carrier.
- **Four Independently Driven Optical Zones (Matching `headlight.png` & `finished_3q.png`):**
  1. **Low Beam (Centre-Upper Projector / Reflector Zone):** 3x high-power 1 W `3030` cool-white LEDs (`XL-3030UWC-1W-3V`,
     LCSC `C2843891`, `6500K`, `350 mA` rated) in series (`V_f ~ 9.8 V`), driven at `700 mA` (`2 x 350 mA` parallel
     strings = `6 LEDs`, `~7 W`) by an `AL8861Y-13` (`SOT-89-5`, LCSC `C507867`) constant-current buck driver (`33 uH`
     shielded inductor, `SS34` `C8678` freewheeling diode, `0.15 Ohm` current-sense resistor).
  2. **High Beam (Centre-Lower Reflector Zone):** Additional `6 x XL-3030UWC-1W-3V` (`LCSC C2843891`) LEDs driven at
     `800 mA` (`~8 W`) by a second `AL8861Y-13` (`LCSC C507867`) buck driver when `+12V_HIGH_BEAM` is energized.
  3. **Perimeter DRL Light-Guide Bar:** 12x `XL-2835UWC-05` (`SMD2835`, LCSC `C2843881`, `0.5 W` cool white) arranged
     along the upper/lower horizontal light-guide perimeter, driven by an `AL8860WT-7` (`TSOT-25`, LCSC `C125330`)
     constant-current driver (`300 mA`, `~3 W`), with automatic PWM dimming when low beam or turn indicators activate.
  4. **Integrated Left & Right Front Turn Indicators (Outboard Wing Zones `y = -75..-55 mm` and `y = +55..+75 mm`):**
     4x amber `XL-2835UYC-02` (`SMD2835`, LCSC `C2843872`, `590 nm`) per side driven by dedicated `AL8860WT-7`
     (`LCSC C125330`) constant-current drivers from `+12V_TURN_FL` and `+12V_TURN_FR`, plus two 2-pin JST-PH headers
     (`B2B-PH-SM4-TB(LF)(SN)`, LCSC `C160352`) to feed optional lower-apron repeater strips.
- **Protection & Thermal Foldback:**
  - Reverse-polarity Schottky diodes (`SS54` `C22452`) and `SMBJ24A` (`LCSC C87268`) transient suppressors on all
    12 V supply rails (`J1`, `43045-10A`, LCSC `C22383215`).
  - On-board SMD NTC (`NCP18XH103F03RB`, LCSC `C13564`) on the `VSET`/`CTRL` pin of the `AL8861Y-13` drivers to
    automatically fold back LED current if PCB temperature exceeds `80 C` during `45 C` ambient D5 operation.
