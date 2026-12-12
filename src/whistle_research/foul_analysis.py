"""Secondary analyses of the foul-predictor study (spec ``foul-predictor-v1`` section 10; module ``foul-analysis-v1``).

Items A-O as pure functions over frames, predictions and fitted models; every constant comes from ``foul_spec``
(``secondary_analyses()`` and its module constants) and every random generator is
``numpy.random.default_rng(foul_spec.stream(name, *indices))``. Variant models are trained elsewhere
(``foul_model``); this module only summarizes them. Every public analysis takes the season label(s) of its rows first
and calls ``foul_lock.summarize_guard`` before it touches an outcome or a model output, so a season the outcome lock
protects raises ``foul_lock.OutcomeLocked`` (frames holding an undeclared season are refused too). Scoring rules,
the whole-game bootstrap and Holm come from ``foul_eval``; paired comparisons on a full scored season reuse the
primary draw matrix passed in as ``plan``. ``k`` is ``foul_spec.SEASON_INDEX`` of a scored season (0 for training
seasons and the tuning fold).

* ``drop_group_table`` [A], ``add_one_table`` [B], ``paired_comparison`` (families [F], J(iv), the L add-on): paired
  mean log-loss differences with 95% (and for A 99.5%) intervals, bootstrap p-values (``foul_spec.BOOTSTRAP_P_VALUE``)
  and Holm across A's 11 groups.
* ``grouped_permutation_importance`` [C]: one generator per season (``stream("permutation_importance", k)``), one row
  permutation per (group, repeat), groups in ``MAIN_GROUPS`` order, then repeats; ``prev_end``'s indicators as one
  column.
* ``shap_importance`` / ``shap_interactions`` [D]: exact path-dependent TreeSHAP on the raw log-odds (LightGBM:
  ``Booster.predict(pred_contrib=True)``; HGB: ``shap.TreeExplainer``; interactions:
  ``shap.TreeExplainer.shap_interaction_values``), on ``stream("shap_sample", k)`` (50,000 rows) and
  ``stream("shap_interaction_sample", k)`` (5,000 rows) drawn by ``choice`` over the key-sorted rows and kept in that
  order. Additivity is checked on every call (fail closed: ``SHAPWithheld``).
* ``partial_dependence_table`` [E, I(ii), I(iii)]: ``sklearn.inspection.partial_dependence(kind='both',
  method='brute', custom_values=foul_spec.pd_grid(...))`` on calibrated probabilities over the
  ``stream("pd_sample", k)`` rows (20,000), optionally filtered to a read's rows; the prediction with the feature set
  to missing in every row as a separate value; quantiles of centred ICE curves.
* ``subset_metrics`` [G, O]: ``foul_spec.SUBSETS`` (eras from the era indicators) with McFadden skill over the
  training base rate and the training subset base rate, streams ``subset_bootstrap`` / ``training_subset_bootstrap``
  / ``training_season_bootstrap``.
* ``foul_type_summary`` [H], ``feature_profile_summary`` [I(ii), I(iii) SHAP reads], ``calibration_report`` [N].
* ``player_effects`` / ``player_replication`` [I(i)]: ridge logistic with an offset, sparse on-court indicators,
  lambda by ``GroupKFold`` (ties -> larger), 200 game-bootstrap refits (``stream("player_bootstrap", k)``).
* ``official_effects`` [J(i), J(ii)]: Laplace-approximate maximum likelihood of the multi-membership official +
  game random-intercept model with an exact offset, profile-likelihood interval for s_o, share
  3 s_o^2 / (3 s_o^2 + s_g^2); ``vb_cross_check``: statsmodels ``BinomialBayesMixedGLM.fit_vb`` with the offset
  added to its linear predictor (official intercepts only, priors 2/2), a cross-check only.
* ``crowd_l2m_model`` / ``home_effect_by_season`` [K]; ``drop_rare_terms`` (constant terms and binary terms whose
  rarer value is in fewer than 30 games, with their interactions; K and L).
* ``history_models`` [L]: two offset logistic regressions on the same rows (foul_differential + recent_foul;
  foul_differential + lag_1..lag_10) with 200 shared game-bootstrap refits (``stream("history_bootstrap", k)``).
* ``learning_curve`` [M]: ``curve_fit`` of skill(n) = a - b n^(-c) on the per-fraction mean skill with n scaled by
  max(n), b >= 0, c in [1e-6, 5], a free; extrapolation at 2x and 5x; 200 seed resamples
  (``stream("learning_curve_fit_bootstrap", k)``).

CLI (``python -m whistle_research.foul_analysis``): ``bench`` times the official and player fits on synthetic data of
development size (no outcome is read); ``constants`` prints every constant.
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import hashlib
import json
import platform
import sys
import time
import warnings
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import optimize, sparse, special

from whistle_research import foul_eval, foul_features, foul_guard, foul_lock, foul_spec, plan_stage5

VERSION = "foul-analysis-v1"

# --- declared constants: imported from foul_spec (never copied) --------------------------------------------------
SEED = foul_spec.SEED
LEVELS = tuple(foul_spec.INTERVAL_LEVELS)       # A: 95% and 99.5%
RESAMPLES = foul_spec.RESAMPLES
ABLATION_GROUPS = tuple(foul_spec.MAIN_GROUPS)   # [A] the 11 main groups
CONTEXT_GROUPS = tuple(foul_spec.CONTEXT_GROUPS)
ADD_ONE_GROUPS = tuple(g for g in ABLATION_GROUPS if g not in CONTEXT_GROUPS)
LINEUP_GROUPS = tuple(foul_spec.LINEUP_GROUPS)
INDICATOR_SEPARATOR = "="                        # trees see prev_end as 'prev_end=<category>' indicator columns
PERMUTATION_REPEATS = foul_spec.PERMUTATION_REPEATS
SHAP_SAMPLE = foul_spec.SHAP_SAMPLE_ROWS
SHAP_INTERACTION_SAMPLE = foul_spec.SHAP_INTERACTION_ROWS
SHAP_TOP_PAIRS = foul_spec.SHAP_TOP_PAIRS
SHAP_ADDITIVITY_TOL = foul_spec.SHAP_ADDITIVITY_TOL
SHAP_WORKERS = 8                                 # interaction values: process pool size (rows are independent, so
SHAP_CHUNK_ROWS = 250                            # results do not depend on workers or chunking)
HACK_FEATURE = "off_lineup_ft_pct_min"
NAMED_PAIRS = (*foul_spec.SHAP_INTERACTION_PAIRS, (HACK_FEATURE, "endgame_window"))  # D's four + I(ii)'s pair
PD_TOP_FEATURES = foul_spec.PD_TOP_FEATURES
PD_SAMPLE = foul_spec.PD_SAMPLE_ROWS
PD_GRID_RESOLUTION = foul_spec.PD_GRID_RESOLUTION
ICE_QUANTILES = tuple(foul_spec.ICE_QUANTILES)
OVERTIME_PERIOD = foul_spec.OVERTIME_PERIOD
SUBSETS = tuple(foul_spec.SUBSETS)
ERA_SHIFT_DATE = foul_spec.ERA_SHIFT_DATE
TYPE_TOP_FEATURES = foul_spec.TYPE_TOP_FEATURES
PROFILE_FEATURES = tuple(foul_features.FEATURE_GROUPS["lineup_profiles"])   # [I-ii]
BIGS_FEATURES = ("def_lineup_reb_share_max", "off_lineup_reb_share_max", "off_lineup_rim_share_max",
                 "off_lineup_rim_share_mean")                               # [I-ii] bigs (no position label)
STAR_FEATURES = ("off_star", "def_star", "off_lineup_usage_max")            # [I-iii]
PROFILE_BINS = 5                                 # descriptive SHAP-by-value bins of the I reads
HACK_CLOCK_SECONDS = foul_spec.HACK_CLOCK_SECONDS
PLAYER_MIN_POSSESSIONS = foul_spec.PLAYER_MIN_POSSESSIONS
PLAYER_LAMBDA_GRID = tuple(foul_spec.PLAYER_LAMBDA_GRID)
PLAYER_CV_FOLDS = foul_spec.PLAYER_CV_FOLDS
PLAYER_BOOTSTRAP = foul_spec.PLAYER_BOOTSTRAP
PLAYER_TOP = foul_spec.PLAYER_TOP
RIDGE_MAXITER = foul_spec.RIDGE_MAXITER
RIDGE_GTOL = foul_spec.RIDGE_GTOL
REF_CREW_SIZE = foul_spec.REF_CREW_SIZE
REF_LOG_SD_BOUNDS = tuple(foul_spec.REF_LOG_SD_BOUNDS)
REF_PROFILE_CHI2 = foul_spec.REF_PROFILE_CHI2
REF_TOP = foul_spec.REF_TOP
REF_VB_PRIORS = dict(foul_spec.REF_VB_PRIORS)
CROWD_CONTEXT = tuple(c for c in plan_stage5.NUMERIC if c != "offense_home")   # [K]
CROWD_TERMS = ("defense_home", "attendance", "defense_home:attendance")
EMPTY_ARENA_SEASON = foul_spec.EMPTY_ARENA_CONTRAST_SEASON
MIN_BINARY_GAMES = foul_spec.CROWD_MIN_MINORITY_GAMES
HISTORY_LAGS = foul_spec.HISTORY_LAGS
HISTORY_MODELS = {name: tuple(terms) for name, terms in
                  foul_spec.secondary_analyses()["L"]["constants"]["models"].items()}
HISTORY_BOOTSTRAP = foul_spec.HISTORY_BOOTSTRAP
NEWTON_MAXITER = 100
NEWTON_TOL = 1e-10
LC_C_BOUNDS = tuple(foul_spec.LC_C_BOUNDS)
LC_EXTRAPOLATE = tuple(foul_spec.LC_EXTRAPOLATE)
LC_BOOTSTRAP = foul_spec.LC_BOOTSTRAP

BENCH_SEED = 11
BENCH_GAMES = 1_100
BENCH_POSSESSIONS = 145                        # ~160,000 rows, one development season
BENCH_OFFICIALS = 75
BENCH_OFFICIAL_SD_SMALL = 0.05
BENCH_OFFICIAL_SD_LARGE = 0.15
BENCH_GAME_SD = 0.1


class AnalysisError(ValueError):
    """An analysis input is inconsistent, or a result failed its exactness check (fail closed)."""


class SHAPWithheld(AnalysisError):
    """A SHAP output failed its additivity check: withheld for the season with every read that depends on it."""


def constants() -> dict:
    """Every design constant of this module (for receipts)."""
    return jsonable({
        "version": VERSION, "spec_id": foul_spec.SPEC_ID, "seed": SEED, "levels": list(LEVELS),
        "resamples": RESAMPLES, "p_value": foul_spec.BOOTSTRAP_P_VALUE,
        "ablation_groups": list(ABLATION_GROUPS), "context_groups": list(CONTEXT_GROUPS),
        "add_one_groups": list(ADD_ONE_GROUPS), "lineup_groups": list(LINEUP_GROUPS),
        "streams": {name: foul_spec.STREAM_LAYOUT[name] for name in
                    ("permutation_importance", "shap_sample", "shap_interaction_sample", "pd_sample", "player_bootstrap",
                     "history_bootstrap", "learning_curve_fit_bootstrap", "subset_bootstrap",
                     "training_subset_bootstrap", "training_season_bootstrap", "tuning_bootstrap")},
        "permutation": {"repeats": PERMUTATION_REPEATS, "rule": foul_spec.STREAM_USE["permutation_importance"]},
        "shap": {"sample": SHAP_SAMPLE, "interaction_sample": SHAP_INTERACTION_SAMPLE,
                 "sampling": foul_spec.STREAM_USE["shap_sample"], "additivity_tol": SHAP_ADDITIVITY_TOL,
                 "top_pairs": SHAP_TOP_PAIRS, "named_pairs": [list(p) for p in NAMED_PAIRS],
                 "explainers": "LightGBM Booster.predict(pred_contrib=True); HGB shap.TreeExplainer; interactions "
                               "shap.TreeExplainer.shap_interaction_values", "workers": SHAP_WORKERS,
                 "chunk_rows": SHAP_CHUNK_ROWS},
        "pd": {"top_features": PD_TOP_FEATURES, "sample": PD_SAMPLE, "grid": "foul_spec.pd_grid",
               "grid_resolution": PD_GRID_RESOLUTION, "ice_quantiles_of_centred_curves": list(ICE_QUANTILES)},
        "subsets": list(SUBSETS), "subset_definitions": foul_spec.SUBSET_DEFINITIONS,
        "type_top_features": TYPE_TOP_FEATURES, "profile_features": list(PROFILE_FEATURES),
        "bigs_features": list(BIGS_FEATURES), "star_features": list(STAR_FEATURES), "profile_bins": PROFILE_BINS,
        "hack_feature": HACK_FEATURE, "hack_clock_seconds": HACK_CLOCK_SECONDS,
        "players": {"min_possessions": PLAYER_MIN_POSSESSIONS, "lambda_grid": list(PLAYER_LAMBDA_GRID),
                    "lambda_ties": "larger", "cv_folds": PLAYER_CV_FOLDS, "bootstrap": PLAYER_BOOTSTRAP,
                    "top": PLAYER_TOP, "ridge_maxiter": RIDGE_MAXITER, "ridge_gtol": RIDGE_GTOL},
        "referees": {"method": "Laplace-approximate maximum likelihood (glmer style)",
                     "log_sd_bounds": list(REF_LOG_SD_BOUNDS), "profile_chi2": REF_PROFILE_CHI2, "top": REF_TOP,
                     "vb_cross_check": {"priors": REF_VB_PRIORS, "random_effects": "official intercepts only",
                                        "offset": "added to the linear predictor by a subclass"}},
        "crowd": {"context": list(CROWD_CONTEXT), "terms": list(CROWD_TERMS), "min_minority_games": MIN_BINARY_GAMES,
                  "attendance": "log1p(attendance) centred at its mean over the fit's rows",
                  "empty_arena_season": EMPTY_ARENA_SEASON},
        "history": {"lags": HISTORY_LAGS, "models": {k: list(v) for k, v in HISTORY_MODELS.items()},
                    "bootstrap": HISTORY_BOOTSTRAP, "newton": {"maxiter": NEWTON_MAXITER, "tol": NEWTON_TOL}},
        "learning_curve": {"c_bounds": list(LC_C_BOUNDS), "extrapolate": list(LC_EXTRAPOLATE),
                           "bootstrap": LC_BOOTSTRAP, "fit": "per-fraction mean skill, n scaled by max(n), b >= 0, "
                           "a free", "interval_label": "training-subset variability only (evaluation rows fixed)"},
    })


# --- outcome lock -------------------------------------------------------------------------------------------------

_RUN_LOCK: contextvars.ContextVar = contextvars.ContextVar("foul_analysis_run_lock", default=None)


@contextlib.contextmanager
def lock_scope(state: Mapping):
    """Run-scoped outcome lock for ``guard`` (``foul_runner``, review finding L-4).

    Inside the block, ``guard`` checks non-development seasons against ``state`` (a ``foul_lock.lock_state()`` the
    runner evaluated once, before its attempt marker) instead of re-deriving the lock from git at every summary: the
    seasons must be known (``foul_lock.study_seasons()``, read once when the scope opens: 2026-27 only with a
    verified prospective registry, never from ``foul_lock.SEASONS``), readable in ``state`` and not locked, and
    while a phase is in force ``foul_guard.assert_no_protected_summary`` still applies. Development seasons still
    go through ``foul_lock.summarize_guard`` (no git). Yields a counter dict (``checks``: summaries served by the
    scope).
    """
    if not isinstance(state, Mapping) or not {"phase_in_force", "locked_seasons", "readable_seasons"} <= set(state):
        raise AnalysisError("lock_scope needs a foul_lock.lock_state() mapping")
    scope = {"phase_in_force": state["phase_in_force"], "locked_seasons": tuple(state["locked_seasons"]),
             "readable_seasons": tuple(state["readable_seasons"]),
             "study_seasons": tuple(foul_lock.study_seasons()), "checks": 0}
    token = _RUN_LOCK.set(scope)
    try:
        yield scope
    finally:
        _RUN_LOCK.reset(token)


def _scoped_labels(requested: list, scope: dict) -> tuple[str, ...]:
    labels = sorted({str(s) for s in requested})
    if not labels:
        raise foul_lock.OutcomeLocked("no seasons declared; refusing")
    unknown = [s for s in labels if s not in scope["study_seasons"]]
    if unknown:
        raise foul_lock.OutcomeLocked(f"unknown seasons {unknown}; the study has {list(scope['study_seasons'])}")
    locked = sorted(set(labels) & set(scope["locked_seasons"]) | (set(labels) - set(scope["readable_seasons"])))
    if locked:
        raise foul_lock.OutcomeLocked(f"outcome lock phase {scope['phase_in_force']}: {locked} are locked (run scope)")
    if scope["phase_in_force"] is not None:
        try:
            foul_guard.assert_no_protected_summary(None, labels, phase=scope["phase_in_force"])
        except foul_guard.ProtectedOutcomeSummary as exc:
            raise foul_lock.OutcomeLocked(str(exc)) from exc
    scope["checks"] += 1
    return tuple(labels)


def guard(season, *frames) -> tuple[str, ...]:
    """Declared season labels after ``foul_lock.summarize_guard`` (or the run's ``lock_scope``); refuses frames
    holding other seasons.

    ``season`` is a label or a sequence of labels. Every frame passed must carry a ``season`` column holding only
    declared seasons (fail closed: a frame without one is refused); arrays carry no season and are covered by the
    declaration.
    """
    requested = [season] if isinstance(season, str) else list(season)
    scope = _RUN_LOCK.get()
    if scope is None or (requested and {str(s) for s in requested} <= set(foul_lock.ALWAYS_READABLE)):
        labels = tuple(foul_lock.summarize_guard(requested).seasons)
    else:
        labels = _scoped_labels(requested, scope)
    for frame in frames:
        found = foul_guard._seasons_in(frame) if hasattr(frame, "columns") else None
        if found is None:
            raise foul_lock.OutcomeLocked("a frame without a 'season' column cannot be checked; refusing")
        extra = sorted(set(found) - set(labels))
        if extra:
            raise foul_lock.OutcomeLocked(f"rows hold seasons {extra} that were not declared ({list(labels)})")
    return labels


def season_index(labels) -> int:
    """k of one season (``foul_spec.SEASON_INDEX``; 0 for training and development seasons); 0 for a pool."""
    labels = [labels] if isinstance(labels, str) else sorted(labels)
    return foul_eval.season_key(labels[0]) if len(labels) == 1 else foul_eval.NON_TEST_INDEX


def _rng(name: str, *indices: int):
    return np.random.default_rng(foul_spec.stream(name, *(int(i) for i in indices)))


# --- small helpers ------------------------------------------------------------------------------------------------

def _logit(p) -> np.ndarray:
    q = foul_eval.clip(np.asarray(p, dtype=float))
    return np.log(q) - np.log1p(-q)


def jsonable(value):
    """A deep copy that ``json.dumps(..., allow_nan=False)`` accepts: numpy to Python, non-finite floats to None."""
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return [jsonable(v) for v in value.tolist()]
    return _plain(value)


def _records(frame: pd.DataFrame) -> list[dict]:
    return [{k: _plain(v) for k, v in row.items()} for row in frame.to_dict(orient="records")]


def _plain(value):
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if value is pd.NA:
        return None
    return value


def _rows(n: int, *arrays) -> None:
    for a in arrays:
        if a is not None and len(a) != n:
            raise AnalysisError("inputs have different row counts")


def _sorted_positions(frame: pd.DataFrame) -> np.ndarray:
    keys = frame[["game_id", "possession_number"]].copy()
    keys["game_id"] = keys["game_id"].astype(str)
    keys["_pos"] = np.arange(len(frame))
    return keys.sort_values(["game_id", "possession_number"], kind="mergesort")["_pos"].to_numpy()


def sample_positions(frame: pd.DataFrame, k: int, stream: str, size: int) -> np.ndarray:
    """Row positions of a declared sample (``foul_spec.STREAM_USE['shap_sample']``): the season's rows sorted by
    (game_id, possession_number); ``default_rng(stream(stream, k)).choice(n, min(size, n), replace=False)``; the
    chosen rows kept in that sorted order."""
    if stream not in ("shap_sample", "shap_interaction_sample", "pd_sample"):
        raise AnalysisError(f"{stream} is not a declared sample stream")
    ordered = _sorted_positions(frame)
    n = len(ordered)
    chosen = np.sort(_rng(stream, k).choice(n, min(int(size), n), replace=False))
    return ordered[chosen]


def shap_sample(frame: pd.DataFrame, k: int) -> np.ndarray:
    return sample_positions(frame, k, "shap_sample", SHAP_SAMPLE)


def interaction_sample(frame: pd.DataFrame, k: int) -> np.ndarray:
    return sample_positions(frame, k, "shap_interaction_sample", SHAP_INTERACTION_SAMPLE)


def pd_sample(frame: pd.DataFrame, k: int) -> np.ndarray:
    return sample_positions(frame, k, "pd_sample", PD_SAMPLE)


# =================================================================================================================
# [A] [B] paired comparisons
# =================================================================================================================

def _bootstrap_plan(labels, games, plan, k) -> foul_eval.GameBootstrap:
    """``plan`` (the primary draw matrix of the season) if given, else ``stream("primary_bootstrap", k)``."""
    if plan is not None:
        if games is not None and not np.array_equal(foul_eval.game_index(games)[1], plan.codes):
            raise AnalysisError("bootstrap plan was built for different rows")
        return plan
    k = season_index(labels) if k is None else int(k)
    return foul_eval.GameBootstrap(games, foul_eval.stream_index("primary_bootstrap", k), seed=SEED)


def paired_comparison(season, y, p_variant, p_base, games, *, plan: foul_eval.GameBootstrap | None = None,
                      k: int | None = None, levels=(foul_spec.CONFIDENCE,)) -> dict:
    """Mean per-possession log-loss difference (variant - base) with whole-game percentile intervals (the primary
    draw matrix of the season when ``plan`` is given). Both sides are raw probabilities by declaration."""
    labels = guard(season)
    y = np.asarray(y, dtype=float)
    plan = _bootstrap_plan(labels, games, plan, k)
    return foul_eval.paired_log_loss(y, p_variant, p_base, None, plan.season_index, plan=plan, levels=levels)


def _paired_table(labels, y, games, baseline, variants: Mapping, order, sign: str, plan, k, levels, holm) -> dict:
    missing = [g for g in order if g not in variants]
    extra = [g for g in variants if g not in order]
    if missing or extra:
        raise AnalysisError(f"variant predictions must cover exactly the declared groups (missing {missing}, "
                            f"undeclared {extra})")
    y = np.asarray(y, dtype=float)
    plan = _bootstrap_plan(labels, games, plan, k)
    base_rows = foul_eval.log_loss_rows(y, baseline)
    rows = []
    for group in order:
        diff = foul_eval.log_loss_rows(y, variants[group]) - base_rows
        summary = foul_eval.paired_bootstrap(diff, None, plan.season_index, plan=plan, levels=levels)
        row = {"group": group, "mean_delta_log_loss": summary["estimate"], "p_value": summary["p_value"],
               "share_le_0": summary["share_le_0"], "share_ge_0": summary["share_ge_0"]}
        for level in levels:
            key = foul_eval._level_key(level)
            row[key] = summary[key]
        rows.append(row)
    if holm:
        for row, p in zip(rows, foul_eval.holm([r["p_value"] for r in rows])):
            row["p_holm"] = float(p)
    for row in rows:
        row["excludes_zero_95"] = bool(row["interval_95"][0] > 0 or row["interval_95"][1] < 0)
    return {"seasons": list(labels), "difference": sign, "rows": len(y), "games": len(plan.games),
            "bootstrap": plan.describe(), "p_value_rule": foul_spec.BOOTSTRAP_P_VALUE,
            "holm_family": list(order) if holm else None, "probabilities": "raw (no recalibration) on both sides",
            "conditional_on": "the fitted models: each variant's own iteration count is fixed, so refit noise "
                              "(e.g. early-stopping selection) is not in the intervals",
            "table": rows}


def drop_group_table(season, y, games, p_full, p_dropped: Mapping, *, groups=ABLATION_GROUPS, plan=None,
                     k: int | None = None) -> dict:
    """[A] Drop-group refits: mean(LL_without - LL_full) per group (positive: the group adds held-out information),
    95% and 99.5% intervals from the primary draw matrix (``plan``), bootstrap p-values, Holm across the groups.
    ``p_full`` is the main model's raw probabilities."""
    labels = guard(season)
    return _paired_table(labels, y, games, p_full, p_dropped, tuple(groups), "without group - full", plan, k,
                         LEVELS, True)


def add_one_table(season, y, games, p_context, p_added: Mapping, *, groups=ADD_ONE_GROUPS, plan=None,
                  k: int | None = None) -> dict:
    """[B] Context + one group: mean(LL_context+group - LL_context) (negative: the group adds information), 95%
    intervals from the primary draw matrix."""
    labels = guard(season)
    return _paired_table(labels, y, games, p_context, p_added, tuple(groups), "context+group - context", plan, k,
                         (foul_spec.CONFIDENCE,), False)


# =================================================================================================================
# [C] grouped permutation importance
# =================================================================================================================

def declared_feature(column: str) -> str:
    """The declared feature of a design column (``prev_end=<category>`` -> ``prev_end``)."""
    return str(column).split(INDICATOR_SEPARATOR, 1)[0]


def main_groups(features: Sequence[str], groups=ABLATION_GROUPS) -> OrderedDict:
    """Declared feature groups restricted to the design columns ``features`` (indicator columns count as their
    declared feature); empty groups dropped."""
    out = OrderedDict()
    for group in groups:
        cols = [c for d in foul_features.FEATURE_GROUPS[group] for c in features if declared_feature(c) == d]
        if cols:
            out[group] = cols
    return out


def grouped_permutation_importance(season, predict: Callable, frame: pd.DataFrame, features: Sequence[str], y, *,
                                   k: int | None = None, groups: Mapping | None = None,
                                   repeats: int = PERMUTATION_REPEATS, expected_p=None) -> dict:
    """[C] Increase in mean log loss when one group's columns are permuted jointly across rows (descriptive).

    ``predict(X) -> p`` scores a model-ready frame ``X = frame[features]`` (rows sorted by game_id,
    possession_number; raw probabilities). One generator per season, ``default_rng(stream("permutation_importance",
    k))``, draws one ``permutation(n)`` per (group, repeat), groups in ``MAIN_GROUPS`` order, then repeats; the
    permutation is applied to all of the group's columns at once (prev_end's indicators as one column). If
    ``expected_p`` is given the unpermuted predictions must reproduce it (max abs difference <= 1e-9).
    """
    labels = guard(season, frame)
    order_check = frame[["game_id", "possession_number"]].astype({"game_id": str})
    if not order_check.equals(order_check.sort_values(["game_id", "possession_number"], kind="mergesort")):
        raise AnalysisError("rows must be sorted by (game_id, possession_number)")
    k = season_index(labels) if k is None else int(k)
    features = list(features)
    X = frame[features]
    y = np.asarray(y, dtype=float)
    _rows(len(X), y)
    base_p = np.asarray(predict(X), dtype=float)
    if expected_p is not None and np.max(np.abs(base_p - np.asarray(expected_p, dtype=float))) > 1e-9:
        raise AnalysisError("predictions do not reproduce the stored predictions")
    base = foul_eval.mean_log_loss(y, base_p)
    groups = main_groups(features) if groups is None else OrderedDict(groups)
    rng = _rng("permutation_importance", k)
    rows = []
    for group, cols in groups.items():
        increases = []
        for _ in range(repeats):
            order = rng.permutation(len(X))
            shuffled = X.copy()
            for col in cols:
                shuffled[col] = X[col].take(order).set_axis(X.index)
            increases.append(foul_eval.mean_log_loss(y, predict(shuffled)) - base)
        rows.append({"group": group, "columns": list(cols), "mean_increase": float(np.mean(increases)),
                     "sd_increase": float(np.std(increases, ddof=1)) if repeats > 1 else None,
                     "min_increase": float(np.min(increases)), "max_increase": float(np.max(increases)),
                     "increases": [float(v) for v in increases]})
    ranked = sorted(rows, key=lambda r: -r["mean_increase"])
    return {"seasons": list(labels), "k": k, "rows": len(X), "base_log_loss": base, "repeats": repeats,
            "rng": f"numpy.random.default_rng({foul_spec.stream('permutation_importance', k)}): one permutation(n) "
                   "per (group, repeat), groups in MAIN_GROUPS order, then repeats",
            "probabilities": "raw", "note": "descriptive: permuting correlated features creates unrealistic rows",
            "table": ranked}


# =================================================================================================================
# [D] SHAP: exact path-dependent TreeSHAP for LightGBM and HistGradientBoosting
# =================================================================================================================

def _is_hgb(model) -> bool:
    from sklearn.ensemble import HistGradientBoostingClassifier
    return isinstance(model, HistGradientBoostingClassifier)


def _booster(model):
    """The LightGBM booster of ``model`` (a Booster or an LGBMClassifier), or None for HGB."""
    if _is_hgb(model):
        return None
    booster = model.booster_ if hasattr(model, "booster_") else model
    try:
        import lightgbm
    except Exception as exc:  # missing package or missing OpenMP runtime
        raise ImportError("lightgbm is required for SHAP of a LightGBM model; on macOS see "
                          "foul_model.ensure_lightgbm_runtime") from exc
    if not isinstance(booster, lightgbm.Booster):
        raise TypeError("a fitted HistGradientBoostingClassifier or lightgbm.Booster is required")
    return booster


def _matrix(X) -> np.ndarray:
    return np.asarray(X.to_numpy(dtype=float) if hasattr(X, "columns") else X, dtype=float)


def raw_margin(model, X) -> np.ndarray:
    """The booster's raw log-odds margin (before any Platt map); HGB inside ``threadpool_limits(THREADS)``."""
    x = _matrix(X)
    booster = _booster(model)
    if booster is None:
        with _thread_limit():
            return np.asarray(model.decision_function(x), dtype=float)
    return np.asarray(booster.predict(x, raw_score=True), dtype=float)


def _thread_limit():
    """Spec section 3: every HistGradientBoosting predict runs inside ``threadpool_limits(foul_spec.THREADS)``."""
    from threadpoolctl import threadpool_limits

    return threadpool_limits(limits=foul_spec.THREADS)


def tree_shap_values(model, X) -> dict:
    """[D] Exact path-dependent TreeSHAP values on the raw log-odds, columns in ``X``'s order: LightGBM from
    ``Booster.predict(pred_contrib=True)``, HGB from ``shap.TreeExplainer``. Additivity (fail closed): max over rows
    of |sum_j phi_ij + expected value - raw margin| <= ``SHAP_ADDITIVITY_TOL``, else ``SHAPWithheld``."""
    x = _matrix(X)
    booster = _booster(model)
    if booster is None:
        import shap

        explainer = shap.TreeExplainer(model, feature_perturbation="tree_path_dependent")
        values = np.asarray(explainer.shap_values(x), dtype=float)
        if values.ndim == 3:  # some versions return a class axis
            values = values[..., -1]
        expected = np.full(len(x), float(np.ravel(explainer.expected_value)[-1]))
        method = "shap.TreeExplainer (path-dependent, raw log odds)"
    else:
        contrib = np.asarray(booster.predict(x, pred_contrib=True), dtype=float)
        values, expected = contrib[:, :-1], contrib[:, -1]
        method = "lightgbm Booster.predict(pred_contrib=True)"
    if values.shape != x.shape:
        raise SHAPWithheld(f"SHAP values have shape {values.shape}, expected {x.shape}")
    raw = raw_margin(model, x)
    error = float(np.max(np.abs(values.sum(axis=1) + expected - raw))) if len(raw) else 0.0
    if not error <= SHAP_ADDITIVITY_TOL:
        raise SHAPWithheld(f"SHAP values are not additive (max error {error:.3g} > {SHAP_ADDITIVITY_TOL:g})")
    return {"values": values, "expected_value": float(expected[0]) if len(expected) else None,
            "additivity_error": error, "method": method}


def _interaction_chunk(model, x: np.ndarray) -> np.ndarray:
    import shap

    target = _booster(model)
    explainer = shap.TreeExplainer(model if target is None else target, feature_perturbation="tree_path_dependent")
    values = np.asarray(explainer.shap_interaction_values(x), dtype=float)
    return values[..., -1] if values.ndim == 4 else values


def _interaction_values(model, x: np.ndarray, workers: int) -> np.ndarray:
    """Interaction values in chunks of ``SHAP_CHUNK_ROWS`` rows; with ``workers`` > 1 in a process pool built with
    ``initializer=foul_guard.install``, every task run through ``foul_guard.call_guarded``."""
    from concurrent.futures import ProcessPoolExecutor

    p = x.shape[1]
    chunks = [x[i:i + SHAP_CHUNK_ROWS] for i in range(0, len(x), SHAP_CHUNK_ROWS)]
    if not chunks:
        return np.empty((0, p, p))
    if workers <= 1 or len(chunks) == 1:
        return np.concatenate([_interaction_chunk(model, chunk) for chunk in chunks])
    with ProcessPoolExecutor(max_workers=min(workers, len(chunks)), initializer=foul_guard.install) as pool:
        futures = [pool.submit(foul_guard.call_guarded, _interaction_chunk, model, chunk) for chunk in chunks]
        return np.concatenate([future.result() for future in futures])


def lightgbm_missing_as_zero(model, x: np.ndarray) -> tuple[np.ndarray, list[int]]:
    """(x with NaN set to 0.0 in the columns LightGBM itself reads that way, those column indices).

    A LightGBM feature whose every split has ``missing_type`` "None" (no missing value in its training data) sends a
    NaN at prediction time down the path of 0.0 (LightGBM's numerical decision converts it), so this changes no
    prediction; it is checked (raw margins identical) and fails closed otherwise. Used for the interaction values only:
    ``shap.TreeExplainer.shap_interaction_values`` does not apply that conversion and then fails the additivity check
    on such rows, while its SHAP values do (and equal ``pred_contrib``). HGB models are returned unchanged."""
    booster = _booster(model)
    if booster is None or not np.isnan(x).any():
        return x, []
    columns = [j for j in _none_missing_columns(booster) if np.isnan(x[:, j]).any()]
    if not columns:
        return x, []
    mapped = x.copy()
    for j in columns:
        mapped[np.isnan(mapped[:, j]), j] = 0.0
    if not np.array_equal(booster.predict(mapped, raw_score=True), booster.predict(x, raw_score=True)):
        raise SHAPWithheld("setting NaN to 0 in LightGBM missing_type None columns changed a prediction")
    return mapped, columns


def _none_missing_columns(booster) -> list[int]:
    """Columns every split of which has LightGBM ``missing_type`` "None" (no missing value in the training data):
    LightGBM reads a NaN there as 0.0 at prediction time."""
    kinds: dict[int, set] = {}

    def walk(node):
        if "split_feature" in node:
            kinds.setdefault(int(node["split_feature"]), set()).add(node.get("missing_type"))
            walk(node["left_child"])
            walk(node["right_child"])
    for tree in booster.dump_model()["tree_info"]:
        walk(tree["tree_structure"])
    return [j for j, found in sorted(kinds.items()) if found == {"None"}]


def nan_as_zero_report(model, X, games=None) -> dict:
    """Which scored rows a frozen tree model reads with a substituted value for a missing feature (never raises;
    review finding STAT-3). LightGBM: columns whose every split has ``missing_type`` "None" and that are NaN in ``X``
    are read as 0.0 (``nan_as_zero_columns``, with the affected rows and games). HistGradientBoosting: a feature with
    no missing value in its training data sends NaN to the child with more training samples (scikit-learn), so only
    the NaN counts per column are reported."""
    x = _matrix(X)
    columns = [str(c) for c in X.columns] if hasattr(X, "columns") else [str(j) for j in range(x.shape[1])]
    nan = np.isnan(x)
    out = {"rows": int(len(x)), "rows_with_any_missing": int(nan.any(axis=1).sum())}
    booster = _booster(model)
    if booster is None:
        return {**out, "family": "hgb", "rule": "scikit-learn: NaN follows the training missing-value path, or the "
                "child with more samples when the feature had no missing value in training",
                "missing_by_column": {columns[j]: int(nan[:, j].sum()) for j in range(x.shape[1]) if nan[:, j].any()}}
    zero = [j for j in _none_missing_columns(booster) if nan[:, j].any()]
    affected = nan[:, zero].any(axis=1) if zero else np.zeros(len(x), dtype=bool)
    out.update(family="lightgbm", rule="LightGBM: NaN in a column whose splits all have missing_type None is read as "
               "0.0 (descriptive record of that substitution; predictions unchanged)",
               nan_as_zero_columns=[columns[j] for j in zero],
               nan_as_zero_rows_by_column={columns[j]: int(nan[:, j].sum()) for j in zero},
               nan_as_zero_rows=int(affected.sum()))
    if games is not None:
        out["nan_as_zero_games"] = int(len(set(np.asarray(games)[affected])))
    return out


def tree_shap_interaction_values(model, X, *, workers: int = SHAP_WORKERS) -> dict:
    """[D] Exact path-dependent SHAP interaction values (n x p x p, raw scale) from
    ``shap.TreeExplainer.shap_interaction_values``. Additivity (fail closed): max |sum_k Phi_ijk - phi_ij| <=
    ``SHAP_ADDITIVITY_TOL``, phi the SHAP values of the same rows (``tree_shap_values``). For LightGBM, NaN in a
    column the booster reads as 0.0 is passed as 0.0 (``lightgbm_missing_as_zero``; predictions unchanged)."""
    x = _matrix(X)
    phi = tree_shap_values(model, x)
    x_inter, mapped = lightgbm_missing_as_zero(model, x)
    values = _interaction_values(model, x_inter, workers)
    if values.shape != (x.shape[0], x.shape[1], x.shape[1]):
        raise SHAPWithheld(f"interaction values have shape {values.shape}")
    error = float(np.max(np.abs(values.sum(axis=2) - phi["values"]))) if len(x) else 0.0
    if not error <= SHAP_ADDITIVITY_TOL:
        raise SHAPWithheld(f"SHAP interaction values are not additive: max |sum_k Phi_ijk - phi_ij| = {error:.3g}")
    return {"values": values, "phi": phi["values"], "row_sum_error": error,
            "values_additivity_error": phi["additivity_error"],
            "lightgbm_nan_as_zero_columns": mapped,
            "method": "shap.TreeExplainer.shap_interaction_values (path-dependent, raw log odds)"}


def aggregate_columns(values: np.ndarray, names: Sequence[str]) -> tuple[np.ndarray, list[str]]:
    """Sum design columns into declared features (prev_end = the sum over its indicators); declared order kept."""
    declared = list(dict.fromkeys(declared_feature(n) for n in names))
    index = [declared.index(declared_feature(n)) for n in names]
    out = np.zeros((values.shape[0], len(declared)))
    for j, d in enumerate(index):
        out[:, d] += values[:, j]
    return out, declared


def shap_importance(season, model, frame: pd.DataFrame, features: Sequence[str], *, k: int | None = None,
                    return_values: bool = False) -> dict:
    """[D] Mean |SHAP| (and mean SHAP) per declared feature on the D sample (``shap_sample``) of ``frame``.

    ``frame`` holds keys (``game_id``, ``possession_number``, ``season``) and the model's design columns ``features``
    (prev_end as indicators; its SHAP value is the sum over them). Raises ``SHAPWithheld`` when the additivity check
    fails (the caller reports the output, and every read that ranks or plots by it, as withheld).
    """
    labels = guard(season, frame)
    k = season_index(labels) if k is None else int(k)
    positions = shap_sample(frame, k)
    X = frame.iloc[positions][list(features)]
    result = tree_shap_values(model, X)
    declared_values, declared = aggregate_columns(result["values"], list(features))
    table = pd.DataFrame({"feature": declared, "mean_abs_shap": np.abs(declared_values).mean(axis=0),
                          "mean_shap": declared_values.mean(axis=0)})
    table = table.sort_values(["mean_abs_shap", "feature"], ascending=[False, True], kind="mergesort")
    table["rank"] = np.arange(1, len(table) + 1)
    out = {"seasons": list(labels), "k": k, "rows": int(len(X)), "sample": SHAP_SAMPLE,
           "rng": f"default_rng({foul_spec.stream('shap_sample', k)}): {foul_spec.STREAM_USE['shap_sample']}",
           "scale": "raw log-odds of the booster (before any Platt map)", "expected_value": result["expected_value"],
           "method": result["method"], "additivity_error": result["additivity_error"],
           "additivity_tol": SHAP_ADDITIVITY_TOL, "table": _records(table)}
    if return_values:
        out.update(values=result["values"], declared_values=declared_values, declared=declared, positions=positions)
    return out


def top_features(importance: dict, k: int = PD_TOP_FEATURES) -> list[str]:
    return [row["feature"] for row in importance["table"][:k]]


def _pair_position(features: Sequence[str], a: str, b: str) -> tuple[int, int]:
    order = list(dict.fromkeys(declared_feature(n) for n in features))
    i, j = order.index(a), order.index(b)
    return (i, j) if i <= j else (j, i)


def shap_interactions(season, model, frame: pd.DataFrame, features: Sequence[str], *, k: int | None = None,
                      named=NAMED_PAIRS, top: int = SHAP_TOP_PAIRS, workers: int = SHAP_WORKERS) -> dict:
    """[D] Interaction statistics on the interaction sample (``stream("shap_interaction_sample", k)``, 5,000 rows).

    A pair's statistic is the mean over the sample of |Phi_ijk + Phi_ikj| (its total interaction) for declared
    features j != k; prev_end is one feature (its Phi entries summed over its indicator columns on each side; two
    prev_end indicators never form a pair). The named pairs (D's four and I(ii)'s off_lineup_ft_pct_min x
    endgame_window) are reported and excluded from the top-``top`` ranking of the off-diagonal pairs; ties by the
    pair's (j, k) positions in ``MAIN_TREE_FEATURES``. Fail closed (``SHAPWithheld``) on the additivity check.
    """
    labels = guard(season, frame)
    k = season_index(labels) if k is None else int(k)
    positions = interaction_sample(frame, k)
    X = frame.iloc[positions][list(features)]
    result = tree_shap_interaction_values(model, X, workers=workers)
    names = list(features)
    declared_names = list(dict.fromkeys(declared_feature(n) for n in names))
    member = np.zeros((len(names), len(declared_names)))
    for j, n in enumerate(names):
        member[j, declared_names.index(declared_feature(n))] = 1.0
    agg = np.einsum("nij,ia,jb->nab", result["values"], member, member)
    total = agg + agg.transpose(0, 2, 1)
    pair = np.abs(total).mean(axis=0)
    signed = total.mean(axis=0)
    index = {n: i for i, n in enumerate(declared_names)}
    named_rows, excluded = [], set()
    for a, b in named:
        if a in index and b in index:
            i, j = sorted((index[a], index[b]))
            excluded.add((i, j))
            named_rows.append({"feature_a": a, "feature_b": b, "mean_abs_interaction": float(pair[i, j]),
                               "mean_interaction": float(signed[i, j]), "available": True})
        else:
            named_rows.append({"feature_a": a, "feature_b": b, "available": False,
                               "reason": "feature not in the model"})
    iu = np.triu_indices(len(declared_names), k=1)
    candidates = [(float(pair[i, j]), i, j) for i, j in zip(*iu) if (i, j) not in excluded]
    candidates.sort(key=lambda t: (-t[0], t[1], t[2]))
    top_rows = [{"feature_a": declared_names[i], "feature_b": declared_names[j], "mean_abs_interaction": v,
                 "mean_interaction": float(signed[i, j])} for v, i, j in candidates[:top]]
    return {"seasons": list(labels), "k": k, "rows": int(len(X)), "sample": SHAP_INTERACTION_SAMPLE,
            "rng": f"default_rng({foul_spec.stream('shap_interaction_sample', k)}): "
                   f"{foul_spec.STREAM_USE['shap_interaction_sample']}", "method": result["method"],
            "row_sum_error": result["row_sum_error"], "values_additivity_error": result["values_additivity_error"],
            "additivity_tol": SHAP_ADDITIVITY_TOL,
            "lightgbm_nan_as_zero_columns": [list(features)[j] for j in result["lightgbm_nan_as_zero_columns"]],
            "pair_statistic": foul_spec.secondary_analyses()["D"]["constants"]["pair_statistic"],
            "named": named_rows, "top_pairs": top_rows}


# =================================================================================================================
# [E] partial dependence and ICE (and the PDP reads of I(ii), I(iii))
# =================================================================================================================

def _platt(p: np.ndarray, platt) -> np.ndarray:
    """The frozen Platt map (a, b) applied elementwise (``foul_spec.platt_map``); clipped identity for None."""
    p = np.asarray(p, dtype=float)
    if platt is None:
        return foul_eval.clip(p.ravel()).reshape(p.shape)
    a, b = platt
    return foul_spec.platt_map(p.ravel(), float(a), float(b)).reshape(p.shape)


def _predict_matrix(model, X: pd.DataFrame) -> np.ndarray:
    with _thread_limit():
        return np.asarray(model.predict_proba(X)[:, 1], dtype=float)


def _ice(model, X: pd.DataFrame, name: str, features: Sequence[str]) -> tuple[list, np.ndarray, bool]:
    """(grid, ICE matrix n x grid, categorical) of ``name`` on ``X`` (probabilities of ``model``).

    prev_end takes one grid value per category, its indicator vector set to that category; a numeric feature uses
    ``sklearn.inspection.partial_dependence(kind='both', method='brute', custom_values={name: foul_spec.pd_grid(...)})``
    with the grid computed on the non-missing values of ``X``."""
    from sklearn.inspection import partial_dependence

    indicators = [c for c in features if INDICATOR_SEPARATOR in str(c) and declared_feature(c) == name]
    if indicators:
        grid, columns = [], []
        for column in indicators:
            Xg = X.copy()
            Xg[indicators] = 0.0
            Xg[column] = 1.0
            grid.append(str(column).split(INDICATOR_SEPARATOR, 1)[1])
            columns.append(_predict_matrix(model, Xg))
        return grid, np.column_stack(columns), True
    if name not in X.columns:
        raise AnalysisError(f"{name!r} is not a model feature")
    grid = foul_spec.pd_grid(X[name].to_numpy(dtype=float))
    with _thread_limit():
        result = partial_dependence(model, X, [name], kind="both", method="brute",
                                    custom_values={name: np.asarray(grid)}, response_method="predict_proba")
    return [float(v) for v in result["grid_values"][0]], np.asarray(result["individual"][0], dtype=float), False


def partial_dependence_table(season, model, frame: pd.DataFrame, features: Sequence[str], targets: Sequence[str], *,
                             k: int | None = None, row_mask=None, platt=None, label: str | None = None) -> dict:
    """[E, I(ii), I(iii)] Partial dependence and ICE summary (calibrated probability scale) for each declared feature
    in ``targets``.

    Rows: E's sample (``pd_sample``: ``stream("pd_sample", k)``, 20,000 rows) of ``frame``, filtered by
    ``row_mask`` (over ``frame``'s rows) for the I(ii) reads. ``model.predict_proba`` gives the raw probabilities and
    ``platt = (a, b)`` applies the frozen Platt map to every ICE value before averaging. Per grid value: PD and the
    ``ICE_QUANTILES`` of the centred ICE curves (each curve minus its value at the first grid value). For a feature
    with missing values in these rows, the average prediction with the feature set to missing in every row is
    reported separately (``missing_value``), outside the curve and the ICE quantiles. A read whose rows hold no
    non-missing value of a feature is reported as empty.
    """
    labels = guard(season, frame)
    k = season_index(labels) if k is None else int(k)
    positions = pd_sample(frame, k)
    if row_mask is not None:
        positions = positions[np.asarray(row_mask, dtype=bool)[positions]]
    X = frame.iloc[positions][list(features)].reset_index(drop=True)
    out = []
    for name in targets:
        columns = [c for c in features if declared_feature(c) == name]
        if not columns:
            raise AnalysisError(f"{name!r} is not a model feature")
        categorical = len(columns) > 1 or INDICATOR_SEPARATOR in str(columns[0])
        if len(X) == 0 or (not categorical and X[name].isna().all()):
            out.append({"feature": name, "available": False, "empty": True,
                        "reason": "no row of this read holds a non-missing value of the feature"})
            continue
        grid, ice, categorical = _ice(model, X, name, features)
        ice = _platt(ice, platt)
        centred = ice - ice[:, :1]
        quantiles = np.quantile(centred, ICE_QUANTILES, axis=0)
        rows = []
        for j, value in enumerate(grid):
            row = {"value": _plain(value), "pd": float(ice[:, j].mean())}
            for q, qv in zip(ICE_QUANTILES, quantiles[:, j]):
                row[f"centred_ice_q{int(round(q * 100)):02d}"] = float(qv)
            rows.append(row)
        record = {"feature": name, "available": True, "categorical": categorical, "grid": rows,
                  "pd_range": float(ice.mean(axis=0).max() - ice.mean(axis=0).min())}
        if not categorical:
            missing_rows = int(X[name].isna().sum())
            record["missing_rows"] = missing_rows
            if missing_rows:
                Xm = X.copy()
                Xm[name] = np.nan
                record["missing_value"] = {"label": "average prediction with the feature set to missing in every row",
                                           "pd": float(_platt(_predict_matrix(model, Xm), platt).mean())}
        out.append(record)
    return {"seasons": list(labels), "k": k, "rows": int(len(X)), "sample": PD_SAMPLE, "subset": label,
            "rng": f"default_rng({foul_spec.stream('pd_sample', k)}): {foul_spec.STREAM_USE['pd_sample']}",
            "grid": "foul_spec.pd_grid on the read's non-missing values",
            "scale": "probability" + (" (frozen Platt map applied)" if platt is not None else " (no recalibration "
                                                                                              "chosen)"),
            "features": out}


# =================================================================================================================
# [G] [O] where predictability lives
# =================================================================================================================

def subset_masks(frame: pd.DataFrame) -> OrderedDict:
    """``foul_spec.SUBSETS`` in order (``SUBSET_DEFINITIONS``): end game / other, periods 1-4, overtime, regular
    season / playoffs and the four rule eras from the era indicators."""
    period, clock = frame["period"].to_numpy(dtype=float), frame["clock"].to_numpy(dtype=float)
    end = foul_eval.endgame_mask(period, clock)
    game_type = frame["game_type"].astype(str).to_numpy()
    era = {c: pd.to_numeric(frame[c], errors="raise").to_numpy(dtype=float) for c in ("era_2021", "era_2022",
                                                                                      "era_2024b")}
    if any(np.isnan(v).any() for v in era.values()):
        raise AnalysisError("era indicators are missing on some rows")
    masks = OrderedDict([("endgame", end), ("other", ~end)])
    for p in range(1, OVERTIME_PERIOD):
        masks[f"period_{p}"] = period == p
    masks["overtime"] = period >= OVERTIME_PERIOD
    masks["regular_season"] = game_type == "regular_season"
    masks["playoffs"] = game_type == "playoffs"
    masks["era_2020_21"] = era["era_2021"] == 0
    masks["era_2021_22"] = (era["era_2021"] == 1) & (era["era_2022"] == 0)
    masks["era_2022_23_to_shift"] = (era["era_2022"] == 1) & (era["era_2024b"] == 0)
    masks["era_post_shift"] = era["era_2024b"] == 1
    if tuple(masks) != SUBSETS:
        raise AnalysisError("subset masks differ from the declared SUBSETS")
    return masks


def subset_base_rates(frame: pd.DataFrame, y) -> dict:
    """Pooled y rate of the training rows in each declared subset (None where a subset has no training rows)."""
    y = np.asarray(y, dtype=float)
    return {name: (float(y[mask].mean()) if mask.any() else None) for name, mask in subset_masks(frame).items()}


def _subset_row(ys, pm, pr, games, base_rate, subset_rate, plan) -> dict:
    ll_m, ll_r = foul_eval.mean_log_loss(ys, pm), foul_eval.mean_log_loss(ys, pr)
    ll_train = foul_eval.base_rate_log_loss(ys, base_rate)
    delta = foul_eval.paired_log_loss(ys, pm, pr, None, plan.season_index, plan=plan, levels=(foul_spec.CONFIDENCE,))
    record = {"available": True, "rate": float(ys.mean()), "ll_model": ll_m, "ll_reference": ll_r,
              "mcfadden_model": foul_eval.mcfadden(ll_m, ll_train),
              "mcfadden_reference": foul_eval.mcfadden(ll_r, ll_train),
              "auc_model": foul_eval.roc_auc(ys, pm), "auc_reference": foul_eval.roc_auc(ys, pr),
              "delta_log_loss": delta["estimate"], "delta_interval_95": delta["interval_95"],
              "delta_p_value": delta["p_value"], "bootstrap": plan.describe()}
    if subset_rate is not None and 0 < subset_rate < 1:
        ll_sub = foul_eval.base_rate_log_loss(ys, subset_rate)
        record.update(training_subset_rate=float(subset_rate),
                      mcfadden_model_subset_rate=foul_eval.mcfadden(ll_m, ll_sub),
                      mcfadden_reference_subset_rate=foul_eval.mcfadden(ll_r, ll_sub))
    return record


def subset_metrics(season, frame: pd.DataFrame, y, p_model, p_reference, base_rate: float, *, source: str,
                   k: int | None = None, plan=None, subset_rates: Mapping | None = None, by_season: bool = False,
                   training_seasons=None) -> dict:
    """[G] Metrics per declared subset for the main model and the reference, and the paired difference vs the
    reference.

    McFadden skill over the training base rate and over the training subset base rate (``subset_rates``). Intervals:
    the whole season uses ``plan`` (the primary draw matrix) or ``stream("primary_bootstrap", k)``; subset j of a
    scored season ``stream("subset_bootstrap", k, j)``; training out-of-fold subsets
    ``stream("training_subset_bootstrap", j)`` (k = 0); with ``by_season`` training season i alone
    ``stream("training_season_bootstrap", i)`` (i = index in ``training_seasons``). ``source`` labels the
    predictions (``test``, ``out_of_fold``...).
    """
    labels = guard(season, frame)
    k = season_index(labels) if k is None else int(k)
    y = np.asarray(y, dtype=float)
    p_model, p_reference = np.asarray(p_model, dtype=float), np.asarray(p_reference, dtype=float)
    _rows(len(frame), y, p_model, p_reference)
    games = frame["game_id"].astype(str).to_numpy()
    rates = dict(subset_rates or {})
    whole = plan if plan is not None else foul_eval.GameBootstrap(
        games, foul_eval.stream_index("primary_bootstrap", k), seed=SEED)
    rows = [{"subset": "all", "rows": len(y), "games": int(len(set(games))),
             **_subset_row(y, p_model, p_reference, games, base_rate, None, whole)}]
    training = source == "out_of_fold"
    for j, (name, mask) in enumerate(subset_masks(frame).items()):
        n = int(mask.sum())
        record = {"subset": name, "subset_index": j, "rows": n, "games": int(len(set(games[mask]))) if n else 0}
        if n == 0 or record["games"] < 2 or y[mask].min() == y[mask].max():
            rows.append({**record, "available": False, "reason": "fewer than two games or one outcome class"})
            continue
        stream = (foul_eval.stream_index("training_subset_bootstrap", j) if training
                  else foul_eval.subset_stream(k, name))
        sub_plan = foul_eval.GameBootstrap(games[mask], stream, seed=SEED)
        rows.append({**record, **_subset_row(y[mask], p_model[mask], p_reference[mask], games[mask], base_rate,
                                             rates.get(name), sub_plan)})
    if by_season:
        seasons = frame["season"].astype(str).to_numpy()
        order = list(training_seasons or foul_spec.TRAINING_SEASONS)
        for label in sorted(set(seasons)):
            mask = seasons == label
            record = {"subset": f"season:{label}", "rows": int(mask.sum()), "games": int(len(set(games[mask])))}
            if record["games"] < 2 or y[mask].min() == y[mask].max():
                rows.append({**record, "available": False, "reason": "fewer than two games or one outcome class"})
                continue
            sub_plan = foul_eval.GameBootstrap(games[mask], foul_eval.training_season_stream(order.index(label)),
                                               seed=SEED)
            rows.append({**record, **_subset_row(y[mask], p_model[mask], p_reference[mask], games[mask], base_rate,
                                                 None, sub_plan)})
    return {"seasons": list(labels), "source": source, "k": k, "base_rate": float(base_rate), "table": rows}


# =================================================================================================================
# [H] foul types, [I-ii] [I-iii] SHAP reads, [N] calibration
# =================================================================================================================

def foul_type_summary(season, y_by_type: Mapping, p_by_type: Mapping, base_rates: Mapping, *,
                      shap_by_type: Mapping | None = None, top: int = TYPE_TOP_FEATURES) -> dict:
    """[H] McFadden skill (training base rate of that type), ROC AUC and the top SHAP features per foul type (D's
    sample and additivity check; withheld if it fails)."""
    labels = guard(season)
    rows = []
    for name in y_by_type:
        y, p = np.asarray(y_by_type[name], dtype=float), np.asarray(p_by_type[name], dtype=float)
        ll = foul_eval.mean_log_loss(y, p)
        record = {"target": name, "rows": len(y), "base_rate": float(base_rates[name]), "log_loss": ll,
                  "mcfadden": foul_eval.mcfadden(ll, foul_eval.base_rate_log_loss(y, base_rates[name])),
                  "roc_auc": foul_eval.roc_auc(y, p), "probabilities": "raw"}
        if shap_by_type and name in shap_by_type:
            entry = shap_by_type[name]
            if entry.get("withheld"):
                record["top_features"] = {"withheld": True, "reason": entry.get("reason")}
            else:
                record["top_features"] = [{"feature": r["feature"], "mean_abs_shap": r["mean_abs_shap"]}
                                          for r in entry["table"][:top]]
        rows.append(record)
    return {"seasons": list(labels), "table": rows}


def feature_profile_summary(season, shap_values: np.ndarray, X: pd.DataFrame, features: Sequence[str], endgame, *,
                            bins: int = PROFILE_BINS) -> dict:
    """[I-ii, I-iii] SHAP reads: mean |SHAP| overall / end game / other for each feature, and mean SHAP by
    equal-count bin of the feature's value (descriptive). ``shap_values`` (declared columns, D sample) are aligned
    with the rows of ``X`` and with its columns other than ``season``."""
    labels = guard(season, X) if "season" in X.columns else guard(season)
    values = np.asarray(shap_values, dtype=float)
    endgame = np.asarray(endgame, dtype=bool)
    columns = [str(c) for c in X.columns if c != "season"]
    _rows(len(X), values, endgame)
    if values.ndim != 2 or values.shape[1] != len(columns):
        raise AnalysisError("shap_values must have one column per feature column of X")
    rows = []
    for name in features:
        if name not in columns:
            rows.append({"feature": name, "available": False})
            continue
        phi, x = values[:, columns.index(name)], X[name].to_numpy(dtype=float)
        record = {"feature": name, "available": True, "mean_abs_shap": float(np.abs(phi).mean()),
                  "mean_abs_shap_endgame": float(np.abs(phi[endgame]).mean()) if endgame.any() else None,
                  "mean_abs_shap_other": float(np.abs(phi[~endgame]).mean()) if (~endgame).any() else None}
        known = ~np.isnan(x)
        binned = []
        if known.sum() >= bins:
            edges = np.unique(np.quantile(x[known], np.linspace(0, 1, bins + 1)))
            code = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, len(edges) - 2)
            for part, mask in (("endgame", endgame), ("other", ~endgame)):
                for b in range(len(edges) - 1):
                    sel = mask & known & (code == b)
                    binned.append({"part": part, "bin": b, "lower": float(edges[b]), "upper": float(edges[b + 1]),
                                   "rows": int(sel.sum()), "mean_shap": float(phi[sel].mean()) if sel.any() else None})
        record["missing_rows"] = int((~known).sum())
        record["bins"] = binned
        rows.append(record)
    return {"seasons": list(labels), "rows": int(len(X)), "table": rows,
            "undeclared_descriptive": {"keys": ["bins"], "note": f"mean SHAP by {bins} equal-count value bins; fixed "
                                       "in code, not declared by the specification (descriptive only)"}}


def calibration_report(season, y, p, base_rate: float, period, clock, *, threshold: float | None = None) -> dict:
    """[N] ``foul_eval.secondary_metrics`` overall, end game and other (10 equal-count reliability bins, slope and
    intercept, the classification report at the out-of-fold training threshold)."""
    labels = guard(season)
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    end = foul_eval.endgame_mask(period, clock)
    out = {"seasons": list(labels), "threshold": threshold}
    for name, mask in (("all", np.ones(len(y), dtype=bool)), ("endgame", end), ("other", ~end)):
        if mask.sum() == 0 or y[mask].min() == y[mask].max():
            out[name] = {"available": False, "rows": int(mask.sum())}
        else:
            out[name] = {"available": True, **foul_eval.secondary_metrics(y[mask], p[mask], base_rate,
                                                                          threshold=threshold)}
    return out


# =================================================================================================================
# [I-i] players: ridge logistic regression with an offset
# =================================================================================================================

def _lineup_matrix(lineups: pd.DataFrame, side: str) -> np.ndarray:
    cols = [f"{side}_player_{i}" for i in range(1, 6)]
    return lineups[cols].astype("Float64").to_numpy(dtype=float, na_value=np.nan)


def player_counts(lineups: pd.DataFrame) -> dict:
    """On-court possessions per player and side (``def``/``off``) in ``lineups``."""
    out = {}
    for side in ("def", "off"):
        block = _lineup_matrix(lineups, side).ravel()
        block = block[~np.isnan(block)].astype(np.int64)
        ids, counts = np.unique(block, return_counts=True)
        out[side] = dict(zip(ids.tolist(), counts.tolist()))
    return out


def eligible_players(lineups: pd.DataFrame, minimum: int = PLAYER_MIN_POSSESSIONS) -> dict:
    """Players with at least ``minimum`` on-court possessions on that side, sorted by id."""
    counts = player_counts(lineups)
    return {side: sorted(pid for pid, n in counts[side].items() if n >= minimum) for side in ("def", "off")}


def player_design(lineups: pd.DataFrame, players: Mapping) -> tuple[sparse.csr_matrix, list[str]]:
    """Sparse 0/1 on-court design: one column per eligible defender (``def:<id>``) then offensive player."""
    blocks, names = [], []
    for side in ("def", "off"):
        ids = pd.Index(players[side], dtype="int64")
        block = _lineup_matrix(lineups, side)
        codes = np.full(block.shape, -1, dtype=np.int64)
        known = ~np.isnan(block)
        codes[known] = ids.get_indexer(block[known].astype(np.int64))
        r, c = np.nonzero(codes >= 0)
        blocks.append(sparse.csr_matrix((np.ones(len(r)), (r, codes[r, c])), shape=(len(lineups), len(ids))))
        names += [f"{side}:{pid}" for pid in ids]
    return sparse.hstack(blocks, format="csr"), names


def _ridge_logistic(X, y, offset, lam: float, *, weights=None, start=None) -> dict:
    """Minimize sum_i w_i [log(1 + e^eta_i) - y_i eta_i] + lam/2 ||beta||^2 with eta = offset + b0 + X beta
    (intercept unpenalized), by scipy L-BFGS-B with the analytic gradient (maxiter, gtol from foul_spec)."""
    X = sparse.csr_matrix(X)
    y, offset = np.asarray(y, dtype=float), np.asarray(offset, dtype=float)
    w = np.ones(len(y)) if weights is None else np.asarray(weights, dtype=float)
    k = X.shape[1]
    XT = X.T.tocsr()

    def objective(theta):
        eta = offset + theta[0] + X @ theta[1:]
        loss = float(np.sum(w * (np.logaddexp(0.0, eta) - y * eta)) + 0.5 * lam * theta[1:] @ theta[1:])
        r = w * (special.expit(eta) - y)
        return loss, np.concatenate([[r.sum()], XT @ r + lam * theta[1:]])

    theta0 = np.zeros(k + 1) if start is None else np.asarray(start, dtype=float)
    res = optimize.minimize(objective, theta0, jac=True, method="L-BFGS-B",
                            options={"maxiter": RIDGE_MAXITER, "gtol": RIDGE_GTOL})
    return {"intercept": float(res.x[0]), "beta": res.x[1:], "theta": res.x, "converged": bool(res.success),
            "iterations": int(res.nit), "objective": float(res.fun)}


def _heldout_loss(X, y, offset, theta) -> float:
    eta = offset + theta[0] + X @ theta[1:]
    return float(np.sum(np.logaddexp(0.0, eta) - y * eta))


def _choose_penalty(X, y, offset, games, *, grid=PLAYER_LAMBDA_GRID, folds: int = PLAYER_CV_FOLDS) -> dict:
    """Penalty minimizing the summed held-out log loss over ``GroupKFold(n_splits=folds)`` by game, no shuffle;
    exact ties go to the larger penalty."""
    from sklearn.model_selection import GroupKFold

    X = sparse.csr_matrix(X)
    splits = list(GroupKFold(n_splits=folds).split(np.zeros(len(y)), groups=np.asarray(games)))
    losses = []
    for lam in grid:
        total = 0.0
        for train, test in splits:
            fit = _ridge_logistic(X[train], y[train], offset[train], lam)
            if not fit["converged"]:
                raise AnalysisError(f"ridge fit did not converge in cross-validation (lambda {lam})")
            total += _heldout_loss(X[test], y[test], offset[test], fit["theta"])
        losses.append(total)
    losses = np.asarray(losses)
    best = int(np.flatnonzero(losses == losses.min())[-1])
    return {"lambda": float(grid[best]), "grid": [float(v) for v in grid], "cv_log_loss": losses.tolist(),
            "folds": folds, "source": "GroupKFold by game on these rows"}


def player_effects(season, lineups: pd.DataFrame, y, p_offset, *, k: int | None = None, players: Mapping | None = None,
                   penalty: float | None = None, minimum: int = PLAYER_MIN_POSSESSIONS, grid=PLAYER_LAMBDA_GRID,
                   folds: int = PLAYER_CV_FOLDS, bootstrap: int = PLAYER_BOOTSTRAP, top: int = PLAYER_TOP) -> dict:
    """[I-i] Player on-court effects (log-odds shifts relative to the offset model).

    ``lineups`` (keys + ``def_player_1..5``/``off_player_1..5``) aligned with ``y`` and ``p_offset`` (the model
    refit without the lineup groups: out-of-fold on training seasons, frozen on a test season). Eligible players have
    >= ``minimum`` on-court possessions on that side in these rows unless ``players`` is given. ``penalty`` None:
    lambda by grouped cross-validation (training seasons); a test season passes the training lambda. Intervals:
    percentiles of ``bootstrap`` refits on whole-game resamples from ``stream("player_bootstrap", k)`` (k = 0 on
    training), warm-started at the full fit.
    """
    labels = guard(season, lineups)
    k = season_index(labels) if k is None else int(k)
    y = np.asarray(y, dtype=float)
    offset = _logit(p_offset)
    _rows(len(lineups), y, offset)
    players = eligible_players(lineups, minimum) if players is None else {s: list(players[s]) for s in ("def", "off")}
    X, names = player_design(lineups, players)
    if X.shape[1] == 0:
        raise AnalysisError("no eligible players")
    games = lineups["game_id"].astype(str).to_numpy()
    if penalty is None:
        choice = _choose_penalty(X, y, offset, games, grid=grid, folds=folds)
    else:
        choice = {"lambda": float(penalty), "source": "given (the training lambda)"}
    lam = choice["lambda"]
    fit = _ridge_logistic(X, y, offset, lam)
    if not fit["converged"]:
        raise AnalysisError("ridge fit did not converge")
    unique, codes = foul_eval.game_index(games)
    stream = foul_eval.stream_index("player_bootstrap", k)
    draws, failed = [], 0
    if bootstrap:
        multiplicities = foul_eval.bootstrap_weights(len(unique), stream, resamples=bootstrap, seed=SEED)
        for row in multiplicities:
            refit = _ridge_logistic(X, y, offset, lam, weights=row[codes], start=fit["theta"])
            if refit["converged"]:
                draws.append(refit["beta"])
            else:
                failed += 1
    draws = np.asarray(draws) if draws else np.empty((0, X.shape[1]))
    counts = np.asarray(X.sum(axis=0)).ravel()
    table = pd.DataFrame({"player": names, "side": [n.split(":")[0] for n in names],
                          "person_id": [int(n.split(":")[1]) for n in names], "possessions": counts.astype(int),
                          "effect": fit["beta"]})
    if len(draws):
        table["lower_95"], table["upper_95"] = np.quantile(draws, [0.025, 0.975], axis=0)
        table["bootstrap_sd"] = draws.std(axis=0, ddof=1) if len(draws) > 1 else np.nan
    ranked = {}
    for side in ("def", "off"):
        part = table[table["side"] == side].sort_values(["effect", "person_id"], kind="mergesort")
        ranked[side] = {"top": _records(part.iloc[::-1].head(top)), "bottom": _records(part.head(top))}
    return {"seasons": list(labels), "k": k, "rows": len(y), "games": len(unique), "minimum_possessions": minimum,
            "players": {s: len(players[s]) for s in ("def", "off")}, "penalty": choice,
            "intercept": fit["intercept"], "bootstrap": {"resamples": bootstrap, "converged": len(draws),
                                                         "failed": failed,
                                                         "rng": f"default_rng({[SEED, *stream]}).integers"},
            "ranked": ranked, "table": _records(table)}


def eligibility_counts(train_lineups: pd.DataFrame, season_lineups: pd.DataFrame,
                       minimum: int = PLAYER_MIN_POSSESSIONS) -> dict:
    """How many players the declared test-season rule keeps (>= minimum on-court possessions in that season), how
    many the training rule keeps that appear in the season, and both."""
    season, train = eligible_players(season_lineups, minimum), eligible_players(train_lineups, minimum)
    present = player_counts(season_lineups)
    return {side: {"season_rule": len(season[side]),
                   "training_rule_present_in_season": len(set(train[side]) & set(present[side])),
                   "both_rules": len(set(season[side]) & set(train[side]))} for side in ("def", "off")}


def player_replication(season, train: dict, test: dict) -> dict:
    """[I-i] Pearson and Spearman correlation of training and test-season effects (players in both), per side."""
    labels = guard(season)
    declared = set(labels)
    if not set(train["seasons"]) | set(test["seasons"]) <= declared:
        raise foul_lock.OutcomeLocked("effect tables hold seasons that were not declared")
    a = pd.DataFrame(train["table"]).set_index("player")["effect"]
    b = pd.DataFrame(test["table"]).set_index("player")["effect"]
    rows = []
    for side in ("def", "off"):
        common = sorted(p for p in a.index.intersection(b.index) if p.startswith(side + ":"))
        record = {"side": side, "players": len(common)}
        if len(common) >= 3:
            x, z = a.loc[common].to_numpy(), b.loc[common].to_numpy()
            record["pearson"] = float(np.corrcoef(x, z)[0, 1])
            record["spearman"] = float(pd.Series(x).rank().corr(pd.Series(z).rank()))
        rows.append(record)
    return {"seasons": list(labels), "train_seasons": train["seasons"], "test_seasons": test["seasons"],
            "table": rows}


# =================================================================================================================
# [J] officials: Laplace-approximate multi-membership mixed logistic model with an exact offset
# =================================================================================================================

def _crews(game_ids, crews: Mapping) -> dict:
    """{game_id: (three official ids) or None}; a missing crew or one without exactly three distinct officials is
    unknown (excluded and counted by ``official_design``; the owner's crew rule, never partial)."""
    out = {}
    for gid in game_ids:
        value = crews.get(gid)
        if value is None or (isinstance(value, float) and np.isnan(value)) or value == "":
            out[gid] = None
            continue
        ids = tuple(str(v).strip() for v in (value.split("|") if isinstance(value, str) else value) if str(v).strip())
        out[gid] = ids if len(ids) == REF_CREW_SIZE and len(set(ids)) == REF_CREW_SIZE else None
    return out


def official_design(games, crews: Mapping) -> dict:
    """Multi-membership design: row r gets 1 in the column of each of its game's officials; plus a game indicator.
    Rows of games with an unknown crew are excluded (counted)."""
    games = np.asarray(games).astype(str)
    crew_of = _crews(sorted(set(games)), crews)
    keep = np.array([crew_of[g] is not None for g in games], dtype=bool)
    kept_games = sorted({g for g in games[keep]})
    officials = sorted({o for g in kept_games for o in crew_of[g]})
    o_index = {o: i for i, o in enumerate(officials)}
    rows = np.flatnonzero(keep)
    crew_matrix = np.array([[o_index[o] for o in crew_of[g]] for g in kept_games], dtype=np.int64).reshape(
        len(kept_games), REF_CREW_SIZE)
    row_game = pd.Index(kept_games).get_indexer(games[rows])
    r = np.repeat(np.arange(len(rows)), REF_CREW_SIZE)
    c = crew_matrix[row_game].ravel() if len(rows) else np.empty(0, dtype=np.int64)
    z_off = sparse.csr_matrix((np.ones(len(r)), (r, c)), shape=(len(rows), len(officials)))
    z_game = sparse.csr_matrix((np.ones(len(rows)), (np.arange(len(rows)), row_game)),
                               shape=(len(rows), len(kept_games)))
    game_count = {o: 0 for o in officials}
    for g in kept_games:
        for o in crew_of[g]:
            game_count[o] += 1
    return {"rows": rows, "z_officials": z_off, "z_games": z_game, "officials": officials, "games": kept_games,
            "official_games": game_count, "excluded_rows": int((~keep).sum()),
            "excluded_games": int(len(set(games[~keep])))}


class _Laplace:
    """Laplace-approximate marginal likelihood of the multi-membership model (lme4 ``glmer`` style, maximum likelihood).

    eta = offset + b0 + Z_o L_o v_o + Z_g L_g v_g with v ~ N(0, I), L_o = s_o I, L_g = s_g I (u = s v), so the model
    stays well defined as s -> 0. For fixed (s_o, s_g) the joint mode of (b0, v) is found by damped Newton steps; b0
    is a parameter held at that joint mode (as glmer with nAGQ = 0 estimates fixed effects within PIRLS), not
    integrated. The log marginal
    likelihood is f(mode) - 1/2 log|H_vv| (+ constant), H_vv the negative Hessian of the random effects v only (glmer's
    Laplace term covers the random effects; review finding STAT-1). The game block of H is diagonal, so H is solved
    through the Schur complement of that block; the conditional variances of the official effects are the diagonal of
    the inverse of the official block of that Schur complement (b0 and the variance parameters fixed, as lme4's
    ``condVar``).
    """

    def __init__(self, y, offset, z_off, z_game):
        self.y, self.offset = np.asarray(y, dtype=float), np.asarray(offset, dtype=float)
        self.zo = sparse.csr_matrix(z_off)
        self.zg = None if z_game is None else sparse.csr_matrix(z_game)
        self.k = self.zo.shape[1]
        self.g = 0 if self.zg is None else self.zg.shape[1]
        self.zo_t = self.zo.T.tocsr()
        self.zg_t = None if self.zg is None else self.zg.T.tocsr()
        self.state = np.zeros(1 + self.k + self.g)
        self.evaluations = 0

    def _eta(self, theta, so, sg):
        eta = self.offset + theta[0] + so * (self.zo @ theta[1:1 + self.k])
        if self.g:
            eta = eta + sg * (self.zg @ theta[1 + self.k:])
        return eta

    def _objective(self, theta, so, sg):
        eta = self._eta(theta, so, sg)
        return float(np.sum(self.y * eta - np.logaddexp(0.0, eta)) - 0.5 * theta[1:] @ theta[1:]), eta

    def mode(self, so: float, sg: float, *, tol: float = 1e-8, maxiter: int = 100) -> dict:
        """Joint mode of (b0, v) by damped Newton steps; stops when the full Newton step is below ``tol``."""
        theta = self.state.copy()
        value, eta = self._objective(theta, so, sg)
        k = self.k
        for _ in range(maxiter):
            mu = special.expit(eta)
            w, r = mu * (1 - mu), self.y - mu
            g_p = np.concatenate([[r.sum()], so * (self.zo_t @ r) - theta[1:1 + k]])
            zw = self.zo_t @ sparse.diags(w)
            a = np.empty((1 + k, 1 + k))
            a[0, 0] = w.sum()
            a[0, 1:] = a[1:, 0] = so * np.asarray(zw.sum(axis=1)).ravel()
            a[1:, 1:] = so * so * (zw @ self.zo).toarray() + np.eye(k)
            if self.g:
                g_q = sg * (self.zg_t @ r) - theta[1 + k:]
                c = sg * sg * (self.zg_t @ w) + 1.0
                b = np.empty((1 + k, self.g))
                b[0] = sg * (self.zg_t @ w)
                b[1:] = so * sg * (zw @ self.zg).toarray()
                schur = a - (b / c) @ b.T
                rhs = g_p - b @ (g_q / c)
            else:
                schur, rhs = a, g_p
            chol = np.linalg.cholesky(schur)
            dp = np.linalg.solve(chol.T, np.linalg.solve(chol, rhs))
            step = dp if not self.g else np.concatenate([dp, (g_q - b.T @ dp) / c])
            if np.max(np.abs(step)) < tol:
                break
            scale = 1.0
            while True:
                candidate = theta + scale * step
                new_value, new_eta = self._objective(candidate, so, sg)
                if new_value >= value - 1e-12 * max(1.0, abs(value)) or scale < 1e-8:
                    break
                scale /= 2
            theta, value, eta = candidate, new_value, new_eta
        else:
            raise AnalysisError("Newton iterations for the random-effect mode did not converge")
        # Random effects only (b0 excluded): |H_vv| = prod(c) * |S_vv|, S_vv the official block of the Schur
        # complement of the game block (a[1:, 1:] - b[1:] diag(1/c) b[1:]').
        random_chol = np.linalg.cholesky(schur[1:, 1:])
        logdet = 2 * np.log(np.diag(random_chol)).sum() + (np.log(c).sum() if self.g else 0.0)
        self.state = theta
        self.evaluations += 1
        return {"theta": theta, "loglik": value - 0.5 * logdet, "random_cholesky": random_chol}

    def loglik(self, log_so: float, log_sg: float) -> float:
        return self.mode(float(np.exp(log_so)), float(np.exp(log_sg)) if self.g else 0.0)["loglik"]


def _fit_laplace(y, offset, z_off, z_game) -> dict:
    """Nelder-Mead over (log s_o, log s_g) within ``REF_LOG_SD_BOUNDS``; 95% profile-likelihood interval for s_o
    (chi-square(1) ``REF_PROFILE_CHI2``; lower end 0 when s_o -> 0 lies inside, upper end unbounded (None) when it
    reaches the bound)."""
    from scipy.optimize import brentq, minimize, minimize_scalar

    model = _Laplace(y, offset, z_off, z_game)
    lo, hi = REF_LOG_SD_BOUNDS
    if model.g:
        start = np.array([np.log(0.05), np.log(0.1)])
        res = minimize(lambda x: -model.loglik(x[0], x[1]), start, method="Nelder-Mead",
                       bounds=[(lo, hi), (lo, hi)], options={"xatol": 1e-4, "fatol": 1e-8, "maxiter": 400})
        best, ll_max, converged = res.x, -float(res.fun), bool(res.success)
    else:
        res = minimize_scalar(lambda x: -model.loglik(x, 0.0), bounds=(lo, hi), method="bounded",
                              options={"xatol": 1e-5})
        best, ll_max, converged = np.array([res.x, -np.inf]), -float(res.fun), bool(res.success)

    def profile(log_so):
        if not model.g:
            return model.loglik(log_so, 0.0)
        inner = minimize_scalar(lambda x: -model.loglik(log_so, x), bounds=(lo, hi), method="bounded",
                                options={"xatol": 1e-4})
        return -float(inner.fun)

    def excess(log_so):
        return 2 * (ll_max - profile(log_so)) - REF_PROFILE_CHI2

    lower = 0.0 if excess(lo) < 0 else float(np.exp(brentq(excess, lo, best[0], xtol=1e-4)))
    upper = None if excess(hi) < 0 else float(np.exp(brentq(excess, best[0], hi, xtol=1e-4)))  # None: unbounded
    so, sg = float(np.exp(best[0])), (float(np.exp(best[1])) if model.g else 0.0)
    final = model.mode(so, sg)
    k = model.k
    inverse = np.linalg.inv(final["random_cholesky"])
    cond_var = np.sum(inverse ** 2, axis=0)   # diag of (L L')^-1 = diag of S_vv^-1 (official block, b0 fixed)
    if cond_var.shape != (k,):
        raise AnalysisError("conditional variances do not match the official count")
    return {"so": so, "sg": sg, "loglik": float(final["loglik"]), "converged": converged,
            "sd_interval_95": [lower, upper], "so_at_lower_bound": bool(best[0] <= lo + 1e-3),
            "sg_at_lower_bound": bool(model.g and best[1] <= lo + 1e-3),
            "intercept": float(final["theta"][0]), "official_mean": so * final["theta"][1:1 + k],
            "official_sd": so * np.sqrt(cond_var), "evaluations": model.evaluations}


def vb_cross_check(y, offset, z_off) -> dict:
    """J(i) cross-check only: statsmodels ``BinomialBayesMixedGLM.fit_vb`` with the offset added to its linear
    predictor (a subclass overrides ``_lp_stats``; the class has no offset argument), official intercepts only, priors
    ``REF_VB_PRIORS`` (vcp_p 2, fe_p 2), an intercept as the only fixed effect. Deterministic start: posterior means
    0, posterior SDs exp(-0.5). The mean-field fit is not the primary estimate."""
    from statsmodels.genmod.bayes_mixed_glm import BinomialBayesMixedGLM

    class _OffsetBinomialBayesMixedGLM(BinomialBayesMixedGLM):
        def _lp_stats(self, fep_mean, fep_sd, vc_mean, vc_sd):
            tm, tv = super()._lp_stats(fep_mean, fep_sd, vc_mean, vc_sd)
            return tm + self._offset, tv

    y = np.asarray(y, dtype=float)
    exog = np.ones((len(y), 1))
    model = _OffsetBinomialBayesMixedGLM(y, exog, sparse.csr_matrix(z_off), np.zeros(z_off.shape[1], dtype=np.int64),
                                         vcp_p=REF_VB_PRIORS["vcp_p"], fe_p=REF_VB_PRIORS["fe_p"],
                                         fep_names=["intercept"], vcp_names=["official"])
    model._offset = np.asarray(offset, dtype=float)
    n_params = 1 + 1 + z_off.shape[1]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = model.fit_vb(mean=np.zeros(n_params), sd=np.full(n_params, np.exp(-0.5)))
    m, s_ = float(np.ravel(result.vcp_mean)[0]), float(np.ravel(result.vcp_sd)[0])
    return {"method": "statsmodels BinomialBayesMixedGLM.fit_vb (offset in the linear predictor; official "
                      "intercepts only)", "priors": REF_VB_PRIORS, "official_log_sd_mean": m,
            "official_log_sd_sd": s_, "official_sd": float(np.exp(m)), "official_variance": float(np.exp(2 * m)),
            "intercept": float(np.ravel(result.fe_mean)[0]),
            "converged": not any("converge" in str(w.message).lower() for w in caught),
            "warnings": sorted({str(w.message)[:200] for w in caught}),
            "note": "cross-check only: the mean-field fit lets a game component absorb the officials' variance"}


def official_effects(season, frame: pd.DataFrame, y, p_offset, crews: Mapping, *, top: int = REF_TOP,
                     cross_check: bool = True) -> dict:
    """[J-i, J-ii] Official variance component, the officials' share of between-game variance and per-official
    conditional modes (empirical Bayes shrinkage).

    logit P(y = 1) = logit(p_offset) + b0 + sum of the game's three official effects + a game effect, u_o ~ N(0,
    s_o^2), v_g ~ N(0, s_g^2), fitted by Laplace-approximate maximum likelihood with the offset entered exactly
    (``_fit_laplace``). ``crews`` are the metadata crews of the owner's crew rule ({game_id: 'id|id|id'}); games with
    an unknown crew are excluded and counted. Share = 3 s_o^2 / (3 s_o^2 + s_g^2) (point estimate; the flags say
    whether either SD sits at its lower bound). ``cross_check``: ``vb_cross_check`` on the same rows.
    """
    labels = guard(season, frame)
    y = np.asarray(y, dtype=float)
    offset = _logit(p_offset)
    _rows(len(frame), y, offset)
    games = frame["game_id"].astype(str).to_numpy()
    design = official_design(games, crews)
    rows = design["rows"]
    base = {"seasons": list(labels), "method": "Laplace-approximate maximum likelihood (lme4 glmer style)",
            "crews": "metadata crews (owner's crew rule); unknown crews excluded and counted",
            "rows": int(len(rows)), "games": len(design["games"]), "officials": len(design["officials"]),
            "excluded_rows_unknown_crew": design["excluded_rows"],
            "excluded_games_unknown_crew": design["excluded_games"]}
    if not len(rows) or len(design["officials"]) < 2:
        return {**base, "available": False, "reason": "no games with a known crew"}
    y, offset = y[rows], offset[rows]
    started = time.perf_counter()
    fit = _fit_laplace(y, offset, design["z_officials"], design["z_games"])
    between = REF_CREW_SIZE * fit["so"] ** 2 + fit["sg"] ** 2
    result = {**base, "available": True, "converged": fit["converged"],
              "components": {"official": {"sd": fit["so"], "variance": fit["so"] ** 2,
                                          "sd_interval_95": fit["sd_interval_95"],
                                          "variance_interval_95": [fit["sd_interval_95"][0] ** 2,
                                                                   None if fit["sd_interval_95"][1] is None
                                                                   else fit["sd_interval_95"][1] ** 2],
                                          "at_lower_bound": fit["so_at_lower_bound"]},
                             "game": {"sd": fit["sg"], "variance": fit["sg"] ** 2,
                                      "at_lower_bound": fit["sg_at_lower_bound"]}},
              "official_share_of_between_game_variance": float(REF_CREW_SIZE * fit["so"] ** 2 / between)
              if between > 0 else None,
              "share_note": "point estimate 3 s_o^2 / (3 s_o^2 + s_g^2); when s_g is at its lower bound (1e-4) the "
                            "share is near 1 by construction (flag game.at_lower_bound)",
              "intercept": fit["intercept"], "loglik": fit["loglik"], "evaluations": fit["evaluations"]}
    table = pd.DataFrame({"official_id": design["officials"],
                          "games": [design["official_games"][o] for o in design["officials"]],
                          "rows": np.asarray(design["z_officials"].sum(axis=0)).ravel().astype(int),
                          "effect_mode": fit["official_mean"], "effect_sd": fit["official_sd"]})
    ordered = table.sort_values(["effect_mode", "official_id"], kind="mergesort")
    result.update(top=_records(ordered.iloc[::-1].head(top)), bottom=_records(ordered.head(top)),
                  table=_records(table))
    if cross_check:
        try:
            result["vb_cross_check"] = vb_cross_check(y, offset, design["z_officials"])
        except Exception as exc:  # a cross-check failure is recorded, never fatal
            result["vb_cross_check"] = {"failed": f"{type(exc).__name__}: {exc}"}
    result["seconds"] = round(time.perf_counter() - started, 3)
    return result


# =================================================================================================================
# [K] crowd and home effects
# =================================================================================================================

def drop_rare_terms(exog: pd.DataFrame, games, parents: Mapping | None = None,
                    minimum: int = MIN_BINARY_GAMES) -> tuple[pd.DataFrame, list[dict]]:
    """[K, L] Drop a constant term, or a binary term whose less frequent value occurs in fewer than ``minimum`` games
    of the fit set, before fitting; a term whose parent was dropped goes with it (``parents``: {term: (parent
    terms)}). Returns the kept columns and the dropped terms with their counts."""
    games = np.asarray(games).astype(str)
    parents = dict(parents or {})
    dropped = []
    for column in [c for c in exog.columns if c != "const"]:
        values = exog[column].to_numpy(dtype=float)
        distinct = np.unique(values[~np.isnan(values)])
        if len(distinct) <= 1:
            dropped.append({"term": column, "reason": "constant", "values": [float(v) for v in distinct]})
            continue
        if set(distinct) <= {0.0, 1.0}:
            ones, zeros = len(set(games[values == 1])), len(set(games[values == 0]))
            if min(ones, zeros) < minimum:
                dropped.append({"term": column, "reason": f"binary value in fewer than {minimum} games",
                                "games_with_1": ones, "games_with_0": zeros})
    gone = {d["term"] for d in dropped}
    for column, needs in parents.items():
        if column in exog.columns and column not in gone and set(needs) & gone:
            dropped.append({"term": column, "reason": f"its parent term(s) {sorted(set(needs) & gone)} were dropped"})
            gone.add(column)
    return exog[[c for c in exog.columns if c not in gone]], dropped


def _glm_cluster(y, exog: pd.DataFrame, groups, offset=None, parents: Mapping | None = None) -> dict:
    import statsmodels.api as sm

    exog, dropped = drop_rare_terms(exog, groups, parents)
    codes = pd.factorize(pd.Series(groups).astype(str))[0]
    model = sm.GLM(np.asarray(y, dtype=float), exog.astype(float), family=sm.families.Binomial(), offset=offset)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fit = model.fit(cov_type="cluster", cov_kwds={"groups": codes})
    ci = fit.conf_int(0.05)
    rows = [{"term": term, "coef": float(fit.params[term]), "se": float(fit.bse[term]),
             "z": float(fit.tvalues[term]), "p_value": float(fit.pvalues[term]),
             "lower_95": float(ci.loc[term, 0]), "upper_95": float(ci.loc[term, 1])} for term in exog.columns]
    return {"table": rows, "dropped_terms": dropped, "rows": int(len(y)),
            "clusters": int(codes.max() + 1) if len(codes) else 0, "converged": bool(fit.converged),
            "warnings": sorted({str(w.message)[:200] for w in caught})}


def _context(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({c: frame[c].to_numpy(dtype=float) for c in CROWD_CONTEXT}, index=frame.index)


def crowd_l2m_model(season, frame: pd.DataFrame, y, crowd: pd.DataFrame) -> dict:
    """[K] L2M attendance subset (games with a Last Two Minute report, i.e. close finishes, and recorded
    attendance; a selected subset, stated plainly; attendance never imputed: a recorded 0 or NA is missing).

    statsmodels GLM (unpenalized, cluster-robust by game) of y on defense_home (= 1 - offense_home), attendance =
    log1p(attendance) centred at its mean over the fit's rows, and defense_home x attendance, with the Stage 5
    context minus home and teams (``CROWD_CONTEXT``); rows with a missing context value are dropped and counted;
    constant and rare binary terms are dropped with their interactions (``drop_rare_terms``). No empty-arena term. A
    fit set with no rows is reported as missing, not fitted.
    """
    labels = guard(season, frame, crowd)
    y = np.asarray(y, dtype=float)
    _rows(len(frame), y)
    info = crowd[["game_id", "attendance", "l2m_subset"]].copy()
    info["game_id"] = info["game_id"].astype(str)
    if info["game_id"].duplicated().any():
        raise AnalysisError("crowd table has duplicate games")
    merged = frame[["game_id"]].astype({"game_id": str}).merge(info, on="game_id", how="left", validate="m:1")
    attendance = pd.to_numeric(merged["attendance"], errors="coerce").to_numpy(dtype=float)
    attendance = np.where(attendance > 0, attendance, np.nan)            # a recorded 0 or NA is missing
    in_subset = (pd.to_numeric(merged["l2m_subset"], errors="coerce") == 1).to_numpy() & ~np.isnan(attendance)
    data = _context(frame)
    data.insert(0, "defense_home", 1.0 - frame["offense_home"].to_numpy(dtype=float))
    complete = in_subset & data.notna().all(axis=1).to_numpy()
    base = {"seasons": list(labels), "selection": "games with an L2M report (close finishes) and recorded "
            "attendance; a selected subset, not representative of all games", "rows_in_subset": int(in_subset.sum()),
            "rows_excluded_missing_covariate": int((in_subset & ~complete).sum()),
            "game_types": sorted(set(frame["game_type"].astype(str).to_numpy()[complete])),
            "empty_arena_term": "none: a recorded 0 or NA attendance does not say whether fans were present"}
    if not complete.any():
        return {**base, "available": False, "games": 0, "reason": "no L2M attendance rows in this fit set (missing, "
                                                                   "not fitted)"}
    log_attendance = np.log1p(attendance[complete])
    centre = float(log_attendance.mean())
    exog = data[complete].copy()
    exog.insert(1, "attendance", log_attendance - centre)
    exog.insert(2, "defense_home:attendance", exog["defense_home"] * exog["attendance"])
    exog = exog[[*CROWD_TERMS, *CROWD_CONTEXT]]
    exog.insert(0, "const", 1.0)
    games = frame["game_id"].astype(str).to_numpy()[complete]
    fit = _glm_cluster(y[complete], exog, games, parents={"defense_home:attendance": ("defense_home", "attendance")})
    return {**base, "available": True, "games": int(len(set(games))), "attendance_centre_log1p": centre, **fit}


def home_effect_by_season(season, frame: pd.DataFrame, y, *, pooled_seasons=None,
                          empty_season: str = EMPTY_ARENA_SEASON) -> dict:
    """[K] All selected possessions: per season, y ~ defense_home + the context (cluster-robust by game); the
    empty-arena question only through the pooled training model with season fixed effects and defense_home x
    1{season == 2020-21}."""
    labels = guard(season, frame)
    y = np.asarray(y, dtype=float)
    _rows(len(frame), y)
    data = _context(frame)
    data.insert(0, "defense_home", 1.0 - frame["offense_home"].to_numpy(dtype=float))
    complete = data.notna().all(axis=1).to_numpy()
    seasons = frame["season"].astype(str).to_numpy()
    games = frame["game_id"].astype(str).to_numpy()
    per_season = []
    for label in sorted(set(seasons)):
        mask = complete & (seasons == label)
        exog = data[mask].copy()
        exog.insert(0, "const", 1.0)
        fit = _glm_cluster(y[mask], exog, games[mask])
        home = next((r for r in fit["table"] if r["term"] == "defense_home"), None)
        per_season.append({"season": label, "rows": fit["rows"], "games": fit["clusters"], "defense_home": home,
                           "dropped_terms": fit["dropped_terms"]})
    pooled = None
    pool = sorted(set(pooled_seasons or set(seasons)) & set(seasons))
    if empty_season in pool and len(pool) > 1:
        mask = complete & np.isin(seasons, pool)
        exog = data[mask].copy()
        exog["defense_home_x_season_2020_21"] = exog["defense_home"] * (seasons[mask] == empty_season)
        for label in pool[1:]:
            exog[f"season_{label}"] = (seasons[mask] == label).astype(float)
        exog.insert(0, "const", 1.0)
        fit = _glm_cluster(y[mask], exog, games[mask], parents={"defense_home_x_season_2020_21": ("defense_home",)})
        pooled = {"seasons": pool, "rows": fit["rows"], "games": fit["clusters"], "dropped_terms": fit["dropped_terms"],
                  "terms": [r for r in fit["table"] if r["term"] in ("defense_home", "defense_home_x_season_2020_21")]}
    return {"seasons": list(labels), "empty_arena_season": empty_season,
            "rows_excluded_missing_covariate": int((~complete).sum()), "per_season": per_season, "pooled": pooled}


# =================================================================================================================
# [L] evening out / history
# =================================================================================================================

def outcome_lags(season, frame: pd.DataFrame, y, lags: int = HISTORY_LAGS) -> pd.DataFrame:
    """Outcome of the j-th previous possession of the same game (j = 1..lags), matched on
    ``(game_id, possession_number - j)``; missing where that possession is not among the rows. Where the frame
    carries the Stage 2 ``lag_j`` columns they must agree with these lags wherever both are known (fail closed)."""
    guard(season, frame)
    keys = pd.DataFrame({"game_id": frame["game_id"].astype(str).to_numpy(),
                         "possession_number": pd.to_numeric(frame["possession_number"]).to_numpy(np.int64),
                         "y": np.asarray(y, float)})
    if keys.duplicated(["game_id", "possession_number"]).any():
        raise AnalysisError("duplicate (game_id, possession_number) keys")
    lookup = keys.set_index(["game_id", "possession_number"])["y"]
    out = pd.DataFrame(index=np.arange(len(frame)))
    for j in range(1, lags + 1):
        index = pd.MultiIndex.from_arrays([keys["game_id"], keys["possession_number"] - j])
        out[f"lag_{j}"] = lookup.reindex(index).to_numpy(dtype=float)
    for j in range(1, lags + 1):
        col = f"lag_{j}"
        if col not in frame.columns:
            continue
        given = pd.to_numeric(frame[col], errors="coerce").to_numpy(dtype=float)
        derived = out[col].to_numpy()
        both = ~np.isnan(given) & ~np.isnan(derived)
        if np.any(given[both] != derived[both]):
            raise AnalysisError(f"{col} disagrees with the lag rebuilt from the targets")
    return out


def _newton_logistic(X: np.ndarray, y: np.ndarray, offset: np.ndarray, weights=None, start=None) -> dict:
    """Maximum likelihood logistic regression with an offset and frequency weights (Newton-Raphson from ``start``);
    converged when every step is below ``NEWTON_TOL``."""
    w = np.ones(len(y)) if weights is None else np.asarray(weights, dtype=float)
    beta = np.zeros(X.shape[1]) if start is None else np.asarray(start, dtype=float).copy()
    for iteration in range(1, NEWTON_MAXITER + 1):
        mu = special.expit(offset + X @ beta)
        gradient = X.T @ (w * (y - mu))
        hessian = X.T @ (X * (w * mu * (1 - mu))[:, None])
        try:
            step = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError:
            return {"beta": beta, "converged": False, "iterations": iteration}
        beta = beta + step
        if not np.isfinite(beta).all():
            return {"beta": beta, "converged": False, "iterations": iteration}
        if np.max(np.abs(step)) < NEWTON_TOL:
            return {"beta": beta, "converged": True, "iterations": iteration}
    return {"beta": beta, "converged": False, "iterations": NEWTON_MAXITER}


def history_models(season, frame: pd.DataFrame, y, p_offset, *, k: int | None = None, lags: int = HISTORY_LAGS,
                   bootstrap: int = HISTORY_BOOTSTRAP) -> dict:
    """[L] Two offset logistic regressions (offset = logit of the main model refit without game_flow):

    (a) ``stage5_comparable``: y ~ foul_differential + recent_foul; (b) ``lags``: y ~ foul_differential +
    lag_1..lag_10, without recent_foul. Separate because on rows with every lag observed recent_foul = lag_1 + lag_2 -
    lag_1 * lag_2 (foul_state's Stage 5 rule). Both use the same rows (every lag observed and known covariates; the
    rest excluded and counted), the same offset and the same whole-game bootstrap draws (``bootstrap`` refits,
    multiplicities as frequency weights, ``stream("history_bootstrap", k)``); game-clustered SEs reported too;
    constant and rare binary terms dropped as in K. Each Stage 2 lag is checked against lags rebuilt from the targets.
    """
    labels = guard(season, frame)
    k = season_index(labels) if k is None else int(k)
    y = np.asarray(y, dtype=float)
    offset = _logit(p_offset)
    _rows(len(frame), y, offset)
    columns = ("foul_differential", "recent_foul", *(f"lag_{j}" for j in range(1, lags + 1)))
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise AnalysisError(f"frame lacks the history terms {missing}")
    outcome_lags(labels, frame, y, lags)   # fail closed unless every Stage 2 lag agrees with the targets
    data = pd.DataFrame({c: pd.to_numeric(frame[c], errors="coerce").to_numpy(dtype=float) for c in columns})
    complete = data.notna().all(axis=1).to_numpy()
    data, yc, oc = data[complete].reset_index(drop=True), y[complete], offset[complete]
    games = frame["game_id"].astype(str).to_numpy()[complete]
    implied = data["lag_1"] + data["lag_2"] - data["lag_1"] * data["lag_2"]
    identity = bool(np.allclose(data["recent_foul"].to_numpy(), implied.to_numpy()))
    unique, codes = foul_eval.game_index(games)
    stream = foul_eval.stream_index("history_bootstrap", k)
    multiplicities = (foul_eval.bootstrap_weights(len(unique), stream, resamples=bootstrap, seed=SEED) if bootstrap
                      else np.empty((0, len(unique))))
    out = {}
    for name, terms in HISTORY_MODELS.items():
        exog = data[list(terms)].copy()
        exog.insert(0, "const", 1.0)
        fit = _glm_cluster(yc, exog, games, offset=oc)
        kept = [r["term"] for r in fit["table"]]
        x = exog[kept].to_numpy(dtype=float)
        start = np.array([r["coef"] for r in fit["table"]])
        draws, failed = [], 0
        for row in multiplicities:
            refit = _newton_logistic(x, yc, oc, weights=row[codes], start=start)
            if refit["converged"]:
                draws.append(refit["beta"])
            else:  # a degenerate resample (e.g. separation) is counted, never imputed
                failed += 1
        draws = np.asarray(draws) if draws else np.empty((0, len(kept)))
        for j, row in enumerate(fit["table"]):
            if len(draws):
                row["bootstrap_lower_95"], row["bootstrap_upper_95"] = (float(v) for v in
                                                                        np.quantile(draws[:, j], [0.025, 0.975]))
        out[name] = {"terms": list(terms), "rows": fit["rows"], "games": fit["clusters"],
                     "bootstrap": {"resamples": bootstrap, "converged": int(len(draws)), "failed": failed},
                     "dropped_terms": fit["dropped_terms"], "converged": fit["converged"], "table": fit["table"]}
    return {"seasons": list(labels), "k": k, "lags": lags, "rows": int(complete.sum()), "games": len(unique),
            "rows_excluded_missing_lag_or_covariate": int((~complete).sum()),
            "offset": "logit(main model refit without game_flow)", "recent_foul_equals_lag1_or_lag2": identity,
            "bootstrap_rng": f"default_rng({[SEED, *stream]}).integers (the same draws for both models)",
            "models": out}


# =================================================================================================================
# [M] learning curve
# =================================================================================================================

def _power_law(n, a, b, c):
    return a - b * np.power(n, -c)


def _fit_power_law(n, skill) -> dict:
    """``scipy.optimize.curve_fit`` of skill(n) = a - b n^(-c) on per-fraction means, ``n`` already scaled by max(n);
    bounds b >= 0, c in ``LC_C_BOUNDS``, a free. Start: a0 = the skill at the largest size, b0 = (a0 - skill at the
    smallest size) * n_min^0.5 (at least 1e-6), c0 = 0.5."""
    n, skill = np.asarray(n, dtype=float), np.asarray(skill, dtype=float)
    if len(n) < 4 or len(np.unique(n)) < 3:
        raise AnalysisError("at least four fractions with three distinct training sizes are required")
    order = np.argsort(n)
    a0 = float(skill[order[-1]])
    b0 = max(1e-6, (a0 - float(skill[order[0]])) * float(n[order[0]]) ** 0.5)
    bounds = ((-np.inf, 0.0, LC_C_BOUNDS[0]), (np.inf, np.inf, LC_C_BOUNDS[1]))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        params, _ = optimize.curve_fit(_power_law, n, skill, p0=(a0, b0, 0.5), bounds=bounds, maxfev=20_000)
    a, b, c = (float(v) for v in params)
    return {"a": a, "b": b, "c": c, "c_at_bound": bool(c >= LC_C_BOUNDS[1] * (1 - 1e-6)
                                                      or c <= LC_C_BOUNDS[0] * 1.01),
            "rmse": float(np.sqrt(np.mean((_power_law(n, *params) - skill) ** 2)))}


def _fraction_means(frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    grouped = frame.groupby("fraction", sort=True)
    return grouped["n"].mean().to_numpy(dtype=float), grouped["skill"].mean().to_numpy(dtype=float)


def learning_curve(season, points: pd.DataFrame, *, k: int | None = None, label: str = "test season",
                   multiples=LC_EXTRAPOLATE, bootstrap: int = LC_BOOTSTRAP) -> dict:
    """[M] Fit skill(n) = a - b n^(-c) to the per-fraction mean skill (n = training possessions, mean over a
    fraction's seeds, scaled by max(n)); extrapolate to ``multiples`` x the full training size (the mean size at the
    largest fraction). Bootstrap: within each fraction the seeds are resampled with replacement
    (``stream("learning_curve_fit_bootstrap", k)``) and the curve refitted; failed fits counted. These intervals show
    training-subset variability only (the evaluation rows are fixed); descriptive.
    """
    labels = guard(season, points) if "season" in points.columns else guard(season)
    k = season_index(labels) if k is None else int(k)
    frame = points[["n", "fraction", "seed", "skill"]].astype(float).sort_values(["fraction", "seed"])
    n_mean, skill_mean = _fraction_means(frame)
    n_max = float(n_mean.max())
    fit = _fit_power_law(n_mean / n_max, skill_mean)
    full = float(n_mean[-1])
    targets = [m * full / n_max for m in multiples]
    fit["extrapolation"] = {f"{m:g}x": float(_power_law(t, fit["a"], fit["b"], fit["c"]))
                            for m, t in zip(multiples, targets)}
    fit["n_scale"] = n_max
    by_fraction = [g for _, g in frame.groupby("fraction", sort=True)]
    rng = _rng("learning_curve_fit_bootstrap", k)
    draws, failed = [], 0
    for _ in range(bootstrap):
        sample = pd.concat([g.iloc[rng.integers(len(g), size=len(g))] for g in by_fraction])
        n_b, s_b = _fraction_means(sample)
        try:
            f = _fit_power_law(n_b / n_max, s_b)
        except (AnalysisError, RuntimeError, ValueError):
            failed += 1
            continue
        draws.append([f["a"], f["c"], *(_power_law(t, f["a"], f["b"], f["c"]) for t in targets)])
    intervals = {}
    if draws:
        draws = np.asarray(draws)
        names = ["a", "c", *(f"extrapolation_{m:g}x" for m in multiples)]
        for j, name in enumerate(names):
            intervals[name] = [float(v) for v in np.quantile(draws[:, j], [0.025, 0.975])]
    return {"seasons": list(labels), "k": k, "label": label, "points": _records(frame),
            "fraction_means": [{"n": float(a), "skill": float(b)} for a, b in zip(n_mean, skill_mean)],
            "n_unit": "training possessions", "fit": fit,
            "bootstrap": {"resamples": bootstrap, "converged": int(len(draws)), "failed": failed,
                          "rng": f"default_rng({foul_spec.stream('learning_curve_fit_bootstrap', k)})",
                          "intervals_95": intervals,
                          "interval_label": "training-subset variability only (evaluation rows fixed)"},
            "note": "descriptive extrapolation; not a prediction of future skill; at fraction 1.0 every seed draws "
                    "the same games"}


# =================================================================================================================
# CLI: synthetic timing at development size (no outcome is read)
# =================================================================================================================

def synthetic_officials(games: int = BENCH_GAMES, possessions: int = BENCH_POSSESSIONS,
                        officials: int = BENCH_OFFICIALS, official_sd: float = 0.15, game_sd: float = 0.1,
                        seed: int = BENCH_SEED) -> dict:
    """Synthetic possessions with planted official and game effects (for timing and tests only)."""
    rng = np.random.default_rng(seed)
    effects = rng.normal(0, official_sd, officials)
    crews = {}
    game_ids = ["S" + format(g, "07d") for g in range(games)]
    for gid in game_ids:
        crews[gid] = "|".join(str(1000 + o) for o in sorted(rng.choice(officials, size=REF_CREW_SIZE, replace=False)))
    rows = np.repeat(np.arange(games), possessions)
    offset_p = np.clip(rng.beta(2, 9, len(rows)), 0.01, 0.9)
    crew_sum = np.array([sum(effects[int(o) - 1000] for o in crews[g].split("|")) for g in game_ids])
    eta = _logit(offset_p) + crew_sum[rows] + rng.normal(0, game_sd, games)[rows]
    y = (rng.random(len(rows)) < special.expit(eta)).astype(float)
    frame = pd.DataFrame({"game_id": np.asarray(game_ids, dtype=object)[rows], "season": "2020-21",
                          "possession_number": np.tile(np.arange(1, possessions + 1), games)})
    return {"frame": frame, "y": y, "p_offset": offset_p, "crews": crews,
            "effects": {str(1000 + o): float(e) for o, e in enumerate(effects)}}


def synthetic_players(games: int = BENCH_GAMES, possessions: int = BENCH_POSSESSIONS, players_per_team: int = 13,
                      teams: int = 30, effect_sd: float = 0.15, seed: int = BENCH_SEED) -> dict:
    """Synthetic lineups with planted defender and offensive-player effects (for timing and tests only)."""
    rng = np.random.default_rng(seed + 1)
    roster = {t: np.arange(t * 100 + 1, t * 100 + 1 + players_per_team) for t in range(teams)}
    def_eff = {int(p): rng.normal(0, effect_sd) for r in roster.values() for p in r}
    off_eff = {int(p): rng.normal(0, effect_sd) for r in roster.values() for p in r}
    rows = []
    for g in range(games):
        home, away = rng.choice(teams, size=2, replace=False)
        for j in range(possessions):
            offense, defense = (home, away) if j % 2 == 0 else (away, home)
            weights = np.linspace(2.0, 0.3, players_per_team)
            off_p = rng.choice(roster[offense], size=5, replace=False, p=weights / weights.sum())
            def_p = rng.choice(roster[defense], size=5, replace=False, p=weights / weights.sum())
            rows.append((f"P{g:07d}", j + 1, *def_p, *off_p))
    cols = ["game_id", "possession_number", *(f"def_player_{i}" for i in range(1, 6)),
            *(f"off_player_{i}" for i in range(1, 6))]
    lineups = pd.DataFrame(rows, columns=cols)
    for c in cols[2:]:
        lineups[c] = lineups[c].astype("Int64")
    lineups.insert(2, "season", "2020-21")
    offset_p = np.clip(rng.beta(2, 9, len(lineups)), 0.01, 0.9)
    shift = sum(lineups[f"def_player_{i}"].map(def_eff).to_numpy(float) for i in range(1, 6))
    shift += sum(lineups[f"off_player_{i}"].map(off_eff).to_numpy(float) for i in range(1, 6))
    y = (rng.random(len(lineups)) < special.expit(_logit(offset_p) + shift)).astype(float)
    return {"lineups": lineups, "y": y, "p_offset": offset_p, "def_effects": def_eff, "off_effects": off_eff}


def _bench(args) -> dict:
    out = {"version": VERSION, "synthetic": True, "note": "synthetic data only; no outcome is read"}
    for official_sd in (BENCH_OFFICIAL_SD_SMALL, BENCH_OFFICIAL_SD_LARGE):
        data = synthetic_officials(games=args.games, possessions=args.possessions, official_sd=official_sd,
                                   game_sd=BENCH_GAME_SD)
        realized = float(np.std(list(data["effects"].values())))
        started = time.perf_counter()
        result = official_effects("2020-21", data["frame"], data["y"], data["p_offset"], data["crews"])
        out[f"official_effects_planted_sd_{official_sd:g}"] = {
            "rows": result["rows"], "games": result["games"], "officials": result["officials"],
            "seconds": round(time.perf_counter() - started, 2), "converged": result["converged"],
            "planted_official_sd": official_sd, "realized_official_sd": realized, "planted_game_sd": BENCH_GAME_SD,
            "components": result["components"], "share": result["official_share_of_between_game_variance"],
            "vb_cross_check": result.get("vb_cross_check")}
    if args.players:
        data = synthetic_players(games=args.games, possessions=args.possessions)
        started = time.perf_counter()
        result = player_effects("2020-21", data["lineups"], data["y"], data["p_offset"],
                                bootstrap=args.player_bootstrap)
        out["player_effects"] = {"rows": result["rows"], "players": result["players"],
                                 "lambda": result["penalty"]["lambda"], "bootstrap": args.player_bootstrap,
                                 "seconds": round(time.perf_counter() - started, 2)}
    return out


def _environment() -> dict:
    env = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__}
    for name in ("scipy", "sklearn", "statsmodels", "lightgbm", "shap"):
        try:
            module = __import__(name)
            env[name] = getattr(module, "__version__", None)
        except Exception:
            env[name] = None
    return env


def module_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    bench = sub.add_parser("bench", help="time the official and player fits on synthetic data")
    bench.add_argument("--output", type=Path, required=True, help="new directory for bench.json")
    bench.add_argument("--games", type=int, default=BENCH_GAMES)
    bench.add_argument("--possessions", type=int, default=BENCH_POSSESSIONS)
    bench.add_argument("--players", action="store_true", help="also time the player ridge fit")
    bench.add_argument("--player-bootstrap", type=int, default=PLAYER_BOOTSTRAP)
    sub.add_parser("constants", help="print every declared constant")
    args = parser.parse_args(argv)
    if args.command == "constants":
        print(json.dumps(constants(), indent=2, sort_keys=True))
        return 0
    args.output.mkdir(parents=True, exist_ok=False)
    report = {**_bench(args), "constants": constants(), "module_sha256": module_sha256(),
              "environment": _environment()}
    with (args.output / "bench.json").open("x", encoding="utf-8") as stream:
        json.dump(jsonable(report), stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    print(json.dumps(jsonable({k: v for k, v in report.items() if k.startswith(("official_effects",
                                                                                 "player_effects"))}), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
