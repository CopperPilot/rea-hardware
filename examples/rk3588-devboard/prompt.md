Build a rev A single-board Linux computer around the Rockchip RK3588. It is a learning and bring-up board, not a
product. The point of the exercise is the hard part, done properly: the 8-layer stack-up, fanning out the
1088-ball SoC, routing the LPDDR4X memory to Rockchip's rules, the PMIC power tree and its sequencing, HDMI and
USB 3 impedance-controlled routing, and placing the connectors sensibly. Fabricated and assembled at JLCPCB.

**What it has (all decided with the owner; anything not listed is out of scope for rev A):**
- **SoC: RK3588**, the full chip (FCBGA-1088, 23 x 23 mm, 0.65 mm pitch, LCSC C5156490). Its symbol, footprint and
  ball table are a verified part (`rea-hw ref rk3588`): use them. Not the RK3588S: its 0.4 mm pitch would need HDI
  microvias.
- **Memory: 8 GB LPDDR4X**, two x32 200-ball packages making the 64-bit bus: 2x Samsung K4UBE3D4AB-MGCL (LCSC
  C5827966). The topology follows Rockchip's hardware design guide and the reference boards below. Place both
  packages within a few millimetres of the SoC, and route every byte lane and the command/address/clock groups to
  the guide's length, skew, impedance and reference-plane rules. The `board.ddr` gate checks them.
- **Boot and storage:**
  - microSD slot (push-push), 3.3 V with 1.8 V signalling as in the reference;
  - 32 GB eMMC 5.1, soldered (pick one LCSC stocks);
  - no SPI NOR.
  - A **maskrom button** forces USB download mode, for recovery through the USB-C device port with Rockchip's
    tools.
- **Power in:** one USB-C power-only port, about 20 W.
  - A HUSB238 PD sink negotiates 12 V (no software needed), falling back to 5 V.
  - A 12 V-to-5 V buck makes the 5 V system rail.
  - An **RK806-1 PMIC** supplies the SoC, DRAM and I/O rails, with **RK860-2 and RK860-3** bucks for the big CPU
    cores, GPU and NPU, as in the reference designs.
  - Follow the reference rail map and power-on sequence exactly.
  - Test points on every rail.
- **HDMI:** one HDMI Type-A output, 4K60 target. It needs ESD protection, DDC level shifting, a 5 V connector supply
  with current limit, and 100 ohm differential TMDS routing.
- **Ethernet:** one Gigabit port, RTL8211F over RGMII, with a 25 MHz crystal and an RJ45 with integrated magnetics.
- **USB:**
  - one USB 3.0 Type-A host (90 ohm pairs, current-limited 5 V switch, ESD);
  - one USB 2.0 Type-A host (5 V switch, ESD);
  - one USB-C device port (USB 2.0 is enough) on the SoC's OTG controller, for flashing.
- **GPIO:** a 40-pin 2.54 mm header in the Raspberry Pi layout, at 3.3 V. Use banks whose I/O supply is 3.3 V.
  Bring out UART, I2C, SPI and PWM, plus 5 V and 3.3 V power pins, with series resistors and ESD.
- **Debug:**
  - a 3-pin UART header (TX, RX, GND) on the debug UART (1.5 Mbaud);
  - maskrom, reset and power buttons (power goes to the PMIC's power-on pin);
  - a power-good LED and a user LED;
  - a 24 MHz main crystal, and a 32.768 kHz RTC crystal.
- **Cooling:** a bought aluminium heatsink on a thermal pad over the SoC, held by mounting holes around the SoC.
  Add a 5 V fan header (2-pin, PWM-capable if a spare GPIO allows).

**Reference designs.** Start from these schematics, stripped down to the list above; none publishes its layout:
- FriendlyELEC NanoPC-T6, an 8-layer RK3588 board with two LPDDR4X x32 packages, RK806 and RK860s:
  https://wiki.friendlyelec.com/wiki/images/9/97/NanoPC-T6_2301_SCH.PDF
- Radxa ROCK 5B v1.45 (RK3588, RK806-1, RK860-2/-3, LPDDR4X):
  https://dl.radxa.com/rock5/5b/docs/hw/radxa_rock_5b_v1450_schematic.pdf
- Rockchip RK3588 Hardware Design Guide (V1.3 English, public mirror):
  https://github.com/mfkiwl/RK3588-custom
- RK3588 datasheet: https://www.lcsc.com/datasheet/C5156490.pdf

Cite the page or section behind each decision in `decisions`.

**Board:**
- **Size and stack-up:** Pico-ITX, 100 x 72 mm, 8 layers, 1.6 mm, controlled impedance, on one of JLCPCB's 8-layer
  impedance stack-ups.
  - Use 50 ohm single-ended, and 90 ohm (USB) and 100 ohm (HDMI) differential, per Rockchip's guide; DDR
    impedances per the guide.
  - Give the DDR and high-speed layers solid adjacent reference planes.
- **Vias:** fan the BGA out with through-hole vias, either 0.15 mm drill / 0.25-0.3 mm pad dog-bones or
  via-in-pad (epoxy-filled and capped; it is JLCPCB's default on 6+ layers). Do not use blind, buried or laser
  microvias.
- **Fine features:** JLCPCB's minimums: 3.5/3.5 mil trace/space, 3 mil inside BGA fanout.
- **Placement:**
  - The SoC near the middle, with the DRAM tight to it.
  - The PMIC and core bucks right beside the SoC power balls.
  - HDMI, Ethernet and both USB-A ports along one long edge.
  - The 40-pin header along the opposite long edge.
  - The USB-C power and USB-C device ports, the buttons and the UART header on a short edge.
  - Four M2.5 mounting holes.

**Enclosure:** a bare board on four standoffs with a bought heatsink, plus a simple 3D-printed tray (bumper) it sits
in on a desk. The tray has openings for every connector and the buttons, and a cut-out around the header.

**Order:** 5 PCBs, 2 assembled at JLCPCB (Standard PCBA, X-ray for the BGAs). All parts JLCPCB/LCSC stock.

Record these as bring-up risks in `decisions`:
- **DRAM:** DRAM training depends on Rockchip's DDR init blob (rkbin `rk3588_ddr_lp4_*`); confirm the chosen
  LPDDR4X part is on Rockchip's support list.
- **Power sequencing:** a wrong PMIC configuration can leave the SoC unpowered or damage it. Reuse the reference
  rail map.
- **Documents:** Rockchip's full design guide and layout rules come from unofficial mirrors.
- **Bring-up order:** power, UART, DRAM, boot, then HDMI, Ethernet and USB.

**The input image** is an indicative top-view layout sketch drawn for this brief, not a photo. Use it for which
edge each connector goes on and the rough positions of the SoC, DRAM, PMIC and storage. Exact positions, and the
mounting-hole clearances around the connectors, are the layout's to decide.
