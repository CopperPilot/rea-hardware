Owner changes for rk3588-devboard i1 (11 Nov, night). The board is routed (8 unconnected items); what fails is DDR
quality. Keep the placement and the routing; fix these.

1. **Stackup: thinner dielectric so 40 ohm is reachable at a width that escapes the BGAs.** On today's stackup (0.17 /
   0.215 mm dielectrics) 40 ohm needs 0.23 mm, and only 0.15 mm passes between the LPDDR4X balls. Change the board to
   one of JLCPCB's published 8-layer 1.6 mm impedance stackups with thin prepreg (1080/2116 class, about 0.07-0.1 mm)
   between each DDR routing layer and its reference plane. Name the JLCPCB stackup and write its layer thicknesses
   and dielectric constants into the board's stackup (Board Setup) so `board.high_speed` and `board.ddr` compute
   impedance from it. Keep through-hole vias (no HDI), and keep the total thickness at 1.6 mm.
2. **DDR widths and gaps from that stackup.** Size DQ/DM/CA/CS/CKE for 40 ohm (CKE 50 ohm), and DQS/CK pairs for 80-90
   ohm differential, on the layer each net actually runs on. Re-width the existing tracks rather than rerouting. The
   pipeline's net classes (HS_* in the .kicad_pro) are re-sized from the new stackup; use their widths.
3. **Reference planes.** Every DDR track needs a solid GND plane on an adjacent layer under its whole length, at least
   12 mil from the plane edge; today many DDR runs have 0% plane coverage. Assign the layer next to each DDR routing
   layer as a GND plane, or move those runs onto layers that have one. No splits under DDR.
4. **Length matching.** Within each byte lane (DQ0-7 + DM vs that lane's DQS), within 16 ps (about 2.4 mm), and CA/CS/CKE
   vs CK within 16 ps; today the spreads are 14-16 mm. DQS P/N and CK P/N within 1 ps (today up to 60 ps). Use
   serpentines near the receiver end, outside the BGA field, at least 3W spacing between serpentine segments.
5. **The 8 unconnected items** (VCC_3V3_S3 x2, VDD_NPU_S0 x2, GMAC1_MDC, GMAC1_TXD3 and the rest).
6. **The DQS net names.** Some DQS nets are named after a DQ line (for example `DQS0P_DDR_CH0_DQ0_A`). Rename them to
   say what they are (`DDR_CH0_DQS0_P_A` style) in the schematic and keep the spec's groups matching.
7. **The judge's open item (R2, DDR routed and tuned)** closes with items 1-5; the judge looks again after them.

Keep everything else.
