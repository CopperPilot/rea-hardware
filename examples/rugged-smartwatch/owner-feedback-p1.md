- **Fix the two P1s the last review left open (owner, 3 Nov: every P0 and P1 is fixed before release).**
- **F2 (charging input fuse):** the board carries ASMD0603SL100-12V (12 V, 1.0 A hold / 2.0 A trip), not the spec's
  part. Use a resettable fuse rated for at least 24 V (so it survives D2's 20 V clamp when it trips) that trips at or
  below 1.0 A (hold about 0.35-0.5 A), in stock at the board's fab, so D1 (1.0 A) and U8 (1.5 A) are protected. Make
  the schematic, PCB, BOM and spec agree.
- **U6 OVP vs U8:** U8 (LM66100DCKR) is 5.5 V recommended / 6.0 V absolute maximum, and U6's OVP window
  (V_FB 1.26 V ±4%) reaches 6.0 V. Note that no divider alone fits: an OVP that never trips on a 5.25 V USB input
  cannot also stay under 5.5 V at the top of the reference tolerance. Choose a real fix and show the numbers in the
  review notes: for example a clamp on /VCHG_PROT that holds U8 below its absolute maximum through U6's turn-off
  delay, or an ideal diode / power path rated for 6.5 V or more in place of U8. Normal USB input (4.75-5.5 V) must
  never trip the OVP.
