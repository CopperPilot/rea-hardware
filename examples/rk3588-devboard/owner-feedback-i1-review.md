Owner changes for rk3588-devboard i1 (15 Nov). The board now passes every gate, the film and the look-alike judge
(9/10); DDR and high-speed are clean. What is left is the datasheet review: 4 P0 and 5 P1 in `build/rea/review-main.json`.
Fix all nine without disturbing the DDR channel, its routing or its length matching (re-check `board.ddr` and
`board.high_speed` after any change near the DRAMs).

**P0**
1. **Debug UART:** J9 must carry the BootROM/U-Boot console, UART2_M0 (U1.P29/R29), not UART9_M1.
2. **RK860-3 pair (U5, U6):** both answer at I2C address 0x43 on I2C0. Give them distinct addresses (the RK860-2/-3
   variants, or separate buses, as the RK3588 reference design does), and do not feed VDD_NPU_S0 through a single 0402
   0 Ω (R7): size the path for the rail's current.
3. **USB 3.0 / PHY:** add the 100 nF series AC-coupling capacitors on every SSTX pair, and connect the USB/DP PHY REXT
   pins (U1.AP7, U1.AH16) to their reference resistors per the datasheet.
4. **IO domains:** VCCIO4 (U1.H21), the GPIO1 bank (1.8 V) and HDMI HPD (U1.B26) must match the voltage of everything
   they connect to. Level-shift or re-bank the 3.3 V signals so no 1.8 V pin sees 3.3 V.

**P1**
5. **Decoupling:** the RK3588 core rails need the datasheet's full decoupling, not one bulk capacitor per rail. Move
   the RTL8211F buck inductor L14 next to U10 (it is 46.6 mm away).
6. **DRAM and boot:** add 10 kΩ pull-downs on the LPDDR4X RESET_N (U2.T11, U3.T11). Make the eMMC U9 part number match
   the spec's capacity. Pull the Maskrom R8 to AVDD_1V8_S0, not VCC_1V8_S3.
7. **Protection:** add ESD protection and current-limited switches on J2 (CC), J3 (microSD), J4 (HDMI DDC/CEC/HPD),
   J8 (the GPIO pins and its 3.3 V/5 V rails) and SW1-SW3.
8. **USB-C PD input J1:** connect the HUSB238 GATE (U7.10) so it controls the input switch, and add VBUS/CC TVS.
9. **Power:** VCC_3V3_S0 must not hang off the 500 mA PLDO4 alone (use the RK806 BUCK8 path with a load switch, as the
   reference does), and the 5 V buck inductor L1 must be rated for the 5 A load.

Keep everything else: placement, the DDR channel and its tuning, the case and the look.
