"""The level of the whistle: league drift, current team form, and an online team/official/level update.

Two stages, both using only games on strictly earlier played dates than the row they are attached to:

1. ``build(frame, seasons)`` returns columns for the tree model (aligned row for row with ``frame``):

   * ``def_team_form``, ``off_team_form``  log((fouls + 100) / (expected + 100)) for possessions on which this team
     defended / had the ball: fouls are possessions with a counted foul, expected is the sum of ``league_level`` over
     the same possessions, both with a 60-day half-life. 0 = exactly the league level. They replace v1's career rates.
   * ``league_level``  Share of possessions with a counted defensive foul on earlier dates, exponentially weighted
     with a 20-day half-life and shrunk (3,000 possessions) toward the same share with a 365-day half-life, itself
     shrunk toward the declared constant 0.17. Used by the form columns; not a tree feature (it overfits as one).
   * ``level_offset``  logit(league_level), a LightGBM ``init_score`` that can stand in for the era flags. It was not
     better than keeping them once ``online_effects`` is applied, so it is an alternative, not the recommendation.

   ``features(v1)`` is the tree feature list: v1 without the career team and crew rates (``REPLACED``), plus ``FORM``.
   The era flags stay: in training they absorb each season's level, and later seasons keep the last level seen.

2. ``online_effects(frame, p, crews)`` corrects out-of-sample probabilities ``p`` after the fact. On each played date
   it fits a ridge (one Newton step of a logistic model with offset logit(p)) on the earlier dates' residuals, with a
   60-day half-life: one league effect, one effect per team on defense, one per team on offense, one per official.
   The prior standard deviations (0.04, 0.05, 0.05, 0.03 logits) are round values near the residual spreads seen in
   development, set before the grid was tried and kept: skill is flat around them. The corrected probability is
   expit(logit(p) + total). Rows whose ``p`` is NaN are ignored, never imputed.
   ``p`` must be out of sample for every row it is given for (each season predicted by a model trained on earlier
   seasons only): in-sample residuals are too small and would understate the effects.

``league_level`` is a league constant on a date, form and effects are one number per team or official on a date, so a
simulator looks them up by team and official (0 is the neutral value) and never asks the user for them.
"""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

FIRST_LEVEL = 0.17                      # declared league rate before any history (foul_features.FIRST_DATE_FOUL_RATE)
LEVEL_HALF_LIFE, SLOW_HALF_LIFE, LEVEL_K = 20.0, 365.0, 3000.0     # days, days, possessions
FORM_HALF_LIFE, FORM_K = 60.0, 100.0                               # days, expected fouls
EFFECT_HALF_LIFE = 60.0                                            # days
PRIOR_SD = {"level": 0.04, "defense": 0.05, "offense": 0.05, "official": 0.03}
FORM = ("def_team_form", "off_team_form")
REPLACED = ("def_team_commit_rate", "off_team_draw_rate", "crew_rate_mean", "crew_rate_max", "crew_rate_min")
METADATA = Path(__file__).resolve().parents[2] / "output/foul-study/stage1/metadata_v2/games.csv"


def features(v1) -> list[str]:
    """Tree features: the v1 list without ``REPLACED``, plus ``FORM``."""
    return [f for f in v1 if f not in REPLACED] + list(FORM)


def _days(dates) -> np.ndarray:
    return (pd.to_datetime(pd.Series(np.asarray(dates))) - pd.Timestamp("2020-01-01")).dt.days.to_numpy()


def _earlier(key, day, values, half_life) -> np.ndarray:
    """Per row: exponentially decayed sums of ``values`` (n x k) over the same key's rows on strictly earlier days."""
    code = pd.factorize(np.asarray(key))[0].astype(np.int64)
    cell, inverse = np.unique(code * 100_000 + day, return_inverse=True)
    key_of, day_of = cell // 100_000, cell % 100_000
    daily = np.stack([np.bincount(inverse, v, len(cell)) for v in np.asarray(values, float).T], 1)
    out, total = np.zeros_like(daily), np.zeros(daily.shape[1])
    for i in range(len(cell)):
        if i and key_of[i] == key_of[i - 1]:
            total = (total + daily[i - 1]) * 0.5 ** ((day_of[i] - day_of[i - 1]) / half_life)
        else:
            total = np.zeros(daily.shape[1])
        out[i] = total
    return out[inverse]


def build(frame: pd.DataFrame, seasons) -> pd.DataFrame:
    """Columns described in the module docstring. ``frame`` (with ``y_any``) must hold the whole available history."""
    extra = set(frame["season"]) - set(seasons)
    if extra:
        raise ValueError(f"frame holds seasons that were not declared: {sorted(extra)}")
    day, y, one = _days(frame["date"]), frame["y_any"].to_numpy(float), np.ones(len(frame))
    league = np.zeros(len(frame), dtype=int)
    slow = _earlier(league, day, np.c_[y, one], SLOW_HALF_LIFE)
    slow = (slow[:, 0] + LEVEL_K * FIRST_LEVEL) / (slow[:, 1] + LEVEL_K)
    fast = _earlier(league, day, np.c_[y, one], LEVEL_HALF_LIFE)
    level = (fast[:, 0] + LEVEL_K * slow) / (fast[:, 1] + LEVEL_K)
    out = {"league_level": level, "level_offset": logit(level)}
    for name, team in zip(FORM, ("defense_team_id", "offense_team_id")):
        s = _earlier(frame[team], day, np.c_[y, level], FORM_HALF_LIFE)
        out[name] = np.log((s[:, 0] + FORM_K) / (s[:, 1] + FORM_K))
    return pd.DataFrame(out, index=frame.index)


def load_crews(seasons, path: Path = METADATA) -> dict:
    """{game_id: tuple of official ids} from the outcome-free metadata. The file is in season order and reading stops
    at the first row of a season later than the last one requested, so later seasons are not read."""
    last, crews = max(seasons), {}
    with open(path, encoding="utf-8-sig", newline="") as stream:
        head = next(csv.reader([stream.readline()]))
        game, season, crew = (head.index(c) for c in ("game_id", "season", "crew"))
        for line in stream:
            row = next(csv.reader([line]))
            if row[season] > last:
                break
            if row[season] in seasons:
                crews[row[game]] = tuple(r for r in row[crew].split("|") if r)
    return crews


def online_effects(frame: pd.DataFrame, p, crews: dict, *, sd=PRIOR_SD, state_after=False):
    """Logit shifts ``level``, ``defense``, ``offense``, ``official`` and their sum ``total`` for every row.

    With ``state_after=True`` also returns {"level": x, "defense": {team: x}, "offense": {...}, "official": {id: x}}
    as of the end of the last played date in ``frame``: the numbers a simulator stores."""
    p = np.asarray(p, float)
    seen = ~np.isnan(p)
    prob, y = np.where(seen, p, 0.0), frame["y_any"].to_numpy(float)
    # One line per game and defending team; the effects are constant within it.
    line, first, inverse = np.unique(frame["game_id"].astype(str) + "/" + frame["defense_team_id"].astype(str),
                                     return_index=True, return_inverse=True)
    score = np.bincount(inverse, np.where(seen, y - prob, 0.0), len(line))
    weight = np.bincount(inverse, prob * (1 - prob), len(line))
    day, games = _days(frame["date"])[first], frame["game_id"].to_numpy()[first]
    names = {"level": [0], "defense": sorted(set(frame["defense_team_id"])), "offense":
             sorted(set(frame["offense_team_id"])), "official": sorted({r for g in set(games) for r in crews.get(g, ())})}
    start = dict(zip(names, np.cumsum([0] + [len(v) for v in names.values()])))
    column = {k: {n: start[k] + i for i, n in enumerate(v)} for k, v in names.items()}
    size = sum(len(v) for v in names.values())
    x = np.zeros((len(line), size))
    x[:, 0] = 1
    for i, (d, o, g) in enumerate(zip(frame["defense_team_id"].to_numpy()[first],
                                      frame["offense_team_id"].to_numpy()[first], games)):
        x[i, [column["defense"][d], column["offense"][o]] + [column["official"][r] for r in crews.get(g, ())]] = 1
    block = np.repeat(np.arange(len(names)), [len(v) for v in names.values()])
    prior = np.diag(1 / np.array([sd[k] for k in names])[block] ** 2)
    a, b, previous = np.zeros((size, size)), np.zeros(size), None
    shift = np.zeros((len(line), len(names)))
    for today in np.unique(day):
        rows = np.flatnonzero(day == today)
        if previous is not None:
            a, b = (v * 0.5 ** ((today - previous) / EFFECT_HALF_LIFE) for v in (a, b))
        effect = np.linalg.solve(a + prior, b)               # earlier dates only
        for j in range(len(names)):
            shift[rows, j] = x[rows][:, block == j] @ effect[block == j]
        a = a + x[rows].T @ (x[rows] * weight[rows, None])   # today's games become visible to later dates
        b, previous = b + x[rows].T @ score[rows], today
    out = pd.DataFrame(shift[inverse], columns=list(names), index=frame.index)
    out["total"] = out.sum(axis=1)
    if not state_after:
        return out
    effect = np.linalg.solve(a + prior, b)
    state = {k: {n: float(effect[c]) for n, c in column[k].items()} for k in names}
    state["level"] = state["level"][0]
    return out, state


def apply(p, effects: pd.DataFrame) -> np.ndarray:
    """Corrected probabilities expit(logit(p) + total)."""
    return expit(logit(np.asarray(p, float)) + effects["total"].to_numpy())
