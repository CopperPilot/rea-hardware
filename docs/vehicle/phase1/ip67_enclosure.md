# IP67 enclosure notes (pack TSAC)

**Construction (JLCCNC sheet metal, 5052-H32, clear anodised).**
- **Tub:** 4.0 mm floor plate and 2.5 mm walls, bent with a 6 mm outward lid flange at the top.
  - Corner and floor seams are TIG-welded (preferred, watertight by construction).
  - Alternative: riveted with an MS-polymer seam sealant inside and out.
  - JLCCNC lists bending, not welding, on its sheet-metal page. Welding is an open question: a local TIG shop is the
    fallback.
- **Lid:** 2.5 mm, with a welded 2.5 mm hump hat over x 615.0-820.5 mm.
- **HV bay box:** 2.5 mm, bolted to the tub rear wall through an O-ring-sealed flange around the pass-through cut-out.
  The tower lid carries the maintenance plugs, the voltage indicator and the vent.
- **Size:** every flat pattern is within JLCCNC's 800 mm limit (layout_report.md).

**Seal.**
- **Gasket:** closed-cell silicone sponge (2.5 mm free, ~40 % compression to 1.5 mm, 6 mm wide) on the outward
  flange.
- **Clamping:** M5 A2 bolts into closed-end (blind) rivet nuts at <= 60 mm pitch (~34 bolts), with steel compression
  limiters so the flange is not over-crushed.
- **Gasket corners:** moulded or vulcanised; no butt joints at corners.
- **Notch:** the flange turns inward (the notched top-row cells are absent there).
- **Mounts:** M8 studs into the floor are welded-in or PEM blind studs. No through-holes in the floor.

**Penetrations.**
- **HV:** 2 x 2 x Amphenol SurLok Plus 8 mm panel receptacle (single pole, keyed TS+ / TS-), IP67 mated, IP67 mated. A cap is needed for the unmated, stored pack (FS EV 5.3.6 dummy
  connector).
- **LV:** one DT-class 12-pin sealed connector (12 V, CAN, SDC, TSAL indicator, HVIL, AIR coils).
- **Maintenance plugs:** IP67 class is required of the chosen MSD (open).
- **No cable glands:** none are used, because all wiring is on connectors.

**Breathing and pressure.**
- **Vent:** GORE PolyVent High Airflow PRO, M12 x 1.5 screw-in (GORE Screw-In Series data sheet (https://www.gore.com/node/1819, https://kr.gore.com/system/files/2025-04/gore-ptv-screwin-datasheet-en.pdf): IP68 (2 m, 1 h) and IP69K; 7600 ml/min typical at 70 mbar) on the tower lid, which is the highest point and protected under the
  seat. It equalises pressure from the 40 degC daily swing and altitude, so the gasket is not loaded.
- **Pressure relief:** FS EV 5.5.19 also needs a pressure relief for a sealed TSAC (cell venting). Fit a degassing
  vent or a burst disc in the lid (open).

**Insulation (FS EV 5.4.1, conductive TSAC).**
- **Lid and walls:** 0.25 mm FR liner under the lid; insulating thermal pads (1 mm, >= 4 kV class) between the outer
  busbars and the side walls.
- **Floor:** a 1 mm gap pad between the cells (cans are at cell potential under the wrap) and the floor.
- **Segment walls:** FR-4 segment walls and an FR-4 HV barrier.
- **Creepage / clearance:** >= 4 mm between nets on the plates (1.5 mm plate gaps are inside FR-4 or under
  insulating film; check against IEC 60664-1 at 67 V once the plates are drawn).

**Verification.**
- IP67 per IEC 60529: 1 m, 30 min immersion of the closed pack.
- Production: a pressure-decay leak test of every pack through the vent port.
- Thermal: a thermal-shock soak before the immersion test, so the gasket is tested hot / cold.
- Insulation: pack-to-chassis insulation >= 500 Ohm/V (S9) measured at 500 V DC after the immersion.

**Water path from the road.**
- **Floor:** the pack floor sits 45 mm above the floor tubes. Road spray
  hits the floor and walls, which have no penetrations.
- **Connectors:** all connectors face rearward / up inside the body under the seat (S13 spray).
