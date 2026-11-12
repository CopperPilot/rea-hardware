Owner changes for rk3588-devboard i1 (12 Nov). The thinner stackup is in and DRC passes; what fails is DDR length
matching (136 findings: byte lanes spread 11-16 mm against 1.5 mm, DQS P/N up to 60 ps), plus 4 P0 and 4 P1 from the
datasheet review and the look-alike judge (5/10).

1. **Make room for length tuning.** Each LPDDR4X sits about 2.3 mm from the SoC's ball field (about 3.9 mm ball to
   ball), and the DDR nets run almost entirely inside the ball fields, so there is nowhere to add serpentines. Open a
   tuning channel of about 6 mm between the SoC and each DRAM, keeping each DRAM's orientation and its decoupling with
   it.
   - **Space is tight:** U3 has only about 1.7 mm of courtyard clearance to the GPIO header J8, and moving U2 4 mm
     left clips the eMMC U9.
   - **So more than the DRAMs moves:** one way is the SoC U1 about 2.5 mm down and to the right together with the
     DRAMs; another is U9 about 3 mm down. Choose what fits the case, the heatsink and the connectors best.
   - **Contract:** check the result against `board.placement`. If a contract position changes, record it in
     `rea/spec_changes.yaml` with the reason.
   - **Why this is worth it:** a trial on a copy (12 Nov) moved one DRAM 4 mm out and re-routed its channel through
     the 6.3 mm gap. 47 of 50 nets then tuned automatically, and every lane came within 16 ps.

2. **Re-route the DDR lanes through the channel cleanly.** Take the shortest path from ball field to ball field,
   with no detours; the autorouter's scenic loops are what made some CA nets 2-4x their lane's length. Keep the rules
   that already pass:
   - impedance (the HS_* net classes from the stackup);
   - a solid reference plane under every DDR run;
   - at most 2 vias per net;
   - each byte lane on as few layers as possible.

   Leave straight runs in the channel: the serpentines go there.
3. **Match lengths:** the `length-tune` skill in `.copperpilot/skills/` adds serpentines in that channel from the
   gates' own targets (DQ/DM to their DQS within 16 ps, CA/CS/CKE to CK within 16 ps, DQS and CK P/N within 1 ps)
   and reports what still needs room. Finish what it leaves.
4. **Datasheet review:** fix the 4 P0 and 4 P1 in `build/rea/review-main.json`.
5. **Look:** the USB 3.0 port insert should be blue, like the reference; the judge flagged it.

Keep everything else.
