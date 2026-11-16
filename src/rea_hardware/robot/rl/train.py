"""Train the humanoid-oss RL locomotion policy with PPO (brax) in MJX, with domain randomisation (robot/rl/env.py).
Needs the ``robot-rl`` extra and a GPU.

    rea-hw robot rl-train [--steps 150e6] [--envs 4096] [--out /media/NG/rea-hardware/scratch/humanoid-rl/run1]
                          [--restore EARLIER_RUN/state_<steps>.pkl]

Writes into ``out``: ``progress.jsonl`` (eval reward and reward terms per evaluation, plus the training envs'
episode metrics such as the command-curriculum level), ``ckpt_<steps>.npz`` (policy weights at each evaluation),
``state_<steps>.pkl`` (normaliser, policy and value parameters, to continue a run with ``restore``),
``policy.npz`` + ``policy.json`` (final policy for robot/rl/policy.py, and the full training config). Copy the final
pair into the package (robot/data/policies/) to make it the default.
"""

from __future__ import annotations

import functools
import json
import time
from pathlib import Path

import numpy as np

from . import common as C

PPO = {"num_timesteps": 150_000_000, "num_evals": 16, "episode_length": 1000, "normalize_observations": True,
       "unroll_length": 20, "num_minibatches": 32, "num_updates_per_batch": 4, "discounting": 0.97,
       "learning_rate": 3e-4, "entropy_cost": 5e-3, "num_envs": 4096, "batch_size": 256, "max_grad_norm": 1.0,
       "clipping_epsilon": 0.2, "reward_scaling": 1.0, "num_eval_envs": 256, "seed": 0}
NET = {"policy_hidden_layer_sizes": [256, 256, 128], "value_hidden_layer_sizes": [256, 256, 256, 256],
       "activation": "swish"}


def export_params(params) -> dict[str, np.ndarray]:
    """brax PPO params -> flat numpy arrays (normaliser mean / std, Dense layers in order)."""
    norm, pol = params[0], params[1]
    out = {"obs_mean": np.asarray(norm.mean, np.float32), "obs_std": np.asarray(norm.std, np.float32)}
    layers = pol["params"]
    names = sorted(layers, key=lambda k: int(k.split("_")[-1]))
    for i, k in enumerate(names):
        out[f"w{i}"] = np.asarray(layers[k]["kernel"], np.float32)
        out[f"b{i}"] = np.asarray(layers[k]["bias"], np.float32)
    return out


def train(out: Path | str, variant: str = "rs03", steps: float | None = None, num_envs: int | None = None,
          env_config: dict | None = None, seed: int = 0, restore: Path | str | None = None, log=print) -> Path:
    import pickle

    import jax
    from brax.training.agents.ppo import networks as ppo_networks
    from brax.training.agents.ppo import train as ppo
    from flax import linen

    from ..description import load
    from .env import HumanoidJoystick, randomize
    from .policy import NumpyPolicy

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    desc = load(variant=variant)
    env = HumanoidJoystick(desc, env_config)
    cfg = dict(PPO)
    if steps:
        cfg["num_timesteps"] = int(steps)
    if num_envs:
        cfg["num_envs"] = int(num_envs)
    cfg["seed"] = seed
    net = dict(NET)
    meta = {"variant": variant, "ppo": cfg, "network": net, "env": env.cfg, "reward": __import__(
        "rea_hardware.robot.rl.env", fromlist=["REWARD"]).REWARD, "obs_size": C.OBS_SIZE, "act_size": C.ACT_SIZE,
        "action_scale": C.ACTION_SCALE, "policy_dt": C.POLICY_DT, "gains": C.RL_GAINS,
        "jax": jax.__version__, "devices": [str(d) for d in jax.devices()],
        "restored_from": str(restore) if restore else None}
    (out / "config.json").write_text(json.dumps(meta, indent=2, default=str))

    make_net = functools.partial(ppo_networks.make_ppo_networks,
                                 policy_hidden_layer_sizes=tuple(net["policy_hidden_layer_sizes"]),
                                 value_hidden_layer_sizes=tuple(net["value_hidden_layer_sizes"]),
                                 activation=linen.swish)
    t0 = time.time()
    prog = (out / "progress.jsonl").open("a")

    def progress(step, metrics):
        row = {"steps": int(step), "wall_s": round(time.time() - t0, 1)}
        row.update({k: float(v) for k, v in metrics.items() if np.ndim(v) == 0})
        prog.write(json.dumps(row) + "\n")
        prog.flush()
        if "eval/episode_reward" in row:
            log(f"[rl] {step / 1e6:7.1f} M steps  {row['wall_s']:7.0f} s  eval reward "
                f"{row['eval/episode_reward']:8.2f}  len {row.get('eval/avg_episode_length', 0):6.0f}")
        elif "episode/level" in row:  # training envs: episode sums, shown as per-step means
            n = max(row.get("episode/length", 0.0), 1.0)
            log(f"[rl] {step / 1e6:7.1f} M steps  {row['wall_s']:7.0f} s  train: level {row['episode/level'] / n:.2f}"
                f"  speed {row.get('episode/speed', 0) / n:.2f} / cmd {row.get('episode/cmd_speed', 0) / n:.2f} m/s"
                f"  touchdowns/s {row.get('episode/touchdowns', 0) / n / C.POLICY_DT:.2f}  len {n:5.0f}")

    def save_ckpt(step, make_policy, params):
        np.savez(out / f"ckpt_{int(step):010d}.npz", **export_params(params))
        with (out / f"state_{int(step):010d}.pkl").open("wb") as fh:
            pickle.dump(jax.device_get(params), fh)

    restore_params = None
    if restore:
        with Path(restore).open("rb") as fh:
            restore_params = pickle.load(fh)

    rand = functools.partial(randomize, env=env)
    make_inference, params, _ = ppo.train(environment=env, network_factory=make_net, randomization_fn=rand,
                                          progress_fn=progress, policy_params_fn=save_ckpt,
                                          restore_params=restore_params, restore_value_fn=True,
                                          log_training_metrics=True, training_metrics_steps=2_000_000,
                                          **{k: v for k, v in cfg.items()})
    arrays = export_params(params)
    np.savez(out / "policy.npz", **arrays)
    # check the numpy forward pass against brax's deterministic policy on random observations
    pol = make_inference(params, deterministic=True)
    obs = np.random.default_rng(0).normal(size=(64, C.OBS_SIZE)).astype(np.float32)
    a_jax = np.asarray(jax.vmap(lambda o: pol(o, jax.random.PRNGKey(0))[0])(obs))
    a_np = NumpyPolicy(arrays).act_batch(obs)
    err = float(np.max(np.abs(a_jax - a_np)))
    meta["export_check_max_abs_err"] = err
    meta["train_wall_s"] = round(time.time() - t0, 1)
    (out / "policy.json").write_text(json.dumps(meta, indent=2, default=str))
    log(f"[rl] done in {meta['train_wall_s']} s; numpy vs jax policy max |da| = {err:.2e}; wrote {out / 'policy.npz'}")
    return out / "policy.npz"
