"""Evaluation primitives for the foul-predictor study (spec ``foul-predictor-v1``; module ``foul-eval-v1``).

Implements the scoring rules of the approved bar (``research/foul_predictors_2026_12_11/PROPOSED_BAR.md``)
and the secondary metrics of the Stage 3 design (sections 5 and 6). Pure functions on arrays: this module
never reads outcomes itself except through ``foul_lock.load_targets`` in the ``evaluate`` CLI, which also
refuses the test seasons (those are scored once, by the Stage 5 runner, after the freeze).

Conventions (all declared as module constants below so the spec can hash-bind and quote them):

* Every probability is validated (finite, in [0, 1]) and clipped to ``[CLIP, 1 - CLIP]`` before any metric,
  including rank metrics, so all metrics see the same numbers.
* Log loss is the natural-log binary cross-entropy. McFadden skill = 1 - LL_model / LL_base, where LL_base is
  the log loss on the evaluated rows of a constant prediction equal to a GIVEN base rate (the pooled foul rate
  of the training rows of the model being scored).
* Whole-game paired bootstrap: games are the unique ``game_id`` values sorted ascending (``numpy.unique``).
  For season ``k`` one generator ``numpy.random.default_rng([SEED, k])`` draws a ``(RESAMPLES, n_games)``
  integer matrix with ``rng.integers(n_games, size=...)`` (row r = resample r); it is converted to game
  multiplicities. Every statistic is a ratio of resampled per-game sums, e.g. sum(D_g) / sum(n_g) for the
  mean per-possession loss difference, so possessions keep their weight. All bootstraps of one season on the
  same rows reuse the same draws (common random numbers). ``k`` follows ``foul_spec.SEASON_INDEX``: 1 for
  2024-25, 2 for 2025-26, 3 for 2026-27 and 0 for every development, tuning or training season
  (``season_key``). Other declared streams extend the entropy list: ``[SEED, k, 1000 + j]`` for subset j of
  ``foul_spec.SUBSETS`` and so on; a ``GameBootstrap`` accepts the stream tuple after ``SEED``.
* Percentile intervals use ``numpy.quantile`` (method ``QUANTILE_METHOD``) at levels ``LEVELS``. The
  bootstrap two-sided p-value is ``min(1, 2 * min(1 + #{d* <= 0}, 1 + #{d* >= 0}) / (B + 1))``
  (``BOOTSTRAP_P_VALUE``): never 0; with B = 2,000 its smallest value is 2/2,001.
* Bar (per test season): statistical = upper end of the 95% interval of mean(LL_model - LL_reference) < 0;
  practical = McFadden skill >= ``PRACTICAL_SKILL`` (unrounded). ``decide`` maps the two seasons' flags to
  useful / real but below the bar / unsupported / inconclusive exactly as approved.
* Paired ROC AUC bootstrap: for each model the game-pair matrix A[g, h] = sum over positives i in game g and
  negatives j in game h of 1[p_i > p_j] + 0.5 * 1[p_i = p_j]; a resample with multiplicities w has
  AUC(w) = w'Aw / ((w'pos)(w'neg)): the exact Mann-Whitney AUC of the resampled games (bench: 0.7 s per pair
  at 160k rows / 1,300 games, 9 s at 640k rows / 5,000 games, 2,000 resamples).
* DeLong (Sun and Xu fast algorithm) treats possessions as independent; it is a sensitivity check only.

CLI (``python -m whistle_research.foul_eval``):

* ``bench`` times the bar test, paired AUC bootstrap and DeLong on synthetic data (no outcomes read).
* ``evaluate`` scores a predictions pickle against targets loaded through ``foul_lock.load_targets`` for
  development/tuning seasons only, writing ``eval.json`` and ``receipt.json`` into a new directory.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import platform
import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import numpy as np
from scipy import stats

from whistle_research import foul_archives, foul_guard, foul_spec, plan_stage5

VERSION = "foul-eval-v1"
# Every constant below is imported from foul_spec (the hash-bound pre-registration); none is copied.
CLIP = foul_spec.CLIP
SEED = foul_spec.SEED
RESAMPLES = foul_spec.RESAMPLES
AUC_RESAMPLES = foul_spec.RESAMPLES            # the paired AUC reuses the primary draw matrix
LEVELS = tuple(foul_spec.INTERVAL_LEVELS)
PRIMARY_LEVEL = foul_spec.CONFIDENCE
QUANTILE_METHOD = foul_spec.QUANTILE_METHOD
PRACTICAL_SKILL = foul_spec.SKILL_THRESHOLD
BAR_SEASONS = len(foul_spec.TEST_SEASONS)
EQUAL_COUNT_BINS = foul_spec.RELIABILITY_BINS
ENDGAME_PERIOD = foul_spec.ENDGAME_PERIOD
ENDGAME_CLOCK_SECONDS = foul_spec.ENDGAME_SECONDS
CATEGORIES = tuple(foul_spec.DECISION_CATEGORIES)
WITHHELD = foul_spec.WITHHELD
CATEGORY_LABELS = {
    "useful": "Useful: both conditions hold in both test seasons.",
    "real_but_below_bar": ("Real but below the bar: the statistical condition holds in both seasons, but McFadden "
                           "skill is below 0.02 in at least one."),
    "unsupported": "Unsupported: the statistical condition fails in both seasons.",
    "inconclusive": "Inconclusive: any other split between seasons.",
}
AUC_CHUNK_CELLS = 4_000_000  # memory bound of the pair-matrix sweep (performance only; results are exact)
BENCH_SEED = 7
BENCH_ROWS = 160_000
BENCH_GAMES = 1_300
TARGET_KEYS = tuple(foul_spec.KEY)
SEASON_INDEX = dict(foul_spec.SEASON_INDEX)    # k of each scored season (1, 2, 3)
NON_TEST_INDEX = 0                             # k of development, tuning-fold and training seasons
# foul_spec.SUBSETS (appending keeps every earlier index; O uses 'playoffs' = 8). Subset j of a season with index
# k resamples its games with stream('subset_bootstrap', k, j) = [SEED, k, 1000 + j]; training seasons one at a
# time use stream('training_season_bootstrap', i) = [SEED, 0, 1100 + i].
SUBSETS = tuple(foul_spec.SUBSETS)
BOOTSTRAP_P_VALUE = foul_spec.BOOTSTRAP_P_VALUE
TARGETS = (foul_spec.PRIMARY_TARGET, *foul_spec.SECONDARY_TARGETS)
_SEASON = re.compile(r"^(\d{4})-(\d{2})$")


# --- validation ----------------------------------------------------------------------------------------------

def _binary(y) -> np.ndarray:
    values = np.asarray(y)
    if values.ndim != 1 or not len(values):
        raise ValueError("a nonempty 1-D outcome vector is required")
    if values.dtype == object:
        raise ValueError("outcomes must be numeric or boolean 0/1")
    values = values.astype(float)
    if not np.all((values == 0) | (values == 1)):
        raise ValueError("binary 0/1 outcomes required (missing outcomes are not allowed)")
    return values


def _probabilities(p, n: int) -> np.ndarray:
    values = np.asarray(p, dtype=float)
    if values.shape != (n,):
        raise ValueError(f"probabilities must have shape ({n},), got {values.shape}")
    if not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
        raise ValueError("finite probabilities in [0, 1] required")
    return values


def clip(p) -> np.ndarray:
    """Validate probabilities and clip them to [CLIP, 1 - CLIP]."""
    values = np.asarray(p, dtype=float)
    if values.ndim != 1:
        raise ValueError("a 1-D probability vector is required")
    return np.clip(_probabilities(values, len(values)), CLIP, 1 - CLIP)


def _pair(y, p) -> tuple[np.ndarray, np.ndarray]:
    outcomes = _binary(y)
    return outcomes, np.clip(_probabilities(p, len(outcomes)), CLIP, 1 - CLIP)


def _both_classes(y: np.ndarray) -> tuple[int, int]:
    positives = int(y.sum())
    negatives = len(y) - positives
    if not positives or not negatives:
        raise ValueError("both outcome classes are required")
    return positives, negatives


def _season_index(value) -> tuple[int, ...]:
    """A bootstrap stream: one non-negative integer (k) or a tuple of them ([k, 1000 + j], ...)."""
    items = list(value) if isinstance(value, (tuple, list)) else [value]
    if not items or any(isinstance(v, bool) or not isinstance(v, int | np.integer) or int(v) < 0 for v in items):
        raise ValueError(f"season index must be a non-negative integer or a tuple of them, got {value!r}")
    return tuple(int(v) for v in items)


def season_key(season: str) -> int:
    """Declared bootstrap season index k (``SEASON_INDEX``; 0 for development, tuning and training seasons)."""
    match = _SEASON.match(str(season))
    if not match or (int(match.group(1)) + 1) % 100 != int(match.group(2)):
        raise ValueError(f"not a season label: {season!r}")
    return SEASON_INDEX.get(str(season), NON_TEST_INDEX)


def stream_index(name: str, *indices: int) -> tuple[int, ...]:
    """The entropy after SEED of the declared stream ``name`` (``foul_spec.stream(name, *indices)[1:]``)."""
    return tuple(foul_spec.stream(name, *indices)[1:])


def primary_stream(season: str) -> tuple[int, ...]:
    """stream('primary_bootstrap', k) of a scored season (k = SEASON_INDEX; 0 for non-test seasons)."""
    return stream_index("primary_bootstrap", season_key(season))


def subset_stream(k: int, subset: str) -> tuple[int, int]:
    """Bootstrap stream of a declared subset of the season with index ``k``: stream('subset_bootstrap', k, j)."""
    if subset not in SUBSETS:
        raise ValueError(f"undeclared subset {subset!r}")
    return stream_index("subset_bootstrap", int(k), SUBSETS.index(subset))


def training_season_stream(index: int) -> tuple[int, int]:
    """Bootstrap stream of training season ``index`` alone (out-of-fold results): [SEED, 0, 1100 + i]."""
    return stream_index("training_season_bootstrap", int(index))


def tuning_stream() -> tuple[int, int]:
    """stream('tuning_bootstrap') = [SEED, 0, 9000]: every paired interval of the Stage 4 tuning-fold previews."""
    return stream_index("tuning_bootstrap")


def _level_key(level: float) -> str:
    return "interval_" + format(level * 100, "g").replace(".", "_")


# --- proper scores --------------------------------------------------------------------------------------------

def log_loss_rows(y, p) -> np.ndarray:
    """Per-row natural-log binary log loss on clipped probabilities."""
    outcomes, probs = _pair(y, p)
    return -(outcomes * np.log(probs) + (1 - outcomes) * np.log1p(-probs))


def mean_log_loss(y, p) -> float:
    return float(log_loss_rows(y, p).mean())


def _check_base_rate(base_rate) -> float:
    rate = float(base_rate)
    if not np.isfinite(rate) or not 0 < rate < 1:
        raise ValueError(f"base rate must be in (0, 1), got {base_rate!r}")
    return rate


def base_rate_log_loss_rows(y, base_rate) -> np.ndarray:
    """Per-row log loss of the constant prediction ``base_rate`` (clipped like every prediction)."""
    outcomes = _binary(y)
    rate = float(np.clip(_check_base_rate(base_rate), CLIP, 1 - CLIP))
    return -(outcomes * np.log(rate) + (1 - outcomes) * np.log1p(-rate))


def base_rate_log_loss(y, base_rate) -> float:
    """Mean log loss of a constant prediction equal to the GIVEN (pooled training) base rate."""
    return float(base_rate_log_loss_rows(y, base_rate).mean())


def pooled_base_rate(y_train) -> float:
    """Pooled foul rate of the training rows (the McFadden reference rate)."""
    rate = float(_binary(y_train).mean())
    return _check_base_rate(rate)


def mcfadden(ll_model: float, ll_base: float) -> float:
    """McFadden skill 1 - LL_model / LL_base."""
    model, base = float(ll_model), float(ll_base)
    if not np.isfinite(model) or not np.isfinite(base) or base <= 0:
        raise ValueError("finite log losses with a positive base log loss required")
    return 1.0 - model / base


def brier(y, p) -> float:
    outcomes, probs = _pair(y, p)
    return float(np.mean((probs - outcomes) ** 2))


def brier_skill(y, p, base_rate) -> float:
    """1 - Brier(model) / Brier(constant base rate)."""
    outcomes = _binary(y)
    rate = float(np.clip(_check_base_rate(base_rate), CLIP, 1 - CLIP))
    reference = float(np.mean((rate - outcomes) ** 2))
    return 1.0 - brier(outcomes, p) / reference


# --- ranking ----------------------------------------------------------------------------------------------------

def roc_auc(y, p) -> float:
    """Mann-Whitney ROC AUC with ties counted 1/2."""
    outcomes, probs = _pair(y, p)
    positives, negatives = _both_classes(outcomes)
    ranks = stats.rankdata(probs)
    return float((ranks[outcomes == 1].sum() - positives * (positives + 1) / 2) / (positives * negatives))


def _curve(y: np.ndarray, p: np.ndarray):
    """Thresholds (descending distinct values) with cumulative TP and FP when predicting p >= threshold."""
    order = np.argsort(-p, kind="mergesort")
    scores, outcomes = p[order], y[order]
    ends = np.r_[np.flatnonzero(np.diff(scores)), len(scores) - 1]
    tp = np.cumsum(outcomes)[ends]
    return scores[ends], tp, (ends + 1) - tp


def pr_auc(y, p) -> float:
    """Average precision: sum over distinct thresholds of (recall_k - recall_{k-1}) * precision_k."""
    outcomes, probs = _pair(y, p)
    positives, _ = _both_classes(outcomes)
    _, tp, fp = _curve(outcomes, probs)
    recall_steps = np.diff(np.r_[0.0, tp]) / positives
    return float(np.sum(recall_steps * tp / (tp + fp)))


def threshold_max_f1(y, p) -> dict:
    """Threshold maximizing F1 for the rule ``p >= threshold`` (use out-of-fold training predictions).

    Candidates are the distinct clipped probabilities; exact F1 ties go to the lowest threshold (the
    ``argmax`` order of ``sklearn.metrics.precision_recall_curve`` used in Stage 0).
    """
    outcomes, probs = _pair(y, p)
    positives, _ = _both_classes(outcomes)
    thresholds, tp, fp = _curve(outcomes, probs)
    f1 = 2 * tp / (tp + fp + positives)
    best = len(f1) - 1 - int(np.argmax(f1[::-1]))
    return {"threshold": float(thresholds[best]), "f1": float(f1[best]),
            "precision": float(tp[best] / (tp[best] + fp[best])), "recall": float(tp[best] / positives)}


# --- calibration and classification -----------------------------------------------------------------------------

def calibration(y, p) -> dict:
    """Calibration-in-the-large intercept and (intercept, slope) of y on logit p (``plan_stage5`` functions)."""
    outcomes, probs = _pair(y, p)
    _both_classes(outcomes)
    fit_intercept, slope = plan_stage5.calibration_slope(outcomes, probs)
    return {"intercept": plan_stage5.calibration_intercept(outcomes, probs),
            "slope": slope, "slope_fit_intercept": fit_intercept}


def _bin_record(index: int, lower, upper, y: np.ndarray, p: np.ndarray) -> dict:
    count = len(y)
    return {"bin": index, "lower": lower, "upper": upper, "count": int(count), "positives": int(y.sum()),
            "mean_predicted": float(p.mean()) if count else None,
            "observed_rate": float(y.mean()) if count else None,
            "p_min": float(p.min()) if count else None, "p_max": float(p.max()) if count else None}


def reliability_table(y, p, *, bins: int = EQUAL_COUNT_BINS) -> dict:
    """Reliability by ``bins`` equal-count bins (section 9): rows sorted by predicted probability with ties in the
    given row order (callers pass rows sorted by game_id, possession_number), split by ``numpy.array_split``;
    count, mean prediction and observed rate per bin."""
    outcomes, probs = _pair(y, p)
    if bins < 1:
        raise ValueError("bins must be positive")
    order = np.argsort(probs, kind="mergesort")
    equal = [_bin_record(i, None, None, outcomes[part], probs[part])
             for i, part in enumerate(np.array_split(order, bins))]
    return {"equal_count": equal, "equal_count_bins": bins}


def classification_report(y, p, threshold: float) -> dict:
    """Precision, recall, F1, accuracy and confusion matrix for the rule ``p >= threshold``.

    ``confusion_matrix`` is [[tn, fp], [fn, tp]] (rows: recorded 0/1; columns: predicted 0/1). Undefined
    ratios are None.
    """
    outcomes, probs = _pair(y, p)
    cut = float(threshold)
    if not np.isfinite(cut):
        raise ValueError("finite threshold required")
    predicted = probs >= cut
    actual = outcomes == 1
    tp = int(np.sum(predicted & actual))
    fp = int(np.sum(predicted & ~actual))
    fn = int(np.sum(~predicted & actual))
    tn = int(np.sum(~predicted & ~actual))

    def ratio(a, b):
        return a / b if b else None

    return {"threshold": cut, "rows": len(outcomes), "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
            "specificity": ratio(tn, tn + fp), "f1": ratio(2 * tp, 2 * tp + fp + fn),
            "accuracy": (tp + tn) / len(outcomes), "predicted_positive_rate": (tp + fp) / len(outcomes),
            "tp": tp, "fp": fp, "fn": fn, "tn": tn, "confusion_matrix": [[tn, fp], [fn, tp]]}


def endgame_mask(period, clock) -> np.ndarray:
    """End-game possessions: period >= ENDGAME_PERIOD and clock (seconds left) <= ENDGAME_CLOCK_SECONDS."""
    periods, clocks = np.asarray(period, dtype=float), np.asarray(clock, dtype=float)
    if periods.shape != clocks.shape or periods.ndim != 1:
        raise ValueError("matching 1-D period and clock vectors required")
    if not np.isfinite(periods).all() or not np.isfinite(clocks).all():
        raise ValueError("period and clock must be known for every row")
    return (periods >= ENDGAME_PERIOD) & (clocks <= ENDGAME_CLOCK_SECONDS)


def secondary_metrics(y, p, base_rate, *, threshold: float | None = None) -> dict:
    """Section 6 metrics for one model on one set of rows (reported, never pass/fail)."""
    outcomes, probs = _pair(y, p)
    prevalence = float(outcomes.mean())
    ll, ll_base = mean_log_loss(outcomes, probs), base_rate_log_loss(outcomes, base_rate)
    average_precision = pr_auc(outcomes, probs)
    record = {"rows": len(outcomes), "positives": int(outcomes.sum()), "prevalence": prevalence,
              "base_rate": float(base_rate), "log_loss": ll, "base_log_loss": ll_base,
              "mcfadden": mcfadden(ll, ll_base),
              "roc_auc": roc_auc(outcomes, probs), "pr_auc": average_precision,
              "pr_auc_lift": average_precision / prevalence, "brier": brier(outcomes, probs),
              "brier_skill": brier_skill(outcomes, probs, base_rate), "calibration": calibration(outcomes, probs),
              "reliability": reliability_table(outcomes, probs)}
    if threshold is not None:
        record["classification"] = classification_report(outcomes, probs, threshold)
    return record


# --- whole-game bootstrap -----------------------------------------------------------------------------------------

def game_index(games) -> tuple[np.ndarray, np.ndarray]:
    """Unique game ids sorted ascending and each row's code into them."""
    values = np.asarray(games)
    if values.ndim != 1 or not len(values):
        raise ValueError("a nonempty 1-D game id vector is required")
    if values.dtype.kind == "f" and not np.isfinite(values).all():
        raise ValueError("missing game ids")
    if values.dtype == object and any(v is None or v != v for v in values):
        raise ValueError("missing game ids")
    unique, codes = np.unique(values, return_inverse=True)
    return unique, codes.reshape(-1)


def bootstrap_weights(n_games: int, season_index, *, resamples: int = RESAMPLES, seed: int = SEED) -> np.ndarray:
    """Game multiplicities, shape (resamples, n_games), from ``default_rng([seed, *stream])``: one call
    ``rng.integers(n_games, size=(resamples, n_games))`` (row r = resample r)."""
    if n_games < 2:
        raise ValueError("at least two games are required for a whole-game bootstrap")
    if resamples < 1:
        raise ValueError("resamples must be positive")
    rng = np.random.default_rng([int(seed), *_season_index(season_index)])
    draws = rng.integers(n_games, size=(resamples, n_games))
    flat = (draws + (np.arange(resamples) * n_games)[:, None]).ravel()
    return np.bincount(flat, minlength=resamples * n_games).reshape(resamples, n_games).astype(float)


class GameBootstrap:
    """Whole-game resampling plan for one season's rows (reuse it for every comparison on the same rows)."""

    def __init__(self, games, season_index, *, resamples: int = RESAMPLES, seed: int = SEED):
        self.games, self.codes = game_index(games)
        self.season_index, self.seed, self.resamples = _season_index(season_index), int(seed), int(resamples)
        self.weights = bootstrap_weights(len(self.games), self.season_index, resamples=resamples, seed=seed)
        self.counts = np.bincount(self.codes, minlength=len(self.games)).astype(float)

    @property
    def rows(self) -> int:
        return len(self.codes)

    def sums(self, values) -> np.ndarray:
        data = np.asarray(values, dtype=float)
        if data.shape != (self.rows,) or not np.isfinite(data).all():
            raise ValueError(f"finite per-row values of shape ({self.rows},) required")
        return np.bincount(self.codes, weights=data, minlength=len(self.games))

    def mean_draws(self, values) -> np.ndarray:
        """Resampled possession-weighted means sum(D_g) / sum(n_g)."""
        return (self.weights @ self.sums(values)) / (self.weights @ self.counts)

    def describe(self) -> dict:
        entropy = ", ".join(str(v) for v in (self.seed, *self.season_index))
        return {"games": len(self.games), "rows": self.rows, "resamples": self.resamples, "seed": self.seed,
                "season_index": list(self.season_index),
                "rng": f"numpy.random.default_rng([{entropy}]).integers(n_games, size=(resamples, n_games))"}


def percentile_summary(draws, estimate: float, *, levels=LEVELS) -> dict:
    """Percentile intervals and the bootstrap two-sided p-value of a resampled statistic around 0."""
    values = np.asarray(draws, dtype=float)
    defined = values[np.isfinite(values)]
    if not len(defined):
        raise ValueError("no defined bootstrap resample")
    le, ge, b = int(np.sum(defined <= 0)), int(np.sum(defined >= 0)), len(defined)
    record = {"estimate": float(estimate), "share_le_0": le / b, "share_ge_0": ge / b,
              "p_value": min(1.0, 2 * min(1 + le, 1 + ge) / (b + 1)), "p_value_rule": BOOTSTRAP_P_VALUE,
              "undefined_resamples": int(len(values) - len(defined))}
    for level in levels:
        tail = (1 - level) / 2
        record[_level_key(level)] = [float(v) for v in np.quantile(defined, [tail, 1 - tail], method=QUANTILE_METHOD)]
    return record


def _plan(games, season_index, rows: int, plan: GameBootstrap | None, resamples: int, seed: int) -> GameBootstrap:
    if plan is None:
        plan = GameBootstrap(games, season_index, resamples=resamples, seed=seed)
    elif games is not None and not np.array_equal(game_index(games)[1], plan.codes):
        raise ValueError("bootstrap plan was built for different rows")
    if plan.rows != rows:
        raise ValueError("bootstrap plan and values have different row counts")
    return plan


def paired_bootstrap(diff, games, season_index: int, *, resamples: int = RESAMPLES, seed: int = SEED,
                     plan: GameBootstrap | None = None, levels=LEVELS) -> dict:
    """Whole-game percentile bootstrap of the mean of per-row paired differences (e.g. LL_a - LL_b)."""
    values = np.asarray(diff, dtype=float)
    plan = _plan(games, season_index, len(values), plan, resamples, seed)
    record = percentile_summary(plan.mean_draws(values), float(values.mean()), levels=levels)
    return {**record, **plan.describe()}


def paired_log_loss(y, p_model, p_reference, games, season_index: int, *, resamples: int = RESAMPLES,
                    seed: int = SEED, plan: GameBootstrap | None = None, levels=LEVELS) -> dict:
    """Mean per-possession log-loss difference (model - reference) with whole-game bootstrap intervals."""
    diff = log_loss_rows(y, p_model) - log_loss_rows(y, p_reference)
    return paired_bootstrap(diff, games, season_index, resamples=resamples, seed=seed, plan=plan, levels=levels)


def holm(p_values) -> np.ndarray:
    """Holm step-down adjusted p-values, in the input order."""
    values = np.asarray(p_values, dtype=float)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
        raise ValueError("a nonempty vector of p-values in [0, 1] is required")
    m = len(values)
    order = np.argsort(values, kind="mergesort")
    adjusted = np.minimum(1.0, np.maximum.accumulate((m - np.arange(m)) * values[order]))
    out = np.empty(m)
    out[order] = adjusted
    return out


# --- paired AUC ---------------------------------------------------------------------------------------------------

def _add_prefix_counts(matrix, pos_games, positions, neg_games, weight: float) -> None:
    """matrix[pos_games[k]] += weight * (per-game counts of neg_games[:positions[k]]); positions nondecreasing.

    Positives are processed in chunks of about AUC_CHUNK_CELLS / n_games rows: within a chunk the per-game
    negative counts at each position are a cumulative sum of a (chunk x games) increment table.
    """
    n_games = matrix.shape[0]
    chunk = max(1, AUC_CHUNK_CELLS // n_games)
    base, done = np.zeros(n_games), 0
    for start in range(0, len(positions), chunk):
        t, g = positions[start:start + chunk], pos_games[start:start + chunk]
        if t[0] > done:
            base += np.bincount(neg_games[done:t[0]], minlength=n_games)
        between = np.arange(t[0], t[-1])
        rows = np.searchsorted(t, between, side="right")  # first k with t_k > j: negative j counts from row k on
        increments = np.bincount(rows * n_games + neg_games[between], minlength=len(t) * n_games)
        counts = np.cumsum(increments.reshape(len(t), n_games), axis=0) + base
        base, done = counts[-1].copy(), int(t[-1])
        order = np.argsort(g, kind="stable")
        grouped = g[order]
        starts = np.r_[0, np.flatnonzero(np.diff(grouped)) + 1]
        matrix[grouped[starts]] += weight * np.add.reduceat(counts[order], starts, axis=0)


def auc_pair_matrix(y, p, codes, n_games: int) -> np.ndarray:
    """A[g, h] = sum over positives i in game g, negatives j in game h of 1[p_i > p_j] + 0.5 * 1[p_i = p_j].

    Entries are multiples of 1/2 well below 2**53, so A and every w'Aw are exact in float64.
    """
    outcomes, probs = _pair(y, p)
    codes = np.asarray(codes)
    if codes.shape != outcomes.shape or codes.min() < 0 or codes.max() >= n_games:
        raise ValueError("game codes must index 0..n_games-1 for every row")
    positive = outcomes == 1
    pos_order = np.argsort(probs[positive], kind="mergesort")
    pos_scores, pos_games = probs[positive][pos_order], codes[positive][pos_order]
    neg_order = np.argsort(probs[~positive], kind="mergesort")
    neg_scores, neg_games = probs[~positive][neg_order], codes[~positive][neg_order]
    below = np.searchsorted(neg_scores, pos_scores, side="left")
    through = np.searchsorted(neg_scores, pos_scores, side="right")
    matrix = np.zeros((n_games, n_games))
    if np.array_equal(below, through):
        _add_prefix_counts(matrix, pos_games, below, neg_games, 1.0)
    else:  # ties count 1/2: average the counts strictly below and up to and including the tied value
        _add_prefix_counts(matrix, pos_games, below, neg_games, 0.5)
        _add_prefix_counts(matrix, pos_games, through, neg_games, 0.5)
    return matrix


def paired_auc_bootstrap(y, p_model, p_reference, games, season_index: int, *, resamples: int = AUC_RESAMPLES,
                         seed: int = SEED, plan: GameBootstrap | None = None, levels=LEVELS) -> dict:
    """ROC AUC (model - reference) with a whole-game percentile bootstrap; same draws as ``paired_log_loss``."""
    outcomes = _binary(y)
    _both_classes(outcomes)
    plan = _plan(games, season_index, len(outcomes), plan, resamples, seed)
    n_games, weights = len(plan.games), plan.weights
    a_model = auc_pair_matrix(outcomes, p_model, plan.codes, n_games)
    a_reference = auc_pair_matrix(outcomes, p_reference, plan.codes, n_games)
    positives = np.bincount(plan.codes, weights=outcomes, minlength=n_games)
    negatives = plan.counts - positives
    pairs = (weights @ positives) * (weights @ negatives)
    with np.errstate(invalid="ignore", divide="ignore"):
        model = np.einsum("rg,rg->r", weights @ a_model, weights) / pairs
        reference = np.einsum("rg,rg->r", weights @ a_reference, weights) / pairs
    full_pairs = positives.sum() * negatives.sum()
    auc_model, auc_reference = a_model.sum() / full_pairs, a_reference.sum() / full_pairs
    record = percentile_summary(model - reference, auc_model - auc_reference, levels=levels)
    record.update({"auc_model": float(auc_model), "auc_reference": float(auc_reference),
                   "auc_model_interval_95": [float(v) for v in np.nanquantile(model, [0.025, 0.975])],
                   "auc_reference_interval_95": [float(v) for v in np.nanquantile(reference, [0.025, 0.975])]})
    return {**record, **plan.describe()}


def delong_test(y, p_model, p_reference) -> dict:
    """DeLong test of correlated ROC AUCs (possessions treated as independent; sensitivity only)."""
    outcomes = _binary(y)
    positives, negatives = _both_classes(outcomes)
    if positives < 2 or negatives < 2:
        raise ValueError("DeLong needs at least two rows of each class")
    positive = outcomes == 1
    aucs, v10, v01 = [], [], []
    for p in (p_model, p_reference):
        probs = np.clip(_probabilities(p, len(outcomes)), CLIP, 1 - CLIP)
        overall = stats.rankdata(probs)
        within_pos, within_neg = stats.rankdata(probs[positive]), stats.rankdata(probs[~positive])
        aucs.append((overall[positive].sum() - positives * (positives + 1) / 2) / (positives * negatives))
        v10.append((overall[positive] - within_pos) / negatives)
        v01.append(1 - (overall[~positive] - within_neg) / positives)
    s10, s01 = np.cov(np.vstack(v10)), np.cov(np.vstack(v01))
    variance = (s10[0, 0] + s10[1, 1] - 2 * s10[0, 1]) / positives + (s01[0, 0] + s01[1, 1] - 2 * s01[0, 1]) / negatives
    delta = float(aucs[0] - aucs[1])
    if variance <= 0:
        if delta != 0:
            raise ValueError("DeLong variance is zero for different AUCs")
        return {"auc_model": float(aucs[0]), "auc_reference": float(aucs[1]), "delta": 0.0, "se": 0.0,
                "z": None, "p_value": 1.0, "interval_95": [0.0, 0.0]}
    se = float(np.sqrt(variance))
    z = delta / se
    half = float(stats.norm.ppf(0.975)) * se
    return {"auc_model": float(aucs[0]), "auc_reference": float(aucs[1]), "delta": delta, "se": se, "z": float(z),
            "p_value": float(2 * stats.norm.sf(abs(z))), "interval_95": [delta - half, delta + half]}


# --- the bar ----------------------------------------------------------------------------------------------------

UNDECLARED_SKILL_INTERVAL = ("percentile interval of the McFadden skill over the same whole-game draws; fixed in "
                             "code, not declared by the specification and not part of the bar (descriptive only)")


def bar_test(y, p_model, p_ref, games, base_rate, season_index: int, *, resamples: int = RESAMPLES,
             seed: int = SEED, plan: GameBootstrap | None = None) -> dict:
    """The approved bar on one test season: McFadden skill over the GIVEN base rate and the paired
    whole-game bootstrap of mean(LL_model - LL_reference). Returns values and both pass flags."""
    outcomes = _binary(y)
    rows_model, rows_reference = log_loss_rows(outcomes, p_model), log_loss_rows(outcomes, p_ref)
    rows_base = base_rate_log_loss_rows(outcomes, base_rate)
    plan = _plan(games, season_index, len(outcomes), plan, resamples, seed)
    ll_model, ll_reference, ll_base = float(rows_model.mean()), float(rows_reference.mean()), float(rows_base.mean())
    skill, reference_skill = mcfadden(ll_model, ll_base), mcfadden(ll_reference, ll_base)
    delta = percentile_summary(plan.mean_draws(rows_model - rows_reference), float((rows_model - rows_reference).mean()))
    base_sums = plan.weights @ plan.sums(rows_base)
    skill_draws = 1 - (plan.weights @ plan.sums(rows_model)) / base_sums
    reference_draws = 1 - (plan.weights @ plan.sums(rows_reference)) / base_sums
    tail = (1 - PRIMARY_LEVEL) / 2
    interval = delta[_level_key(PRIMARY_LEVEL)]
    if not np.isfinite([skill, *interval]).all():
        raise ValueError("bar statistics are not finite")
    return {"rows": len(outcomes), "base_rate": float(base_rate), "ll_model": ll_model, "ll_reference": ll_reference,
            "ll_base": ll_base, "skill": skill, "reference_skill": reference_skill,
            "skill_interval_95": [float(v) for v in np.quantile(skill_draws, [tail, 1 - tail], method=QUANTILE_METHOD)],
            "reference_skill_interval_95": [float(v) for v in np.quantile(reference_draws, [tail, 1 - tail],
                                                                           method=QUANTILE_METHOD)],
            "delta_mean_log_loss": delta["estimate"], "delta_interval_95": interval,
            "delta_interval_99_5": delta["interval_99_5"], "p_value": delta["p_value"],
            "share_le_0": delta["share_le_0"], "share_ge_0": delta["share_ge_0"],
            **foul_spec.season_conditions(skill, tuple(interval)),
            "practical_threshold": PRACTICAL_SKILL, "level": PRIMARY_LEVEL, **plan.describe(),
            "undeclared_descriptive": {"keys": ["skill_interval_95", "reference_skill_interval_95"],
                                       "note": UNDECLARED_SKILL_INTERVAL}}


def decide(season_results: Mapping) -> str:
    """Decision category over the test seasons (``foul_spec.decision_category``): ``{season: result}`` with each
    result's ``statistical`` and ``practical`` flags, or ``{"withheld": reason}`` (-> ``WITHHELD``)."""
    if not isinstance(season_results, Mapping):
        raise TypeError("decide needs {season: result} for the test seasons")
    per_season = {}
    for season, result in season_results.items():
        if result.get("withheld"):
            per_season[season] = {"withheld": result["withheld"]}
            continue
        flags = result["statistical"], result["practical"]
        if not all(isinstance(flag, bool | np.bool_) for flag in flags):
            raise TypeError("statistical and practical flags must be booleans")
        per_season[season] = {"statistical": bool(flags[0]), "practical": bool(flags[1])}
    return foul_spec.decision_category(per_season)


def constants() -> dict:
    """Every design constant of this module (for receipts and the spec)."""
    return {"version": VERSION, "clip": CLIP, "seed": SEED, "resamples": RESAMPLES, "auc_resamples": AUC_RESAMPLES,
            "levels": list(LEVELS), "primary_level": PRIMARY_LEVEL, "quantile_method": QUANTILE_METHOD,
            "practical_skill": PRACTICAL_SKILL, "bar_seasons": BAR_SEASONS, "equal_count_bins": EQUAL_COUNT_BINS,
            "endgame_period": ENDGAME_PERIOD,
            "endgame_clock_seconds": ENDGAME_CLOCK_SECONDS, "categories": list(CATEGORIES), "bench_seed": BENCH_SEED,
            "season_index": dict(SEASON_INDEX), "non_test_index": NON_TEST_INDEX, "subsets": list(SUBSETS),
            "subset_stream": "[SEED, k, 1000 + j]", "training_season_stream": "[SEED, 0, 1100 + i]",
            "season_index_rule": "k = SEASON_INDEX[season] (1 for 2024-25, 2 for 2025-26, 3 for 2026-27); 0 for "
                                 "development, tuning and training seasons", "p_value": BOOTSTRAP_P_VALUE}


# --- CLI ----------------------------------------------------------------------------------------------------------

def synthetic(rows: int = BENCH_ROWS, games: int = BENCH_GAMES, seed: int = BENCH_SEED) -> dict:
    """Synthetic paired predictions for timing and tests (no real outcomes)."""
    rng = np.random.default_rng(seed)
    game = np.sort(rng.integers(games, size=rows))
    signal = rng.normal(size=rows) + 0.3 * rng.normal(size=games)[game]
    truth = 1 / (1 + np.exp(-(-1.6 + 0.45 * signal)))
    y = (rng.random(rows) < truth).astype(float)
    model = 1 / (1 + np.exp(-(-1.6 + 0.40 * signal + 0.1 * rng.normal(size=rows))))
    reference = 1 / (1 + np.exp(-(-1.6 + 0.15 * signal + 0.1 * rng.normal(size=rows))))
    return {"y": y, "p_model": model, "p_reference": reference,
            "games": np.array([f"{20000000 + g:010d}" for g in game]), "base_rate": float(y.mean())}


def _bench(args) -> dict:
    data = synthetic(args.rows, args.games)
    timings = {}
    start = time.perf_counter()
    plan = GameBootstrap(data["games"], season_key("2021-22"))
    timings["plan_seconds"] = time.perf_counter() - start
    start = time.perf_counter()
    bar = bar_test(data["y"], data["p_model"], data["p_reference"], data["games"], data["base_rate"],
                   plan.season_index, plan=plan)
    timings["bar_test_seconds"] = time.perf_counter() - start
    start = time.perf_counter()
    auc = paired_auc_bootstrap(data["y"], data["p_model"], data["p_reference"], data["games"], plan.season_index,
                               plan=plan)
    timings["paired_auc_bootstrap_seconds"] = time.perf_counter() - start
    start = time.perf_counter()
    delong = delong_test(data["y"], data["p_model"], data["p_reference"])
    timings["delong_seconds"] = time.perf_counter() - start
    start = time.perf_counter()
    secondary = secondary_metrics(data["y"], data["p_model"], data["base_rate"], threshold=0.2)
    timings["secondary_metrics_seconds"] = time.perf_counter() - start
    return {"synthetic": True, "rows": args.rows, "games": len(plan.games), "timings": timings,
            "bar": {k: bar[k] for k in ("skill", "delta_mean_log_loss", "delta_interval_95", "statistical", "practical")},
            "auc": {k: auc[k] for k in ("auc_model", "auc_reference", "estimate", "interval_95")},
            "delong_p": delong["p_value"], "roc_auc": secondary["roc_auc"]}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _evaluate(args) -> dict:
    import pandas

    from whistle_research import foul_lock

    predictions = pandas.read_pickle(io.BytesIO(Path(args.predictions).read_bytes()))
    needed = {*TARGET_KEYS, "season", args.model_column, args.reference_column}
    if missing := needed - set(predictions.columns):
        raise ValueError(f"predictions lack columns {sorted(missing)}")
    seasons = sorted({str(s) for s in predictions["season"]})
    refused = sorted(set(seasons) & set(foul_archives.TEST))
    if refused:
        raise ValueError(f"test seasons {refused} are scored only by the Stage 5 runner after the freeze")
    targets = foul_lock.load_targets(args.targets, seasons, purpose=args.purpose)
    phase = targets.attrs["foul_lock"]["phase_in_force"]
    targets = targets[[*TARGET_KEYS, "season", args.target]].copy()
    predictions = predictions.copy()
    for frame in (targets, predictions):
        frame["game_id"] = frame["game_id"].astype(str)
        frame["season"] = frame["season"].astype(str)
    if predictions.duplicated(list(TARGET_KEYS)).any():
        raise ValueError("duplicate prediction keys")
    merged = predictions.merge(targets, on=[*TARGET_KEYS, "season"], how="left", validate="one_to_one",
                               indicator=True)
    if (merged["_merge"] != "both").any():
        raise ValueError(f"{int((merged['_merge'] != 'both').sum())} prediction rows have no target row")
    if merged[args.target].isna().any():
        raise ValueError("missing outcomes among the predicted rows")
    # Second fail-closed layer after load_targets; with every lock lifted the test seasons stay refused above.
    foul_guard.assert_no_protected_summary(merged, phase=phase or 2)
    merged = merged.sort_values(list(TARGET_KEYS), kind="mergesort").reset_index(drop=True)
    results = {}
    for season in seasons:
        part = merged[merged["season"] == season]
        y = part[args.target].to_numpy(dtype=float)
        p_model, p_ref = part[args.model_column].to_numpy(float), part[args.reference_column].to_numpy(float)
        games = part["game_id"].to_numpy()
        plan = GameBootstrap(games, season_key(season))
        result = {"bar_rule_values": bar_test(y, p_model, p_ref, games, args.base_rate, plan.season_index, plan=plan),
                  "paired_auc": paired_auc_bootstrap(y, p_model, p_ref, games, plan.season_index, plan=plan),
                  "delong": delong_test(y, p_model, p_ref),
                  "model": secondary_metrics(y, p_model, args.base_rate, threshold=args.threshold),
                  "reference": secondary_metrics(y, p_ref, args.base_rate, threshold=args.threshold)}
        if {"period", "clock"} <= set(part.columns):
            late = endgame_mask(part["period"], part["clock"])
            for name, mask in (("endgame", late), ("other", ~late)):
                if mask.sum() and 0 < y[mask].sum() < mask.sum() and len(set(games[mask])) > 1:
                    sub = GameBootstrap(games[mask], subset_stream(season_key(season), name))
                    result[name] = {"bar_rule_values": bar_test(y[mask], p_model[mask], p_ref[mask], games[mask],
                                                                args.base_rate, plan.season_index, plan=sub),
                                    "paired_auc": paired_auc_bootstrap(y[mask], p_model[mask], p_ref[mask],
                                                                       games[mask], plan.season_index, plan=sub)}
        results[season] = result
    return {"version": VERSION, "seasons": seasons, "target": args.target, "base_rate": args.base_rate,
            "note": "development/tuning seasons only; not the bar decision (that is made on the test seasons)",
            "results": results}


def _environment() -> dict:
    import scipy

    return {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
            "platform": platform.platform()}


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    bench = commands.add_parser("bench", help="time the evaluation primitives on synthetic data")
    bench.add_argument("--rows", type=int, default=BENCH_ROWS)
    bench.add_argument("--games", type=int, default=BENCH_GAMES)
    evaluate = commands.add_parser("evaluate", help="score development/tuning predictions (never test seasons)")
    evaluate.add_argument("--predictions", type=Path, required=True,
                          help="pandas pickle with game_id, possession_number, season and two probability columns")
    evaluate.add_argument("--targets", type=Path, required=True, help="foul_lock targets directory")
    evaluate.add_argument("--base-rate", type=float, required=True, help="pooled training-row foul rate")
    evaluate.add_argument("--output", type=Path, required=True, help="new directory for eval.json and receipt.json")
    evaluate.add_argument("--target", choices=TARGETS, default="y_any")
    evaluate.add_argument("--model-column", default="p_model")
    evaluate.add_argument("--reference-column", default="p_reference")
    evaluate.add_argument("--threshold", type=float, default=None, help="classification threshold chosen on training data")
    evaluate.add_argument("--purpose", default="foul_eval development evaluation")
    args = parser.parse_args(argv)
    if args.command == "bench":
        print(json.dumps(_bench(args), indent=2, sort_keys=True))
        return 0
    if args.output.exists():
        raise FileExistsError(f"{args.output} exists; evaluations write to a new directory")
    started = time.perf_counter()
    report = _evaluate(args)
    from whistle_research import foul_lock

    receipt = {"version": VERSION, "module_sha256": _sha256_file(Path(__file__)),
               "predictions_sha256": _sha256_file(args.predictions), "constants": constants(),
               "target_access": foul_lock.access_log(), "environment": _environment(),
               "seconds": time.perf_counter() - started, "argv": sys.argv[1:] if argv is None else list(argv)}
    args.output.mkdir(parents=True, exist_ok=False)
    for name, payload in (("eval.json", report), ("receipt.json", receipt)):
        with open(args.output / name, "x", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"output": str(args.output), "seasons": report["seasons"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
