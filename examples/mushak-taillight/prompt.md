Build the rev A Tail, Stop, Rear Indicator & Number-Plate Lamp PCB (`mushak-taillight`) for the `mushak-e-scooter`.
In `src/rea_hardware/vehicle/parity/references.yaml` (`taillight.png` rear-section close-up) and
`render/vehicle_geom.py` (`standin:tail lamp` at `[-270.0, 0.0, 700.0] mm`, `50 x 160 x 60 mm`, mounted off the rev-6
`tail_loop` `tc = [-150, +-50, 703] mm`), the tail lamp is a wide horizontal light bar integrated into the rear tail
cowl above the rear fender and number plate. Include a `150 mm` harness service loop on `H8_TAILLIGHT` so rev-7 tail
length adjustments require zero PCB changes. Fabricated and assembled at JLCPCB using live in-stock LCSC parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md`):**
- **Form factor and stack-up:** `140 x 45 mm`, 2-layer `1.6 mm` FR-4, mounted vertically inside the `160 x 60 x 50 mm`
  IP65 PMMA tail-lamp housing via `4 x M3` mounting holes (`3.2 mm` drill).
- **Three Optical Zones (Matching `taillight.png`):**
  1. **Centre Dual-Intensity Tail / Stop Bar (`y = -42..+42 mm` on board):** 12x high-intensity red `SMD2835` LEDs
     (`XL-2835SURC-05`, LCSC `C2843878`, `625 nm`, `0.5 W`) arranged in a uniform horizontal signature bar. Driven by
     an `AL8860WT-7` (`TSOT-25`, LCSC `C125330`) constant-current driver with dual-level `CTRL` biasing:
     - **Tail (Position) Mode (`+12V_TAIL_PLATE` active):** `20 %` current (`~0.6 W`) for a smooth diffused red tail bar.
     - **Stop (Brake) Mode (`+12V_STOP` active via `BRAKE_F` / `BRAKE_R` / regen deceleration):** instantly steps
       `CTRL` to `100 %` current (`~3.5 W`).
  2. **Outboard Left & Right Rear Turn Indicators (`y = -68..-46 mm` and `y = +46..+68 mm`):** 4x amber `SMD2835` LEDs
     (`XL-2835UYC-02`, LCSC `C2843872`, `590 nm`) per side, each driven by its own regulated current stage
     (`AL8860WT-7`, LCSC `C125330`) from `+12V_TURN_RL` and `+12V_TURN_RR`.
  3. **Number-Plate Downlight (Bottom Edge, Facing `-z` Through Clear Lower Lens Window):** 3x cool-white `SMD2835`
     LEDs (`XL-2835UWC-05`, LCSC `C2843881`) along the lower edge powered from `+12V_TAIL_PLATE` to illuminate the
     rear registration plate (`[-260, 0, 560] mm` in `mass/items.yaml`).
- **Protection & Connector (`J1`):**
  - Reverse-polarity Schottky diodes (`SS34`, LCSC `C8678`) + `SMBJ24A` (`LCSC C87268`) transient clamp on all inputs.
  - Rear-entry 6-pin positive-lock SMD header (`B6B-PH-SM4-TB(LF)(SN)`, LCSC `C471518` or `43045-06` Micro-Fit) on
    `B.Cu` so zero connector hardware is visible through the lens on `F.Cu`.
