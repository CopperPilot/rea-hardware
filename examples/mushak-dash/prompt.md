Build the rev A 7-inch Dashboard Display Carrier (`mushak-dash`) for the `mushak-e-scooter`. In the rev-6 frame and
renderer (`src/rea_hardware/vehicle/render/vehicle_geom.py`), the dashboard sits on the `steer` body above the
handlebar clamp at `[877.2, 0.0, 1155.5] mm` inside a `200 x 130 x 60 mm` IP65 front-bonded housing. Per `DESIGN.md`
section 11, it drives a 7-inch TFT display with Bluetooth phone connectivity and no cellular modem. Fabricated and
assembled at JLCPCB using live in-stock LCSC parts.

**What it has (all decided; see `docs/vehicle/PCB-PHASE.md`):**
- **Form factor and stack-up:** `165 x 100 mm`, 4-layer `1.6 mm` FR-4, mounting behind a standard 7.0-inch `800 x 480`
  / `1024 x 600` sunlit-readable RGB TFT panel (`165 x 100 mm` module outline) via `4 x M3` perimeter standoffs.
- **Dual-Processor Instant-On Architecture:**
  - **UI & BLE 5.0 Co-Processor (`U1`):** `ESP32-S3-WROOM-1-N16R8` (`16 MB Flash, 8 MB Octal PSRAM`, LCSC `C2913202`),
    providing BLE 5.0 phone pairing (caller ID, turn-by-turn navigation arrows, ride stats sync) and driving the
    7-inch RGB TFT over its 16-bit parallel RGB LCD peripheral (`FH12-40S-0.5SH(55)` LCSC `C202114` / `FH12-50S-0.5SH(55)`
    LCSC `C202116`) plus capacitive touch I2C (`FH12-6S-0.5SH(55)` LCSC `C202118`). Keep a copper-free antenna
    keep-out zone (`18 x 8 mm`) at the top board edge under the `ESP32-S3-WROOM-1` PCB antenna.
  - **Real-Time Vehicle & Tell-Tale Controller (`U2`):** `STM32G473RCT6` (`LQFP-64`, LCSC `C529361`), connected to
    `CAN_BODY` (`500 kbps`) via `SIT1042AQT` (`LCSC C5382541`) / `SN65HVD230DR` (`LCSC C12084`) + `PESD2CAN`
    (`LCSC C284078`) + `120 Ohm` split termination. Boots in `< 50 ms` to drive the statutory hardware tell-tale LEDs
    and backlight PWM even if the UI processor is rebooting, and streams decoded telemetry (`Speed_kmh`, `SoC_pct`,
    `Power_W`, `Drive_Mode`, `Est_Range_km`, cell/motor temperatures, fault codes) to `ESP32-S3` over `SPI` + `UART`.
- **Statutory Hardware Tell-Tale LED Bar (Top Bezel Window):**
  - Dedicated constant-current / buffered LED indicators along the top edge (`y = -70..+70 mm` on board):
    - Left Turn (`XL-2835UGC-02` Green, LCSC `C2843870`)
    - Right Turn (`XL-2835UGC-02` Green, LCSC `C2843870`)
    - High Beam (`XL-2835UBC-02` Blue, LCSC `C2843871`)
    - MIL / System Fault (`XL-2835UYC-02` Amber, LCSC `C2843872`)
    - Side-Stand Down / Park Inhibit (`XL-2835UYC-02` Amber, LCSC `C2843872`)
    - Battery / TSAL HV Fault (`XL-2835SURC-02` Red, LCSC `C2843869`)
    - Ready / Eco Mode (`XL-2835UGC-02` Green, LCSC `C2843870`)
- **Backlight Boost, Ambient Light Sensor & Power Tree:**
  - Constant-current white LED backlight boost converter `TPS61165DBVR` (`SOT-23-6`, LCSC `C58756`) driving the TFT
    backlight LED string (`~24 V` at `120–200 mA`) with PWM dimming controlled by the ambient light sensor.
  - Digital ambient light sensor `VEML7700-TT` (`LCSC C1850416`) at the top bezel light-pipe window for automatic
    day/night theme and `1000 cd/m2` -> `100 cd/m2` brightness scaling.
  - Automotive `+12V_IGN` / `+12V_BATT` input via `J1` (`43045-10A`, LCSC `C22383215`) with reverse-polarity protection,
    `SMBJ24A` (`LCSC C87268`), `TPS54302DDCR` (`5 V 3 A` buck, LCSC `C311983`), and dual `AMS1117-3.3` (`LCSC C6186`)
    rails (`+3V3_CAN` and `+3V3_UI`), plus a sealed service `USB-C` receptacle (`TYPE-C-31-M-12`, LCSC `C165948`) for
    firmware flashing.
