Owner changes for rk3588-devboard i1 (15 Nov, PCB round). The datasheet-review fixes are in the schematic (9 commits:
J9 on UART2_M0, RK860 address split and VDD_NPU_S0 tie, USB3 AC-coupling caps and REXT resistors, 1.8 V IO domains,
decoupling, DRAM reset pull-downs, eMMC, Maskrom pull-up, ESD and current-limited switches, the PD input switch and
TVS, the BUCK8 VCC_3V3_S0 path and the 5 V inductor). A PCB update was started and may be partly on disk.

1. Bring the PCB in line with the schematic: place the new parts next to the pins they serve, outside the DDR
   channel between the SoC and the DRAMs, route them, and keep DRC clean.
2. Keep the DDR routing and length matching as they are: board.ddr and board.high_speed must stay passing.
3. Re-run the datasheet review; close anything still open.
4. Keep everything else (placement contract, case, look: the judge scored 9/10).
