# mushak gearbox ratings (ISO 6336:2019 methods B/C, own implementation)

Rated input 22.5 N m (motor peak 16 N m), max input 7900 rpm, oil nu40 100 mm2/s.

| stage | gear | part | z | m_t | b | S_H static 22.5 | S_F static 22.5 | S_H endur. 22.5 | S_F endur. 22.5 | S_H endur. 16 | S_F endur. 16 | sigma_H 22.5 | sigma_F 22.5 | KHK T_bend / T_surf |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | pinion | KHG2-18L | 18 | 2.0 | 16 | 1.87 | 5.90 | 0.88 | 1.92 | 0.93 | 2.26 | 942 | 251 | 48.6 / 29.5 |
| 1 | wheel | KHG2-60R | 60 | 2.0 | 16 | 1.87 | 6.16 | 0.88 | 2.01 | 0.93 | 2.38 | 942 | 241 | 225 / 408 |
| 2 | pinion | KHG2.5-20R | 20 | 2.5 | 20 | 1.83 | 5.08 | 0.85 | 1.66 | 0.93 | 2.05 | 962 | 290 | 111 / 75.0 |
| 2 | wheel | KHG2.5-60L | 60 | 2.5 | 20 | 1.83 | 5.21 | 0.85 | 1.71 | 0.93 | 2.11 | 962 | 283 | 439 / 815 |

S12 (static peak at 22.5 N m): S_H min 1.83 (mark 1.1), S_F min 5.08 (mark 1.4): PASS. peak 22.5 N m at the motor, K_A = 1 (the rating torque is the peak), static life factors (Z_NT 1.6 / Y_NT 2.5, N_L <= 1e5 / 1e3); fatigue is checked separately by the ISO 6336-6 spectrum (life >= 100,000 km). The 'endurance' columns (22.5 N m held for 1e10 cycles) are a stricter information-only view.

| stage | u | a | eps_alpha | eps_beta | KV (1000 rpm) | KV (7900 rpm, half load) | KHbeta | KFbeta | KHalpha | ZH | Zeps | Zbeta | Ybeta | v at 7900 rpm |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 3.333 | 78 | 1.657 | 1.003 | 1.020 | 1.238 | 1.714 | 1.486 | 1.320 | 2.416 | 0.777 | 1.037 | 1.019 | 14.9 m/s |
| 2 | 3.000 | 100 | 1.671 | 1.003 | 1.006 | 1.109 | 1.475 | 1.331 | 1.166 | 2.416 | 0.774 | 1.037 | 1.019 | 6.2 m/s |

## Spectrum life (ISO 6336-6 Miner, K_A 1.25, Y_M 0.85)

| case | stage | gear | flank life km | root life km |
|---|---|---|---|---|
| nominal_16Nm | 1 | pinion | 1,117,187 | inf |
| nominal_16Nm | 1 | wheel | 3,723,956 | inf |
| nominal_16Nm | 2 | pinion | 2,062,204 | inf |
| nominal_16Nm | 2 | wheel | 6,186,613 | inf |
| low_16Nm | 1 | pinion | 2,687,386 | inf |
| low_16Nm | 1 | wheel | 8,957,955 | inf |
| low_16Nm | 2 | pinion | 4,968,033 | inf |
| low_16Nm | 2 | wheel | 14,904,100 | inf |
| high_16Nm | 1 | pinion | 558,593 | inf |
| high_16Nm | 1 | wheel | 1,861,978 | inf |
| high_16Nm | 2 | pinion | 1,031,102 | inf |
| high_16Nm | 2 | wheel | 3,093,307 | inf |
| nominal_22p5Nm_scaled | 1 | pinion | 131,253 | inf |
| nominal_22p5Nm_scaled | 1 | wheel | 437,509 | inf |
| nominal_22p5Nm_scaled | 2 | pinion | 223,241 | inf |
| nominal_22p5Nm_scaled | 2 | wheel | 669,724 | inf |

## Bearings (ISO 281 L10, 90 % reliability)

| position | bearing | C kN | P_mean N | L10 Mrev | needed Mrev | L10 km |
|---|---|---|---|---|---|---|
| input_A | 6203 | 9.95 | 409 | 14389 | 676 | 2,127,148 |
| input_B | 6203 | 9.95 | 139 | 365670 | 676 | 54,057,493 |
| intermediate_A | 6205 | 14.80 | 1168 | 2035 | 203 | 1,002,928 |
| intermediate_B | 6205 | 14.80 | 534 | 21334 | 203 | 10,512,626 |
| output_A | 6206 | 20.30 | 1228 | 4514 | 68 | 6,673,067 |
| output_B | 6205 | 14.80 | 316 | 102565 | 68 | 151,623,463 |
