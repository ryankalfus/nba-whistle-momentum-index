"""The learner for `foul-predictor-v2` (family "learner"): a few bagged LightGBM boosters averaged in log-odds.

``fit(frame_train, features)`` returns a ``Model``; ``predict(model, frame)`` returns probabilities. The features are
whatever the caller names (columns of ``frame``; ``prev_end`` is one-hot encoded by the harness), so availability is
that of the features: this module adds no information and reads only ``frame_train``'s rows and target.

What differs from v1 (447 rounds, one seed, no row sampling): every tree sees 70% of the rows and half of the columns,
training stops at ``ROUNDS`` = 250, ``SEEDS`` boosters are averaged, and the five prior-rate features in ``INCREASING``
can only raise the forecast, each with every other input held fixed. That is not a promise about swapping a person: with
v1's inputs the unconstrained max and min columns move too, and the forecast can fall.

``online_level(p, y, dates)`` is an optional, causal calibration in the large. Before each played date it re-estimates
one intercept shift from the out-of-sample forecasts of strictly earlier dates, shrunk toward 0. It needs this season's
outcomes up to yesterday. A page that cannot have them uses 0, never last season's final shift: carrying that over cost
0.00037 log loss in 2022-23 and gained 0.00021 in 2023-24. It overlaps with ``level_drift.online_effects``: use one of
the two, not both.
"""

from __future__ import annotations

from dataclasses import dataclass

import harness as h  # installs foul_guard first
import lightgbm as lgb
import numpy as np
from scipy.special import expit

PARAMS = dict(objective="binary", learning_rate=0.03, num_leaves=31, min_child_samples=100, feature_fraction=0.5,
              bagging_fraction=0.7, bagging_freq=1, max_bin=255, verbose=-1, deterministic=True, force_row_wise=True)
ROUNDS, SEEDS = 250, 4
INCREASING = ("def_lineup_commit_sum", "off_lineup_draw_sum", "crew_rate_mean", "def_team_commit_rate",
              "off_team_draw_rate")
LEVEL_KAPPA = 1000.0     # prior weight of a zero shift, in units of sum p(1-p): about 7,000 possessions


@dataclass
class Model:
    boosters: list
    features: tuple


def fit(frame_train, features, *, target="y_any", increasing=INCREASING, params=None, rounds=ROUNDS, seeds=SEEDS,
        weight=None, threads=4) -> Model:
    """Train ``seeds`` boosters on ``frame_train``. ``increasing``: features (if present) constrained to be monotone."""
    x = h.design(frame_train, features)
    p = {**PARAMS, **(params or {}), "num_threads": threads,
         "monotone_constraints": [int(c in increasing) for c in x.columns]}
    data = lgb.Dataset(x, frame_train[target].to_numpy(float), weight=weight, free_raw_data=False)
    return Model([lgb.train({**p, "seed": h.SEED + 101 * k}, data, num_boost_round=rounds) for k in range(seeds)],
                 tuple(features))


def predict(model: Model, frame, *, threads=4) -> np.ndarray:
    """Probability of at least one counted defensive foul: expit of the boosters' mean raw score."""
    x = h.design(frame, model.features)
    return expit(np.mean([b.predict(x, raw_score=True, num_threads=threads) for b in model.boosters], axis=0))


def online_level(p, y, dates, *, kappa=LEVEL_KAPPA) -> np.ndarray:
    """Shift in log-odds for each row, fitted on rows of strictly earlier dates (rows sorted by date).

    Pass one season at a time, with ``p`` from a model trained on earlier seasons only.
    """
    z, y = np.log(p) - np.log1p(-p), np.asarray(y, float)
    dates = np.asarray(dates)
    starts = np.flatnonzero(np.r_[True, dates[1:] != dates[:-1]])
    if (dates[1:] < dates[:-1]).any():
        raise ValueError("rows must be sorted by date")
    shift, b = np.zeros(len(z)), 0.0
    for a, e in zip(starts, np.r_[starts[1:], len(z)]):
        shift[a:e] = b                       # fitted before this date's outcomes are added
        for _ in range(3):
            q = expit(z[:e] + b)
            b += ((y[:e] - q).sum() - kappa * b) / ((q * (1 - q)).sum() + kappa)
    return shift
