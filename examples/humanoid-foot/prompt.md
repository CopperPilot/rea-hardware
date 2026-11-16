Build the rev A foot sensor board for humanoid-oss, an open-source 26-DOF humanoid (one board per foot; spec
~/Projects/humanoid-oss/SPEC.md, section 8, and the "Owner decisions" table: per-foot contact sensing with at least
3 load cells so the controller can compute the centre of pressure). Do not copy any Unitree design.

What it does:
- Four load-cell (or force-sensor) channels at the foot corners, with excitation and a 24-bit ADC, at >= 500 Hz per
  channel.
- A small MCU that timestamps and sends the readings over a robust digital link (CAN FD or RS-485) to the joint-bus
  board, with a connector carrying power and the link through the ankle.
- Optional footprint for a foot IMU.
- Tolerates impacts and vibration (rugged connectors, strain relief).

It mounts bare inside the foot shell (conformal coat). JLCPCB fab and assembly with in-stock LCSC parts.
