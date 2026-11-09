- **Go to 6 layers** (owner, 3 Nov). On 4 layers only F.Cu and B.Cu could carry signals (In1 GND, In2 the +5 V/+3V3
  planes), B.Cu is mostly taken by the two CM5 connectors and spacers, and 12 slow nets stayed unrouted for three
  sessions (HDMI0_HOTPLUG, HDMI0_CONN_CEC, HDMI0_CONN_SCL, CC1, CC2, CAM_GPIO0, CAM_GPIO1, SCL0, PWR_BUT,
  UART0_RXD and their pull-ups).
- The board is now **6 layers, 1.6 mm, Lion Circuits Custom tier with impedance control**, on Lion's published 6-layer
  1.6 mm stack-up. Use F.Cu signal / In1 GND / In2 signal / In3 power (+5 V, +3V3) / In4 GND / B.Cu signal, or a
  better order if the datasheets call for it, as long as every high-speed pair (HDMI TMDS, CSI, USB) runs next to
  an unbroken GND plane and never crosses a split or a plane edge.
- Recompute the 100 ohm (HDMI, CSI) and 90 ohm (USB) differential widths and gaps for the new stack-up and update the
  net classes. Keep the existing placement and every high-speed route that still meets the new impedance and
  reference rules; route the slow nets on In2.
- The 8 x 15 mm CM5 antenna keepout covers **all six** copper layers. The camera socket keepout and the height zones
  stay as they are.
- Update the spec (board layers, stack-up, keepout layers, requirement R1's "4 layers" text), the fab package and the
  Lion BOM/CPL notes to 6 layers. Nothing else in the product changes.
