# Machine core (`src/rea_hardware/machine/`)

The pieces a vehicle and a robot both need. The e-scooter (`vehicle/`) and humanoid-oss (`robot/`) import them
from here. The old vehicle import paths still work through thin re-exports.

## What moved or was generalised

| Piece | Now | Was | Old path still works through |
|---|---|---|---|
| Mass-budget line (`Item`), `box_inertia`, `rod_inertia`, `combine`, YAML item loader | `machine/mass.py` | `vehicle/mass/budget.py` | imports in `budget.py` (`Item`, `combine`, ... and `_from_yaml`) |
| Subsystem / body roll-up and the independent-error band | `machine/mass.py` (`subsystem_rows`, `body_rows`, `sigma_kg`, `rollup`) | inline in `budget.budget()` | `budget.budget()` calls them; same output |
| New inertia primitives: `cylinder_inertia`, `capsule_inertia` | `machine/mass.py` | (new; used by the robot links and actuators) | – |
| ISO 6336 gear rating, ISO 281 bearing life | `machine/gearing/iso6336.py`, `iso281.py` | `vehicle/gearbox/` | `vehicle/gearbox/iso6336.py` / `iso281.py` are `sys.modules` aliases (same module object, so monkeypatching still works) |
| `write_metrics`, `first_time`, `longest_run` | `machine/metrics.py` (+ `to_jsonable`) | `vehicle/events/common.py` | re-exported from `common.py` |
| Scorecard row (`SimRow`) | `machine/scorecard.py` as `ScoreRow` | `vehicle/parity/scorecard.py` | `SimRow = ScoreRow` |
| Pass criteria, trial statistics (n, mean, worst, variance), test results, scorecard JSON / markdown | `machine/scorecard.py` | (new) | – |
| Run-log format and log schemas (sim and hardware) | `machine/runlog.py` | (new) | – |
| YAML test scenarios | `machine/scenario.py` | (new) | – |
| Bought-in actuator torque-speed envelope on a DC bus | `machine/actuator.py` | (new) | – |

## Left in `vehicle/` on purpose (too scooter-specific to share cleanly)

- **`vehicle/gearbox/design.py`**: the two-stage 10:1 KHK helical gearbox (fixed catalogue gears, layout in
  scooter coordinates, drum-brake case). Only the ISO standards under it are generic. The robot buys integrated
  RobStride actuators, so there is no robot gearbox to size in v1.
- **`vehicle/mass/budget.py` sources and `budget()` extras**: frame beam model, catalogue placements, wheel spin
  inertia about the axles and front/rear axle split. These are scooter geometry.
- **`vehicle/events/` simulation loop, `Recorder` and HDF5 replay**: these are tied to the scooter's RK4 multibody
  state vector (`IX`, `IB`, rider DOF). The robot uses MuJoCo and `machine/runlog.py`. Porting the scooter
  events to `RunLog` is possible later, but it would change the replay files the renderer reads.
- **`vehicle/powertrain/motor.py`**: hub PMSM with field weakening and a controller current map. The robot's
  actuators are modelled from vendor sheets only (`machine/actuator.py`).
- **`vehicle/parity/`**: the reference-parity gate (look-alike judge, camera, sheets). It is visual and specific to
  products with reference photos. Only the score row moved.
- **`vehicle/paths.py`**: the run folders on the external disk are mushak-specific.

## Units and conventions

- Mass items: CoM in mm, inertia in kg m² about the item's own CoM (the scooter's convention). The robot builds its
  items in mm from metre geometry.
- Scorecard statuses: PASS, FAIL, MISSING (fails), REPORTED (no pass mark), STUB (defined, not runnable yet; lists
  `needs`).
- Number tags in YAML comments and criteria follow the humanoid SPEC: C confirmed, P probable, I inferred,
  O owner decision, Prop proposal.
