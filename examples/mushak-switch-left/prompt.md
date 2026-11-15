Build the rev A Left Handlebar Switch Cluster PCB (`mushak-switch-left`) for the `mushak-e-scooter`. In
`src/rea_hardware/vehicle/data/parts/catalogue.yaml` (`switch_left`: *"Left handlebar switch housing (dip, horn,
indicator, pass); our PCB replaces the internals"*) and `render/vehicle_geom.py`, the cluster clamps onto the left
`22.2 mm` handlebar tube at `[859.3, +213.0, 1086.8] mm` inside a `60 x 44 x 45 mm` two-piece ABS clamshell.
Fabricated and assembled at JLCPCB using live in-stock LCSC parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md`):**
- **Form factor and stack-up:** `52 x 36 mm` 2-layer `1.6 mm` FR-4 with a semi-circular `R12.0 mm` clearance cutout on
  the rear edge so the board nests around the `22.2 mm` handlebar tube inside the `60 x 44 x 45 mm` clamshell, secured
  by `3 x M2.5` bosses. Conformal-coated (urethane/acrylic note on silkscreen) for IP54/IP67 moisture resistance.
- **Ergonomic Switch Functions (5 IP67 Sealed Tactile Switches, `KSC241JLFS` LCSC `C221731`):**
  1. `SW1` (**High / Low Beam Dip**): thumb toggle / momentary-latching action on upper-front face.
  2. `SW2` (**Pass Flash**): index-finger momentary trigger on rear-upper face.
  3. `SW3` (**Turn Indicator Left**): mid-left thumb actuator.
  4. `SW4` (**Turn Indicator Right / Push-Cancel**): mid-right / centre thumb actuator (with a dedicated cancel dome
     or dual-switch chord for push-to-cancel).
  5. `SW5` (**Horn**): lower thumb button (`KSC241JLFS`, LCSC `C221731`).
- **Diagnostic Window-Resistor Ladder & Debounce Conditioning:**
  - Each switch channel includes a parallel `100 kOhm 0603` diagnostic bleed resistor and a series `1.0 kOhm 0603`
    contact resistor (`+5V_DIAG` reference from `mushak-vcu`), so `mushak-vcu` can distinguish **Open Wire** (`0 V`),
    **Switch Released** (`~0.45 V`), **Switch Pressed** (`~4.5 V`), and **Short to +12V** (`clamped`), plus a `100 nF
    50 V 0603` RC debounce capacitor and `PESD2CAN` / `B5819W` (`LCSC C8598`) ESD/transient clamp on every pin.
  - Night locator backlight: two `XL-2835UWC-02` (`LCSC C2843876`) low-current white SMD LEDs (`2 mA` from `+5V_DIAG`)
    illuminating the laser-etched switch icons on the clamshell.
- **Harness Connector (`J1`):**
  - Right-angle 8-pin SMD/TH positive-lock header (`B8B-PH-SM4-TB(LF)(SN)` LCSC `C495548` or `43045-10A` LCSC
    `C22383215`) exiting at the bottom-inboard wire exit (`[-10, -20, -22] mm` in cluster frame per `catalogue.yaml`)
    into the handlebar cover harness `H5_BAR_LEFT`.
