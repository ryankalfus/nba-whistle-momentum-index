"""The paired comparison in FOUL_FORECAST §6. No fitting, data access or choice of cutoffs."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

SEASON = "2026-27"
AFTER = "2026-12-23"
TRAIN = ["2020-21", "2021-22", "2022-23", "2023-24"]
KEY = ["game_id", "possession_number"]
DRAWS, SEED = 2_000, 20261223


def require(ok, message):
    if not ok:
        raise ValueError(message)


def keyed(frame, name):
    """Never coerce a bad key, silently intersect cohorts or allow the same possession twice."""
    require(frame.columns.is_unique and not frame.empty, f"empty or duplicate columns in {name}")
    require(frame[KEY].notna().all().all(), f"missing key in {name}")
    require(pd.api.types.is_integer_dtype(frame.possession_number)
            and (frame.possession_number > 0).all(), f"bad possession number in {name}")
    require(all(isinstance(g, str) and g.strip() == g and g for g in frame.game_id.unique()),
            f"bad game id in {name}")
    require(not frame.duplicated(KEY).any(), f"duplicate key in {name}")
    return frame.set_index(KEY)


def aligned(rows, other, name):
    """Return the right-hand rows in left-hand order, requiring equality in both directions."""
    expected = keyed(rows, "cohort").index
    source = keyed(other, name)
    require(len(expected) == len(source) and expected.isin(source.index).all(),
            f"{name} does not cover exactly the scored possessions")
    return source.reindex(expected).reset_index()


def numeric(values, name):
    require(pd.api.types.is_numeric_dtype(values) and not pd.api.types.is_bool_dtype(values),
            f"non-numeric {name}")
    array = np.asarray(values, dtype=float)
    require(np.isfinite(array).all(), f"missing or non-finite {name}")
    return array


def probabilities(values, name):
    p = numeric(values, name)
    require(((p >= 0) & (p <= 1)).all(), f"invalid {name} probabilities")
    return p


def loss(y, p):
    """Same clipping and log loss as the v2 development harness."""
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return -(y * np.log(p) + (1 - y) * np.log1p(-p))


def _summary(frame, base):
    """One draw samples games in pairs and retains every possession, including repeat games."""
    require(len(frame) > 0, "empty comparison")
    codes, games = pd.factorize(frame.game_id)
    y = frame.y_any.to_numpy(float)
    one, two, flat = (loss(y, p) for p in (frame.p_main.to_numpy(), frame.p_page.to_numpy(), base))
    count, total = np.bincount(codes), np.bincount(codes, two - one)
    sample = np.random.default_rng(SEED).integers(0, len(games), size=(DRAWS, len(games)))
    draws = total[sample].sum(axis=1) / count[sample].sum(axis=1)
    lo, hi = np.quantile(draws, [0.025, 0.975])
    return {
        "games": len(games), "possessions": len(frame),
        "game_types": {k: {"games": int(g.game_id.nunique()), "possessions": len(g)}
                       for k, g in frame.groupby("game_type", observed=True)},
        "training_rate": base, "base_log_loss": float(flat.mean()),
        "v1_log_loss": float(one.mean()), "v2_log_loss": float(two.mean()),
        "v1_skill": float(1 - one.mean() / flat.mean()), "v2_skill": float(1 - two.mean() / flat.mean()),
        "log_loss_v2_minus_v1": {"mean": float((two - one).mean()), "ci95": [float(lo), float(hi)]},
        "interval_below_zero": bool(hi < 0),
    }


def compare(forecasts, targets, base):
    """A single ordered, possession-weighted comparison and its declared timing subset."""
    require(type(base) is float and 0 < base < 1, "invalid pooled training rate")
    rows = forecasts[[*KEY, "season", "date", "game_type", "p_main", "p_page"]].copy()
    labels = aligned(rows, targets, "targets")
    for column in ("season", "date", "game_type"):
        require(column in labels and labels[column].notna().all()
                and (labels[column].to_numpy() == forecasts[column].to_numpy()).all(),
                f"targets disagree on {column}")
    require(rows.season.isin([SEASON]).all(), "wrong season")
    require(set(rows.game_type) == {"regular_season", "playoffs"}, "expected regular season and playoffs together")
    require(rows.date.notna().all() and all(date.fromisoformat(d).isoformat() == d
            and "2026-10-01" <= d < "2027-10-01" for d in rows.date.unique()), "bad game date")
    require((rows.groupby("game_id")[["date", "game_type"]].nunique() == 1).all().all(), "inconsistent game")
    for column in ("p_main", "p_page"):
        rows[column] = probabilities(rows[column], column)
    y = numeric(labels.y_any, "target")
    require(np.isin(y, [0, 1]).all(), "non-binary target")
    rows["y_any"] = y
    rows = rows.sort_values(["date", *KEY])
    return {"season": SEASON, "draws": DRAWS, "seed": SEED, "training_seasons": TRAIN,
            "all": _summary(rows, base), "after_exclusive": AFTER,
            "after": _summary(rows[rows.date > AFTER], base)}
