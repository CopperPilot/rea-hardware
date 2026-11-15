# IP67 enclosure notes (flat slab pack, phase 1b / rev 7)

**Construction (5052-H32).**
- **Tub:** one 3.0 mm blank cut and bent up on four sides at JLCCNC (flat pattern inside 800 mm); the four
  corner seams are TIG-welded by a local shop (JLCCNC bends but does not weld), then leak-tested.
- **Flange:** a 3.0 mm picture-frame flange, 6.0 mm wide with R 15 plan corners,
  TIG-welded round the wall tops (continuous seam inside and out).
- **Lid:** 2.5 mm, on a closed-cell silicone sponge gasket (2.5 mm free, ~40 % compression), M5 A2 bolts into
  closed-end rivet nuts in the flange at <= 60 mm pitch with compression limiters. The lid top is at z
  280 mm, recessed 20.15 mm below the floor-rail tops (z 300.15 mm): the floorboard lies on the
  rails over the cell bay forward of the x = 455 mm seat-frame hoop.
- **Rear lid connector zone:** behind the x = 455 mm seat-frame hoop (under the hinged seat front, protected from the
  rider's feet and from road spray), the flat z = 280 mm lid carries the 2-pole HV receptacle
  (Amphenol Excel|Mate S HVSL800022A16I 2-pole HV panel receptacle + HVSL800062A125 straight plug (built-in HVIL, IP67/IP6K9K)), the 12-pin LV connector, and the GORE PolyVent High Airflow PRO, M12 x 1.5 screw-in, all pointing up with radial/flange
  O-ring seals. No raised HV box is used in rev 7 (switchgear sits inside the rear floor bay under the lid).
- **Mount lugs:** 4 mm 5052, TIG-welded to the side walls; no fastener passes through the tub.

**Penetrations.** Only the rear lid zone under the seat front: 1 x Amphenol Excel|Mate S HVSL800022A16I 2-pole HV panel receptacle + HVSL800062A125 straight plug (built-in HVIL, IP67/IP6K9K) (2-pole with built-in HVIL
pins, IP67/IP6K9K mated with HVSL800062A125; protective cap for the unmated pack), one DT 12-pin LV connector, one
GORE PolyVent High Airflow PRO, M12 x 1.5 screw-in. No glands, no maintenance plugs.

**Water path.** The tub floor is the lowest point of the chassis between the wheels (pack bottom z
161.8 mm at kerb + rider): road spray hits a welded floor and walls with
no penetrations; the connectors sit on the rear lid at z = 280 mm inside the body shell under
the hinged seat front (S13).

**Insulation.** FR sheet over the top plates; insulating gap pad (>= 4 kV class) under the bottom plates; the PACK- strip
is Kapton + PET sleeved in its side lane; FR-4 barrier between the cells and the rear switchgear bay; creepage >= 4 mm
between nets (check against IEC 60664-1 at 67 V when the plates are drawn).

**Verification.** IEC 60529 IP67 (1 m, 30 min) after a thermal-shock soak; production pressure-decay test through the
vent port; insulation >= 500 Ohm/V at 500 V DC after immersion (S9).
