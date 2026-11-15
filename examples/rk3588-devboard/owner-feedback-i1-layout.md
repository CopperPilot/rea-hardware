Owner changes for rk3588-devboard i1 (resumed for layout). The schematic is complete and in `hardware/`. It was
built one sheet at a time: root `rk3588-sbc.kicad_sch` plus `power`, `soc`, `ddr`, `storage`, `hdmi`, `ethernet`,
`usb` and `gpio_debug` sub-sheets, 330 parts, all 14 RK3588 units, ERC 0 errors. **Do not redraw or restructure
the schematic.** Change it only to fix a gate finding, and keep ERC at 0.

Now lay out the PCB in stages. **Each turn must end with the next stage saved in `hardware/rk3588-sbc.kicad_pcb`.**
Turns are cut at 45 minutes, and only `hardware/` counts. Do not end a turn after describing a plan: do the stage,
save it, run the gates, then report.

1. **Placement.** Update the PCB from the schematic so every footprint is on the board. Then place:
   - the RK3588 first;
   - both K4UBE3D4AB DRAMs tight to their DDR0/DDR1 ball fields;
   - the RK806-1 and the RK860-2/3 next to the SoC power balls they feed;
   - decoupling capacitors on the back under their balls;
   - the connectors on the edges the spec gives;
   - mounting holes as in the spec.
   `board.contract` must pass. Save.
2. **DDR fanout.** Fan out the SoC DDR ball fields and both DRAMs, using dog-bone vias of the via size in the spec
   and the board's DDR layers: Rockchip's 8-layer template routes DDR on L1, L6 and L8. Add a ground return via
   next to each signal via that changes reference. Save.
3. **DDR byte lanes and command/address.** Route each byte lane, DQ0-7 + DM + DQS_P/N, as one group on a single
   layer where you can. Then route CA/CS/CKE with CK_P/N. Meet the `board.ddr` rules:
   - DQ/DM within 16 ps of their DQS;
   - CA within 16 ps of CK;
   - P/N within 1 ps;
   - DQS within 40 ps of CK;
   - 40 ohm single-ended, 80-90 ohm differential;
   - solid reference plane, at most 2 vias per net.
   Use the gate's per-lane delay report to tune (serpentines on the short nets). Save after each channel.
4. **High speed.** HDMI TMDS (100 ohm), USB 3 (90 ohm) and the RGMII/MDI pairs: matched and on impedance per
   `board.high_speed`. Save.
5. **The rest.**
   - Power: wide pours or planes for each RK806/RK860 rail, with vias sized for the current.
   - Remaining signals.
   - Ground stitching.
   - DRC clean, then refill zones.

Keep everything else in the spec. If a server tool fails, report the tool name and error verbatim, and carry on
with what you can do in `hardware/`.
