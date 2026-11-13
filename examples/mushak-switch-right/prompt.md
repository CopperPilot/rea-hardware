Build the rev A Right Handlebar Switch Cluster PCB (`mushak-switch-right`) for the `mushak-e-scooter`. In
`src/rea_hardware/vehicle/data/parts/catalogue.yaml` (`switch_right`: *"Right handlebar switch housing (start, kill /
ready, park assist); our PCB replaces the internals"*) and `render/vehicle_geom.py`, the cluster clamps onto the right
`22.2 mm` handlebar tube at `[859.3, -213.0, 1086.8] mm` inside a `60 x 44 x 45 mm` two-piece ABS clamshell, inboard
of the Hall twist-grip throttle. Fabricated and assembled at JLCPCB using live in-stock LCSC parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md`):**
- **Form factor and stack-up:** `52 x 36 mm` 2-layer `1.6 mm` FR-4 with a semi-circular `R12.0 mm` clearance cutout on
  the rear edge around the `22.2 mm` handlebar tube, secured by `3 x M2.5` mounting bosses inside the clamshell and
  conformal-coated for IP54/IP67 moisture resistance.
- **Safety & Ergonomic Switch Functions:**
  1. `SW1` (**Kill / Run Hardware Shutdown Switch**, Gate `E2`): Dual-contact / redundant sealed switch path carrying
     `SHUTDOWN_IN` (`+12V_IGN` from key switch) -> `SHUTDOWN_OUT` (to VCU / BMS contactor coil supply `+12V_COIL_SAFE`)
     rated for `>= 1.5 A` continuous with `SMBJ24A` (`LCSC C87268`) arc/transient suppression and a green/red status
     annunciator LED (`XL-2835UGC-02` `C2843870` / `XL-2835SURC-02` `C2843869`), plus a parallel sense tap so
     `mushak-vcu` logs Kill-Switch actuation immediately.
  2. `SW2` (**Start / Ready + Ride Mode Button**): IP67 sealed tactile switch (`KSC241JLFS`, LCSC `C221731`). Pressing
     with brake held transitions VCU from `STANDBY` to `READY`; short press in `READY` cycles `Eco / Ride / Sport`.
  3. `SW3` (**Park Assist / Reverse Toggle**, `DESIGN.md` D11): IP67 sealed tactile switch (`KSC241JLFS`, LCSC
     `C221731`) with amber indicator LED (`XL-2835UYC-02`, LCSC `C2843872`) to engage speed-limited Park Assist
     (`5 km/h` forward / `3 km/h` reverse).
- **Diagnostic Conditioning & Connector (`J1`):**
  - Window-diagnostic resistor network (`100 kOhm` bleed + `1.0 kOhm` series) + `100 nF` RC debounce + Schottky/TVS
    clamps (`B5819W` `C8598`, `SMBJ24A` `C87268`) on all logic channels, plus two white night-locator backlight LEDs
    (`XL-2835UWC-02` `C2843876`).
  - Right-angle 6-pin / 8-pin positive-lock connector (`B6B-PH-SM4-TB(LF)(SN)` LCSC `C471518` or `43045-10A` LCSC
    `C22383215`) exiting at the bottom-inboard wire exit into `H6_BAR_RIGHT`.
