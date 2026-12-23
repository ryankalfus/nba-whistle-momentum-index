"""Development harness for `foul-predictor-v2` (rolling-origin folds on 2020-21 to 2023-24 only).

Every table is read through ``foul_lock`` under ``foul_guard``. The harness refuses the two retrospective test
seasons unless the caller passes ``allow_test=True`` (used once, by ``score_test.py``), and the 2026-27 season is
unknown to ``foul_lock`` and always refused.
"""

from __future__ import annotations

from pathlib import Path

from whistle_research import foul_guard

foul_guard.install()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from whistle_research import foul_features, foul_lock  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
STAGE2 = ROOT / "output/foul-study/stage2"
FEATURES_DIR = STAGE2 / "features_v5"
STATE_DIR = STAGE2 / "state_v3"
SEQUENCE_DIR = STAGE2 / "sequences_v3"
DEV_SEASONS = ("2020-21", "2021-22", "2022-23", "2023-24")
TEST_SEASONS = ("2024-25", "2025-26")
FOLDS = {"2021-22": DEV_SEASONS[:1], "2022-23": DEV_SEASONS[:2], "2023-24": DEV_SEASONS[:3]}
SELECTION_FOLDS = ("2022-23", "2023-24")
PURPOSE = "foul-predictor-v2 development (rolling-origin)"
KEYS = ["game_id", "possession_number", "season", "game_type", "date"]
V1_PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=31, min_child_samples=100,
                 feature_fraction=0.8, lambda_l2=0.0, verbose=-1, deterministic=True, force_row_wise=True)
V1_ITER = 447
SEED = 20261223


def _check(seasons, allow_test):
    unknown = set(seasons) - set(DEV_SEASONS) - set(TEST_SEASONS)
    if unknown:
        raise ValueError(f"unknown seasons {sorted(unknown)}")
    if set(seasons) & set(TEST_SEASONS) and not allow_test:
        raise PermissionError("test seasons are read only by the one retrospective scoring")


def load(seasons=DEV_SEASONS, *, allow_test=False) -> pd.DataFrame:
    """Features plus targets, one row per possession, sorted by date, game and possession."""
    _check(seasons, allow_test)
    x = foul_lock.load_locked_frame(FEATURES_DIR, "features", list(seasons), PURPOSE)
    y = foul_lock.load_targets(FEATURES_DIR, list(seasons), PURPOSE)
    if not (x[["game_id", "possession_number"]].to_numpy() == y[["game_id", "possession_number"]].to_numpy()).all():
        raise RuntimeError("features and targets are not aligned")
    frame = pd.concat([x.reset_index(drop=True), y[["y_any", "y_shooting", "y_nonshooting", "n_counted"]]
                       .reset_index(drop=True)], axis=1)
    return frame.sort_values(["date", "game_id", "possession_number"], kind="stable").reset_index(drop=True)


def load_table(directory, table, seasons=DEV_SEASONS, *, allow_test=False) -> pd.DataFrame:
    _check(seasons, allow_test)
    return foul_lock.load_locked_frame(directory, table, list(seasons), PURPOSE)


def design(frame: pd.DataFrame, features) -> pd.DataFrame:
    """Numeric design: ``prev_end`` one-hot with the study's fixed categories, everything else as float."""
    out = {}
    for name in features:
        if name == "prev_end":
            for cat in PREV_END:
                out[f"prev_end={cat}"] = (frame["prev_end"] == cat).to_numpy(float)
        else:
            out[name] = frame[name].to_numpy(float)
    return pd.DataFrame(out, index=frame.index)


PREV_END = ("made_fg", "made_ft_last", "missed_fg", "missed_ft_last", "turnover_live", "turnover_dead",
            "offensive_foul", "jump_ball", "period_start", "other")
V1_FEATURES = tuple(foul_features.MAIN_TREE_FEATURES)


def logloss(y, p):
    p = np.clip(np.asarray(p, float), 1e-9, 1 - 1e-9)
    y = np.asarray(y, float)
    return -(y * np.log(p) + (1 - y) * np.log1p(-p))


def skill(y, p, base) -> float:
    """McFadden skill against a constant prediction ``base`` (the pooled training rate), as in the v1 bar."""
    return float(1 - logloss(y, p).mean() / logloss(y, np.full(len(y), base)).mean())


def paired(y, p_new, p_old, games, *, draws=2000, seed=SEED):
    """Mean log-loss difference (new - old) with a 95% whole-game bootstrap interval."""
    d = logloss(y, p_new) - logloss(y, p_old)
    codes, _ = pd.factorize(np.asarray(games))
    total, count = np.bincount(codes, d), np.bincount(codes)
    pick = np.random.default_rng(seed).integers(0, len(total), (draws, len(total)))
    boot = total[pick].sum(1) / count[pick].sum(1)
    return float(d.mean()), float(np.quantile(boot, .025)), float(np.quantile(boot, .975))


def fit_lgbm(x, y, *, params=None, n_iter=V1_ITER, seed=SEED, threads=0, **extra):
    import lightgbm as lgb
    p = dict(V1_PARAMS if params is None else params)
    p.update(seed=seed, num_threads=threads, **extra)
    return lgb.train(p, lgb.Dataset(x, y, free_raw_data=True), num_boost_round=n_iter)


def rolling(frame, features, *, params=None, n_iter=V1_ITER, seed=SEED, folds=FOLDS, threads=0, target="y_any"):
    """Out-of-season predictions {season: probabilities} for each fold."""
    out = {}
    for season, train in folds.items():
        tr, va = frame["season"].isin(train), frame["season"] == season
        model = fit_lgbm(design(frame[tr], features), frame.loc[tr, target], params=params, n_iter=n_iter,
                         seed=seed, threads=threads)
        out[season] = model.predict(design(frame[va], features))
    return out


def report(frame, predictions, baseline=None):
    """Per-fold skill (and paired difference to ``baseline``); prints and returns rows."""
    rows = []
    for season, p in predictions.items():
        va = frame["season"] == season
        y = frame.loc[va, "y_any"].to_numpy()
        base = frame.loc[frame["season"].isin(FOLDS[season]), "y_any"].mean()
        row = {"season": season, "skill": skill(y, p, base)}
        if baseline is not None:
            row["delta"], row["lo"], row["hi"] = paired(y, p, baseline[season], frame.loc[va, "game_id"])
        rows.append(row)
    table = pd.DataFrame(rows)
    print(table.to_string(index=False, float_format=lambda v: f"{v:+.6f}"), flush=True)
    return table
