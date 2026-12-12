"""Independent replay of the foul-predictor primary analysis (`foul-replay-v1`; spec section 10P).

A standalone script that reproduces the primary result of `foul-predictor-v1` with its own target, feature, model,
metric and bootstrap code, so that an error in the main pipeline cannot also be an error here. It checks the
analysis code, not the reconstruction.

* **Imports.** From `whistle_research` it imports only the modules spec 10P allows (`ALLOWED_DIRECT`): `foul_guard`
  (`install()` first in `main`; pool workers start with it), `foul_lock` (lock checks, and `load_targets` only as a
  cross-check), `foul_archives` (verified raw-archive reading) and `foul_parser` (reconstruction: events and
  possession boundaries; its own static closure brings `possessions`, `reconcile` and their helpers). Every other
  study module is forbidden (`FORBIDDEN_MODULES`), including `team_fouls` (the replay implements the team-foul,
  penalty and fouls-to-give rules itself), `foul_state`, `foul_features`, `foul_sequences`, `foul_model`,
  `foul_seqmodel`, `foul_eval`, `foul_analysis`, `foul_runner`, `foul_spec` and `plan_stage5`. The static import graph
  is the enforced check (`tests/v2/test_foul_replay.py`). Every `foul_lock` call that can evaluate the lock from git
  (which imports `foul_spec`/`foul_freeze` for the lock's own evaluation) runs in a separate guarded child
  interpreter (`locked_targets`), so even at run time the replay process never imports them (`assert_independent`).
* **Targets** are re-derived here from the raw archive events (`counted_defensive_fouls`: counted defensive fouls as
  spec section 2 defines them, within the reconstructed possession boundaries), for a protected season only after
  `foul_lock` (child) confirms the season is readable; then compared row by row with `foul_lock.load_targets` `y_any`.
  Any difference fails the replay.
* **Features.** Its own implementation of `MAIN_TREE_FEATURES` (65 columns, `MAIN_GROUPS`) from the written
  definitions, including its own team-foul, penalty and fouls-to-give rules, the owner's crew rule (the current game's
  crew is the metadata crew whatever its source) and the reference columns; compared on the development seasons with
  the Stage 2 table as a diagnostic (`--feature-crosscheck`).
* **Models.** The reference is re-implemented with scikit-learn from the declared constants. The final main model is
  refit on the replay's own training features with the frozen family, hyperparameters, n*, `prev_end` encoding (one
  indicator per category), thread settings and Platt coefficients read from the freeze manifest (`main_model`); no
  re-tuning. Its own Platt re-estimate (the declared rule on its own tuning refit) is reported as an alternative only.
* **Bootstrap.** Its own primary bootstrap with `default_rng([SEED, k])`, k = `SEASON_INDEX` (0 for development).
* **Agreement** (`compare_with_runner`): same decision category, |delta McFadden| <= 0.002 per season, 95% interval
  endpoints within 0.0005 (float slack 1e-12). A failed agreement is reported next to the runner's result as "not
  reproduced"; it never replaces it.
* **Timing (final split).** Once per test season, after that season's runner receipt (`scoring_completed` in the
  results ledger, made under this freeze): the outcome lock (child interpreter) must have lifted phase 2, which
  `foul_lock` does only through the verified freeze tag and `foul_freeze.verify()` (the replay never imports
  `foul_freeze`), and this script's bytes must equal the freeze manifest's entry. Before that, every input path
  (`--cohort`, `--metadata`, `--targets`, `--root`, `--runner-results`, `--prior-receipt`, `--feature-crosscheck`)
  must resolve inside this checkout, whose git state decides the lock (`final_input_problems`; Stage 4 review LL-2:
  a scratch clone with a lifted lock can never read another checkout's cohort, targets or archives). Only after
  every argument and input
  check (cohort, metadata, archives, runner results, prior receipt, output directory) is a one-time marker per season
  created exclusively (`REPLAY_ATTEMPTS_RELDIR/replay-<season>.json`, the runner's attempt directory, so the marker
  never blocks the runner's next season); on macOS the LightGBM re-exec happens in `main` before any check. The
  decision is computed when both test seasons are available (this run plus `--prior-receipt`). `--runner-results`
  must give exactly the scored seasons' runner results and, when this run computes the decision, the runner's
  `decision.json` (`final_comparison_problems`, before the marker). Order: runner 2024-25, replay 2024-25, runner
  2025-26, `foul_runner --decide`, then replay 2025-26 with `--prior-receipt` (the 2024-25 replay receipt) and
  `--runner-results` 2025-26 `primary/result.json` and `decision/decision.json`.

Output: `<output>/replay_receipt.json` and `replay_features.pkl` (keys and features only; no targets).
"""


import argparse
import hashlib
import json
import math
import os
import platform
import re
import sys
import time
import warnings
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from whistle_research import foul_archives, foul_guard, foul_lock, foul_parser

REPLAY_VERSION = "foul-replay-v1"
SPEC_ID = "foul-predictor-v1"

# --- independence ----------------------------------------------------------------------------
# The only whistle_research modules this script imports (spec 10P); their static closure comes with them.
ALLOWED_DIRECT = ("foul_archives", "foul_guard", "foul_lock", "foul_parser", "possessions", "reconcile")
# Modules this script must never import in its own process (directly or transitively). plan_stage5 is listed too:
# the reference model is re-implemented here rather than imported.
FORBIDDEN_MODULES = ("foul_state", "foul_features", "foul_sequences", "foul_model", "foul_seqmodel", "foul_eval",
                     "foul_analysis", "foul_runner", "foul_spec", "foul_freeze", "foul_crowd", "foul_cohort",
                     "foul_metadata", "foul_stage1", "foul_stage2", "plan_stage5", "team_fouls", "meeting_ab",
                     "modeling", "evaluation")
# (possessions and reconcile are allowed for reconstruction only; foul_parser's own static closure also brings
# metrics, audit, sources and the legacy features module, which the replay never calls.)
# The source tree of the whistle_research package this process imported (handed to child interpreters).
SRC_ROOT = Path(foul_lock.__file__).resolve().parents[1]
FREEZE_MANIFEST_RELPATH = "research/foul_predictors_2026_12_11/freeze/freeze_manifest.json"
RESULTS_LEDGER_RELPATH = "research/foul_predictors_2026_12_11/results/scoring_ledger.json"
SCRIPT_RELPATH = "research/foul_predictors_2026_12_11/stage5/independent_replay.py"
# One-time replay markers share the runner's attempt directory (foul_runner.ATTEMPTS_RELDIR, test_foul_replay checks
# the equality), so a marker never blocks the runner's clean-checkout check of the next season (review L-3/R2); the
# "replay-" prefix cannot collide with the runner's "<season>.json" markers.
REPLAY_ATTEMPTS_RELDIR = "research/foul_predictors_2026_12_11/results/attempts"
MARKER_PREFIX = "replay-"
MARKER_SUFFIX = ".json"
CHILD_TIMEOUT = 3600

# --- agreement criterion (spec 10P; copies of foul_spec.REPLAY_*, test_foul_replay checks the equality) --------
SKILL_TOLERANCE = 0.002          # |replay McFadden - runner McFadden| per season
INTERVAL_TOLERANCE = 0.0005      # |replay - runner| for each 95% interval endpoint of the paired difference
FLOAT_SLACK = 1e-12              # absorbs binary rounding only (0.002 written as 0.0020000000000000005)

# --- bar (PROPOSED_BAR.md, approved 2026-12-11; spec section 8) ------------------------------------------
BAR_SKILL = 0.02
CONFIDENCE = 0.95
RESAMPLES = 2000
# The spec's SEED. Evaluation season k (SEASON_INDEX: 1 for 2024-25, 2 for 2025-26, 3 for 2026-27; 0 for
# development seasons) uses numpy default_rng([BOOTSTRAP_SEED, k]).
BOOTSTRAP_SEED = 20261211
SEASON_INDEX = {"2024-25": 1, "2025-26": 2, "2026-27": 3}
CLIP = 1e-6
CATEGORIES = ("useful", "real_but_below_bar", "unsupported", "inconclusive")

# --- reference model (docs/PLAN_STAGE5.md; design notes section 3) --------------------------------
REFERENCE_NUMERIC = ("offense_home", "period", "clock", "offense_margin", "clock_squared", "margin_squared",
                     "playoff", "defense_team_fouls", "offense_team_fouls", "defense_in_penalty",
                     "offense_in_penalty", "late_close")
REFERENCE_TEAMS = ("offense_team_id", "defense_team_id")
REFERENCE_C = 0.1
REFERENCE_MAX_ITER = 2000
REFERENCE_RANDOM_STATE = 0

# --- feature definitions (foul-features-v1, re-declared from the specification) -------------------
REGULATION_PERIODS = 4
REGULATION_SECONDS = 720.0
LATE_CLOSE_SECONDS = 120.0
LATE_CLOSE_MARGIN = 10
ENDGAME_SECONDS = 180.0
FOUL_UP_3_SECONDS = 24.0
SECONDS_PER_POSSESSION = 14.0
# The defense's own possessions alternate with the offense's: one about every 28 s (possessions_left_est).
SECONDS_PER_OWN_POSSESSION = 2 * SECONDS_PER_POSSESSION
POINTS_PER_POSSESSION = 3
FOUL_OUT = 6
TROUBLE_BY_PERIOD = {1: 2, 2: 3, 3: 4}
TROUBLE_LATE = 5
RIM_FEET = 4.0
FIRST_DATE_FOUL_RATE = 0.17
FIRST_DATE_PLAYER_RATE = FIRST_DATE_FOUL_RATE / 5
FIRST_DATE_HOME_BIAS = 0.0
K_PLAYER = 300.0
K_TEAM = 1000.0
K_REFEREE = 2000.0
K_RIM_FGA = 100.0
K_FTA = 50.0
USAGE_FTA_WEIGHT = 0.44
STAR_TOP_N = 30
STAR_MIN_OFF_POSS = 1000
REST_CAP_DAYS = 7
# NBA Cup championship games: played, in no archive or metadata; they count for rest only (spec, schedule group).
CUP_FINALS = (("2023-12-09", 1610612747, 1610612754), ("2024-12-17", 1610612749, 1610612760),
              ("2025-12-16", 1610612752, 1610612759))
# The current game's crew is the metadata crew whatever its source (owner rule, 2026-12-11; foul-features-v4): the
# pre-game assignment where the assignment file has a row, otherwise the three officials of the play-by-play log;
# unknown crews stay missing. crew_source is never a feature.
CURRENT_CREW_RULE = "metadata crew (assignments first, otherwise the play-by-play set of three officials)"
CREW_SOURCES = ("assignments", "pbp", "unknown")
ERA_2021_FIRST_START = 2021
ERA_2022_FIRST_START = 2022
ERA_2024B_DATE = "2024-02-01"
PREV_END = ("made_fg", "made_ft_last", "missed_fg", "missed_ft_last", "turnover_live", "turnover_dead",
            "offensive_foul", "jump_ball", "period_start", "other")
TECHNICAL_FOUL_SUBTYPES = frozenset({"technical", "double technical"})
NO_EVIDENCE_KINDS = frozenset({"substitution", "timeout", "instantreplay", "replay", "game", "period", "stoppage",
                               "memo", "ejection"})

# The main tree feature set, group by group, in the declared order (foul-features-v1 MAIN groups).
MAIN_GROUPS = (
    ("game_clock_score", ("period", "clock", "game_seconds_left", "is_overtime", "offense_margin", "offense_home",
                          "clock_squared", "margin_squared")),
    ("endgame_pressure", ("endgame_window", "defense_trailing_late", "deficit_possessions", "possessions_left_est",
                          "deficit_vs_time", "foul_up_3", "late_close")),
    ("team_fouls_bonus", ("defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty",
                          "fouls_to_give_defense", "defense_last2min_foul")),
    ("possession_start", ("prev_end", "after_timeout", "prev_possession_seconds")),
    ("lineup_player_rates", ("def_lineup_commit_sum", "def_lineup_commit_max", "off_lineup_draw_sum",
                             "off_lineup_draw_max")),
    ("lineup_profiles", ("off_lineup_rim_share_mean", "off_lineup_rim_share_max", "off_lineup_ft_pct_mean",
                         "off_lineup_ft_pct_min", "off_lineup_fta_rate_sum", "def_lineup_reb_share_max",
                         "off_lineup_reb_share_max", "off_lineup_usage_max", "off_star", "def_star")),
    ("player_foul_trouble", ("def_max_pf", "def_sum_pf", "def_in_trouble", "off_max_pf", "off_in_trouble")),
    # recent_foul is recent-possession history (history_lags, foul-features-v4): not a main feature.
    ("game_flow", ("game_possessions_so_far", "game_foul_rate_so_far", "def_committed_so_far",
                   "off_committed_so_far", "foul_differential")),
    ("referee_crew", ("crew_rate_mean", "crew_rate_max", "crew_rate_min", "crew_defense_bias")),
    ("team_prior_rates", ("def_team_commit_rate", "off_team_draw_rate")),
    ("schedule_setting", ("off_rest_days", "def_rest_days", "off_season_opener", "def_season_opener", "off_b2b",
                          "def_b2b", "playoff", "playoff_game_number", "era_2021", "era_2022", "era_2024b")),
)
MAIN_FEATURES = tuple(c for _, cols in MAIN_GROUPS for c in cols)
CATEGORICAL_MAIN = ("prev_end",)
KEYS = ("game_id", "possession_number", "season", "game_type", "date", "archive")
FEATURE_TABLE_COLUMNS = (*KEYS, *MAIN_FEATURES, *REFERENCE_TEAMS)

# --- main learner ---------------------------------------------------------------------------------
FAMILIES = {"hgb": "hgb", "histgradientboosting": "hgb", "histgradientboostingclassifier": "hgb",
            "lightgbm": "lightgbm", "lgbm": "lightgbm", "lgbmclassifier": "lightgbm"}
CONFIG_CONTAINERS = ("main", "main_model", "final", "final_model", "chosen", "config", "model")
N_ITER_KEYS = ("n_iter", "best_iteration", "num_boost_round")
HGB_RANDOM_STATE = 20261211      # the spec's model seed (HGB random_state, LightGBM seed)
# Learner settings the spec fixes outside the tuning grid (spec section 7; copies of foul_spec.HGB_FIXED and
# foul_spec.LIGHTGBM_FIXED, equality checked by test_foul_replay and foul_freeze). Tree inputs: float matrix with
# prev_end as one 0/1 indicator column per PREV_END category at its position (no native categorical handling).
THREADS = 8                      # threadpoolctl limit around HGB fits and predicts; LightGBM num_threads
HGB_FIXED = {"loss": "log_loss", "max_depth": None, "max_features": 1.0, "max_bins": 255, "scoring": "loss",
             "n_iter_no_change": 50, "tol": 0.0, "class_weight": None, "random_state": HGB_RANDOM_STATE,
             "categorical_features": None}
LGBM_FIXED = {"objective": "binary", "metric": "binary_logloss", "boosting": "gbdt", "max_depth": -1, "max_bin": 255,
              "bagging_fraction": 1.0, "bagging_freq": 0, "min_sum_hessian_in_leaf": 1e-3, "deterministic": True,
              "force_row_wise": True, "num_threads": THREADS, "seed": HGB_RANDOM_STATE, "verbosity": -1}
SEASON_KEY_RULE = "k = SEASON_INDEX[season] (1 for 2024-25, 2 for 2025-26, 3 for 2026-27); 0 otherwise"
# Development only (no freeze manifest yet): the configuration used when --config is absent. Its
# iteration count is chosen by the protocol's early-stopping rule on a game-level holdout of the
# training games, then the model is refit on every training row with that count.
DEV_FALLBACK_CONFIG = {"family": "hgb", "params": {"learning_rate": 0.06, "max_leaf_nodes": 31,
                                                   "min_samples_leaf": 400, "l2_regularization": 1.0},
                       "n_iter": None, "calibration": {"method": "none"}}
EARLY_STOP_HOLDOUT_SHARE = 0.10  # max(1, floor(0.1 n + 0.5)) games of default_rng([SEED, 11]).permutation
EARLY_STOP_PATIENCE = 50
EARLY_STOP_MAX_ITER = 3000
EARLY_STOP_STREAM = (20261211, 11)
CALIBRATION_BAND = (0.9, 1.1)    # inclusive: slope b inside -> no recalibration (spec section 7)
# Counted defensive fouls (spec section 2): these subtypes, committed by the possession's defense; offensive,
# technical (administrative in the reconstruction) and double fouls are excluded.
COUNTED_FOUL_SUBTYPES = frozenset({"personal", "shooting", "loose ball", "flagrant1", "flagrant2", "clear path",
                                   "away from play", "take", "transition take"})

# --- execution ------------------------------------------------------------------------------------
CHUNK_GAMES = 200                # games per worker task (each task streams its archive once)
DEFAULT_WORKERS = 8
COHORT_FILES = (("rows.selected.jsonl", "rows_selected_file_sha256"),
                ("team_foul_states.jsonl", "team_foul_states_file_sha256"),
                ("cohort_ledger.csv", "ledger_file_sha256"))
# Cohort-row fields that carry the possession's (or recent possessions') outcome: dropped on parse.
COHORT_OUTCOME_FIELDS = ("outcome", "defense_counted_fouls", "previous_foul_1", "previous_foul_2")
# Identity fields read from the cohort rows (foul_lock.cohort_identity_rows; foul_guard refuses any other read of
# the Stage 1 cohort outcome files). The score is taken from the reconstruction's own start state instead.
COHORT_ROW_FIELDS = ("game_id", "possession_number", "season", "game_type", "date", "archive", "period", "clock",
                     "offense_team_id", "defense_team_id", "home_defense")
COHORT_HASHED_ONLY = frozenset({"rows.selected.jsonl", "team_foul_states.jsonl"})
TEAM_STATE_FIELDS = ("defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty")
METADATA_FIELDS = ("game_id", "season", "game_type", "postseason", "date", "home_team_id", "away_team_id",
                   "home_tricode", "away_tricode", "crew", "crew_source", "archive", "archive_sha256")


class ReplayError(RuntimeError):
    """Fail-closed refusal: inputs disagree, a check failed, or independence is broken."""


# ================================================================================================
# splits
# ================================================================================================

@dataclass(frozen=True)
class Split:
    """Season roles. Every season combines its regular season and playoffs.

    ``evaluate`` lists the bar seasons in order; season k (1-based) bootstraps with
    ``default_rng([seed, k])``. ``tune_train``/``tune_evaluate`` form the tuning fold, used only to
    re-estimate Platt coefficients when the frozen configuration calls for recalibration.
    """
    name: str
    train: tuple[str, ...]
    evaluate: tuple[str, ...]
    tune_train: tuple[str, ...]
    tune_evaluate: str

    def __post_init__(self):
        if not self.train or not self.evaluate:
            raise ReplayError("a split needs training and evaluation seasons")
        if set(self.train) & set(self.evaluate):
            raise ReplayError("training and evaluation seasons overlap")
        if len(set(self.evaluate)) != len(self.evaluate):
            raise ReplayError("duplicate evaluation season")

    def target_seasons(self, with_tuning: bool) -> tuple[str, ...]:
        seasons = set(self.train) | set(self.evaluate)
        if with_tuning:
            seasons |= set(self.tune_train) | {self.tune_evaluate}
        return tuple(sorted(seasons))

    def last_season(self) -> str:
        return max((*self.train, *self.evaluate, *self.tune_train, self.tune_evaluate))


DEV_SPLIT = Split("dev", ("2020-21",), ("2021-22",), ("2020-21",), "2021-22")
FINAL_SPLIT = Split("final", ("2020-21", "2021-22", "2022-23", "2023-24"), ("2024-25", "2025-26"),
                    ("2020-21", "2021-22", "2022-23"), "2023-24")
SPLITS = {"dev": DEV_SPLIT, "final": FINAL_SPLIT}


# ================================================================================================
# independence and LightGBM runtime
# ================================================================================================

def loaded_forbidden_modules() -> list[str]:
    return sorted(name for name in FORBIDDEN_MODULES if f"whistle_research.{name}" in sys.modules)


def assert_independent(stage: str) -> None:
    loaded = loaded_forbidden_modules()
    if loaded:
        raise ReplayError(f"independence broken at {stage}: {loaded} imported in the replay process")


# A separate guarded interpreter (-I: no PYTHON* variables, no script directory on the path) evaluates the outcome
# lock: foul_lock imports foul_spec / foul_freeze (and through them the feature and runner modules) to decide it; on
# the final split phase 2 lifts only when foul_freeze.verify() passes (the replay itself never imports foul_freeze,
# spec 10P). It returns only the lock decision (phase, tag commit, verify flag), its access log and the target columns
# the replay needs.
LOCK_CHILD = r"""
import json, pickle, sys
sys.path.insert(0, sys.argv[1])
from whistle_research import foul_guard
foul_guard.install()
from whistle_research import foul_lock
request = json.loads(sys.argv[2])
state = foul_lock.summarize_guard(request["seasons"]).state
phase2 = state.get("phase2") or {}
out = {"seasons": request["seasons"],
       "lock_state": {"lock_evaluated": state.get("lock_evaluated"), "phase_in_force": state.get("phase_in_force"),
                      "locked_seasons": state.get("locked_seasons"),
                      "phase2": {k: phase2.get(k) for k in ("lifted", "tag_commit", "verify")}}}
if request["action"] == "load_targets":
    frame = foul_lock.load_targets(request["targets"], request["seasons"], purpose=request["purpose"])
    columns = [c for c in ("game_id", "possession_number", "season", "game_type", "y_any") if c in frame.columns]
    out["frame"] = frame[columns].copy()
    out["frame"].attrs = {}
out["access_log"] = foul_lock.access_log()
sys.stdout.buffer.write(pickle.dumps(out, protocol=pickle.HIGHEST_PROTOCOL))
"""
def _child(code: str, *args: str, binary: bool = False):
    """Run ``code`` in a separate isolated interpreter on this package's source tree; stdout or ReplayError."""
    import subprocess

    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    try:
        done = subprocess.run([sys.executable, "-I", "-c", code, str(SRC_ROOT), *args], capture_output=True,
                              timeout=CHILD_TIMEOUT, env=env, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReplayError(f"child interpreter failed: {exc}") from None
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise ReplayError(f"child interpreter refused or failed: {' | '.join(tail)}")
    return done.stdout if binary else done.stdout.decode("utf-8")


def locked_targets(targets_dir, seasons, purpose: str, *, check_only: bool = False) -> dict:
    """The outcome lock decision (and targets) from a guarded child interpreter (``LOCK_CHILD``)."""
    import pickle

    request = {"action": "check" if check_only else "load_targets", "seasons": sorted(set(seasons)),
               "targets": str(targets_dir), "purpose": purpose}
    return pickle.loads(_child(LOCK_CHILD, json.dumps(request), binary=True))


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def frozen_config(manifest_sha256: str, root: Path | None = None) -> tuple[dict, dict]:
    """(source, configuration) from the freeze manifest's ``main_model`` block; the manifest bytes must be the ones
    the lock check just accepted (``final_verification``)."""
    path = (repo_root() if root is None else Path(root)) / FREEZE_MANIFEST_RELPATH
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest_sha256:
        raise ReplayError("the freeze manifest changed after verification")
    manifest = json.loads(data.decode("utf-8"))
    if not isinstance(manifest.get("main_model"), dict):
        raise ReplayError("the freeze manifest has no main_model block")
    return ({"path": FREEZE_MANIFEST_RELPATH, "sha256": manifest_sha256, "block": "main_model"},
            resolve_config({"main_model": manifest["main_model"]}))


def _ledger_completed(root: Path, season: str) -> dict:
    """The results ledger's ``scoring_completed`` entry of ``season`` (the runner receipt must exist first)."""
    path = root / RESULTS_LEDGER_RELPATH
    if not path.is_file():
        raise ReplayError("the results ledger does not exist; the runner has not scored any season")
    entries = json.loads(path.read_text(encoding="utf-8")).get("entries") or []
    done = [e for e in entries if isinstance(e, dict) and e.get("season") == season
            and e.get("event") == "scoring_completed"]
    if len(done) != 1 or done[0].get("status") not in ("completed", "completed_with_failures"):
        raise ReplayError(f"{season} has no completed runner scoring in the ledger; the replay runs after it")
    return {"season": season, "attempt_id": done[0].get("attempt_id"), "receipt_sha256": done[0].get("receipt_sha256"),
            "manifest_sha256": done[0].get("manifest_sha256"), "tag_commit": done[0].get("tag_commit")}


def _replay_marker(season: str) -> str:
    """Repository-relative path of the one-time replay marker of ``season``."""
    return REPLAY_ATTEMPTS_RELDIR + "/" + MARKER_PREFIX + str(season) + MARKER_SUFFIX


def final_input_problems(args, root: Path | None = None) -> list[str]:
    """``--split final`` only, before the lock check reads anything (Stage 4 review LL-2): every input path must
    resolve (symlinks followed) inside ``root`` (default ``repo_root()``), the checkout whose foul_lock and git state
    decide the outcome lock in the child interpreter. A synthetic dry run in a scratch clone with a lifted scratch lock
    pointed ``--cohort`` at the real repository; this refuses that whatever the harness does."""
    base = (repo_root() if root is None else Path(root)).resolve()
    named = [("--cohort", args.cohort), ("--metadata", args.metadata), ("--targets", args.targets),
             ("--root", args.root), ("--prior-receipt", args.prior_receipt),
             ("--feature-crosscheck", args.feature_crosscheck),
             *(("--runner-results", path) for path in (args.runner_results or ()))]
    problems = []
    for flag, path in named:
        if path is not None and not Path(path).resolve().is_relative_to(base):
            problems.append(f"{flag} {path} resolves outside this checkout ({base})")
    return problems


def final_verification(seasons, target_seasons, targets_dir, root: Path | None = None) -> dict:
    """``--split final`` only, before any outcome is read and before any marker: the outcome lock (evaluated in the
    guarded child, ``LOCK_CHILD``) must have lifted phase 2, which ``foul_lock`` does only when the freeze tag on origin
    is verified and ``foul_freeze.verify()`` passes; this script's bytes must equal the freeze manifest's ``files``
    entry; each season's runner scoring must be completed in the results ledger under this freeze (manifest sha256 and
    tag commit). The replay never imports ``foul_freeze`` (spec 10P; review finding R5)."""
    root = repo_root() if root is None else Path(root)
    check = locked_targets(targets_dir, target_seasons, f"{REPLAY_VERSION} lock check", check_only=True)
    state = check.get("lock_state") or {}
    phase2 = state.get("phase2") or {}
    if state.get("phase_in_force") is not None or phase2.get("lifted") is not True or phase2.get("verify") is not True:
        raise ReplayError("the outcome lock has not lifted phase 2 through the verified freeze (foul_lock: tag on "
                          "origin and foul_freeze.verify()); the final replay refuses")
    data = (root / FREEZE_MANIFEST_RELPATH).read_bytes()
    manifest_sha256 = hashlib.sha256(data).hexdigest()
    entry = (json.loads(data.decode("utf-8")).get("files") or {}).get(SCRIPT_RELPATH)
    own = _sha256_file(Path(__file__).resolve())
    if not entry or entry.get("sha256") != own:
        raise ReplayError("this replay script is not the frozen one (freeze manifest 'files' entry)")
    runner = [_ledger_completed(root, season) for season in seasons]
    for record in runner:
        if record["manifest_sha256"] != manifest_sha256 or record["tag_commit"] != phase2.get("tag_commit"):
            raise ReplayError(f"the {record['season']} runner scoring was made under another freeze")
    for season in seasons:
        if (root / _replay_marker(season)).exists():
            raise ReplayError(f"{season} was already replayed ({_replay_marker(season)}); each test season is "
                              "replayed once")
    return {"script_sha256": own, "manifest_sha256": manifest_sha256, "tag_commit": phase2.get("tag_commit"),
            "runner_receipts": runner, "lock_check": check}


def create_markers(seasons, verification: dict, root: Path | None = None) -> list[str]:
    """The one-time replay marker of each season, created exclusively AFTER every argument and input check and
    immediately before the first target derivation (review finding R1): a refused or failed check never uses up a
    season's single replay."""
    root = repo_root() if root is None else Path(root)
    markers = []
    for season in seasons:
        marker = root / _replay_marker(season)
        marker.parent.mkdir(parents=True, exist_ok=True)
        record = {"season": season, "script_sha256": verification["script_sha256"],
                  "manifest_sha256": verification["manifest_sha256"], "tag_commit": verification["tag_commit"],
                  "started_unix": time.time(), "pid": os.getpid()}
        try:
            with marker.open("x", encoding="utf-8") as stream:
                json.dump(record, stream, indent=2, sort_keys=True)
                stream.write("\n")
        except FileExistsError:
            raise ReplayError(f"{season} was already replayed ({_replay_marker(season)}); each test season is "
                              "replayed once") from None
        markers.append(_replay_marker(season))
    return markers


def frozen_family(root: Path | None = None) -> str | None:
    """The frozen main model's family from the freeze manifest (read only to decide the LightGBM re-exec before any
    marker exists; the run verifies the manifest itself). None if unreadable."""
    try:
        data = ((repo_root() if root is None else Path(root)) / FREEZE_MANIFEST_RELPATH).read_bytes()
        return str(json.loads(data.decode("utf-8"))["main_model"]["family"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def ensure_lightgbm_runtime() -> None:
    """Make LightGBM importable on macOS without a Homebrew libomp, re-executing this CLI once.

    LightGBM's wheel links ``@rpath/libomp.dylib``. scikit-learn's wheel ships the same OpenMP
    runtime in ``sklearn/.dylibs``. When ``import lightgbm`` fails on macOS because libomp cannot be
    loaded and ``DYLD_FALLBACK_LIBRARY_PATH`` is unset, this sets that variable to scikit-learn's
    ``.dylibs`` directory and replaces the current process (``os.execve``) with the same interpreter
    and arguments, because dyld reads the variable only at process start. If the variable is already
    set, or the platform or error differ, the original error is raised; nothing is downloaded.
    """
    try:
        import lightgbm  # noqa: F401
        return
    except OSError as exc:
        error = exc
    if sys.platform != "darwin" or "libomp" not in str(error) or os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"):
        raise error
    dylibs = _sklearn_dylibs()
    if not (dylibs / "libomp.dylib").is_file():
        raise error
    env = dict(os.environ, DYLD_FALLBACK_LIBRARY_PATH=str(dylibs))
    sys.stdout.flush()
    sys.stderr.flush()
    os.execve(sys.executable, [sys.executable, *sys.argv], env)


def _sklearn_dylibs() -> Path:
    import sklearn

    return Path(sklearn.__file__).resolve().parent / ".dylibs"


# ================================================================================================
# small helpers
# ================================================================================================

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pid(value) -> int | None:
    """Positive integer person id, else None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number) or number <= 0 or number != int(number):
        return None
    return int(number)


def _nonneg_int(value) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number) or number < 0 or number != int(number):
        return None
    return int(number)


def _nan(value) -> float:
    return float("nan") if value is None else float(value)


def _season_start(season: str) -> int:
    if not re.fullmatch(r"\d{4}-\d{2}", str(season)):
        raise ReplayError(f"unrecognised season label {season!r}")
    return int(str(season)[:4])


# ================================================================================================
# inputs: cohort, metadata, archives
# ================================================================================================

def verify_cohort(cohort: Path, metadata: Path) -> dict:
    """The Stage 1 cohort receipt must be ok, v8, and match the bytes of its files and metadata."""
    receipt = json.loads((cohort / "receipt.json").read_text(encoding="utf-8"))
    if receipt.get("ok") is not True:
        raise ReplayError("cohort receipt is not ok")
    if receipt.get("parser_version") != foul_parser.PARSER_VERSION:
        raise ReplayError(f"cohort parser {receipt.get('parser_version')!r} is not {foul_parser.PARSER_VERSION}")
    hashes = {}
    for name, key in COHORT_FILES:
        # Cohort outcome files are hashed through foul_lock (foul_guard refuses every other open).
        hashes[name] = (foul_lock.cohort_file_sha256(cohort / name) if name in COHORT_HASHED_ONLY
                        else _sha256_file(cohort / name))
        if hashes[name] != receipt.get(key):
            raise ReplayError(f"{name} differs from the cohort receipt")
    hashes["metadata"] = _sha256_file(metadata)
    if hashes["metadata"] != receipt.get("metadata_sha256"):
        raise ReplayError("metadata differs from the metadata the cohort was built from")
    hashes["receipt.json"] = _sha256_file(cohort / "receipt.json")
    return hashes


def read_metadata(path: Path) -> dict:
    """game_id -> outcome-free metadata (played date, teams, crew, archive)."""
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in METADATA_FIELDS if c not in frame.columns]
    if missing:
        raise ReplayError(f"metadata lacks {missing}")
    games = {}
    for row in frame[list(METADATA_FIELDS)].to_dict("records"):
        gid = row["game_id"]
        if gid in games:
            raise ReplayError(f"duplicate metadata game {gid}")
        declared = foul_archives.ARCHIVES.get(row["archive"])
        if declared is None or (declared["season"], declared["game_type"]) != (row["season"], row["game_type"]):
            raise ReplayError(f"metadata archive/season mismatch for {gid}")
        if row["postseason"] not in ("0", "1") or (row["postseason"] == "1") != (row["game_type"] == "playoffs"):
            raise ReplayError(f"metadata postseason flag inconsistent for {gid}")
        _season_start(row["season"])
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"]):
            raise ReplayError(f"metadata date not ISO for {gid}")
        crew = tuple(x.strip() for x in row["crew"].split("|") if x.strip())
        if crew and (len(crew) != 3 or len(set(crew)) != 3):
            raise ReplayError(f"crew of {gid} is not three distinct officials")
        if row["crew_source"] not in CREW_SOURCES or (not crew) != (row["crew_source"] == "unknown"):
            raise ReplayError(f"crew_source of {gid} is not one of {CREW_SOURCES} or disagrees with its crew")
        games[gid] = {**row, "home_team_id": int(row["home_team_id"]) if row["home_team_id"] else None,
                      "away_team_id": int(row["away_team_id"]) if row["away_team_id"] else None,
                      "crew": crew or None}
    return games


def included_games(ledger: Path) -> set[str]:
    frame = pd.read_csv(ledger, dtype=str, keep_default_na=False)
    if frame["game_id"].duplicated().any():
        raise ReplayError("ledger has duplicate games")
    return set(frame.loc[frame["status"] == "included", "game_id"])


def archive_entry(name: str, root: Path) -> dict:
    """Manifest bytes/sha256 and cache path of one declared archive (verified when streamed)."""
    entry = foul_archives.ARCHIVES.get(name)
    if entry is None:
        raise ReplayError(f"undeclared archive {name}")
    listed = [e for e in json.loads((root / entry["manifest"]).read_text(encoding="utf-8"))
              if isinstance(e, dict) and e.get("file") == name]
    if len(listed) != 1:
        raise ReplayError(f"{name} must appear exactly once in its manifest")
    size, sha = listed[0].get("bytes"), listed[0].get("sha256")
    if type(size) is not int or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ReplayError(f"manifest entry for {name} lacks exact bytes/sha256")
    path = root / entry["cache"] / name
    if not path.is_file():
        raise ReplayError(f"archive missing from cache: {path}")
    return {"archive": name, "path": str(path), "bytes": size, "sha256": sha}


def _read_cohort_rows(cohort: Path, archive: str, wanted: set) -> dict:
    """Identity fields of the selected rows of the wanted games (``foul_lock.cohort_identity_rows``)."""
    out = defaultdict(list)
    for row in foul_lock.cohort_identity_rows(cohort / "rows.selected.jsonl", COHORT_ROW_FIELDS):
        if row["archive"] == archive and row["game_id"] in wanted:
            out[row["game_id"]].append(row)
    return out


# ================================================================================================
# in-game pass (re-implemented from the specification)
# ================================================================================================

def prev_end_label(event, raw) -> str | None:
    """Category of a decisive event; None when the event does not end a possession phase."""
    kind = event.kind
    if kind in ("2pt", "3pt"):
        return "made_fg" if event.shot_result == "made" else "missed_fg" if event.shot_result == "missed" else "other"
    if kind == "freethrow":
        if event.classification == "administrative":          # technical free throw
            return None
        trip = re.fullmatch(r"(\d+) of (\d+)", event.subtype or "")
        if trip is None or int(trip[1]) != int(trip[2]):
            return "other"
        if event.shot_result == "made":
            return "made_ft_last"
        return "missed_ft_last" if event.shot_result == "missed" else "other"
    if kind == "turnover":
        if event.subtype == "offensive foul":
            return "offensive_foul"
        return "turnover_live" if _pid(raw.get("stealPersonId")) is not None else "turnover_dead"
    if kind == "foul":
        return "offensive_foul" if event.subtype == "offensive" else None
    if kind == "jumpball":
        return "jump_ball"
    if kind == "rebound":
        return None if (event.classification == "administrative" or event.subtype == "offensive") else "other"
    if kind == "steal" or event.classification == "unsupported":
        return "other"
    return None                                    # violations, administrative and other actions


def on_court_facts(event, raw, teams: tuple[int, int], known_team: dict) -> list[tuple[str, int | None, int]]:
    """(kind, team, person) facts about who is on court; kind is in/out/seen/broken."""
    kind = event.kind
    if kind == "substitution":
        person = _pid(raw.get("personId"))
        if person is None or event.team_id not in teams or event.subtype not in ("in", "out"):
            return [("broken", event.team_id if event.team_id in teams else None, 0)]
        return [(event.subtype, event.team_id, person)]
    if (kind in NO_EVIDENCE_KINDS or (kind == "foul" and event.subtype in TECHNICAL_FOUL_SUBTYPES)
            or (kind == "freethrow" and event.classification == "administrative")):
        return []
    if event.team_id not in teams:
        return []
    own = event.team_id
    opp = teams[0] if own == teams[1] else teams[1]
    fields = [("personId", own)]
    if kind in ("2pt", "3pt"):
        fields += [("assistPersonId", own), ("blockPersonId", opp)]
    elif kind == "turnover":
        fields.append(("stealPersonId", opp))
    elif kind == "foul":
        fields.append(("foulDrawnPersonId", opp))
    facts = [("seen", team, person) for name, team in fields if (person := _pid(raw.get(name))) is not None]
    if kind == "jumpball":
        for name in ("jumpBallWonPersonId", "jumpBallLostPersonId", "jumpBallRecoverdPersonId"):
            person = _pid(raw.get(name))
            if person is not None and person in known_team:
                facts.append(("seen", known_team[person], person))
    return facts


def _add_personal_foul(fouls: dict, event, raw) -> int | None:
    if event.kind != "foul" or event.subtype in TECHNICAL_FOUL_SUBTYPES:
        return None
    person = _pid(raw.get("personId"))
    if person is None:
        return None
    total = _nonneg_int(raw.get("foulPersonalTotal"))
    previous = fouls.get(person, 0)
    fouls[person] = max(previous, previous + 1 if total is None else total)
    return person


def prefix_snapshots(events, raws, starts, sides, counted, teams):
    """In-game state strictly before each start event (index into ``events``).

    ``sides`` gives (period, offense, defense) per possession; ``counted`` the action numbers of
    counted defensive fouls. Returns one dict per possession; ``_team_fouls`` holds, per team, the
    period's (team-foul count or None when uncertain, last-two-minute team fouls) for the caller.
    """
    decisive, timeout_after = {}, {}
    personal, team_of, conflicted = {}, {}, set()
    status = defaultdict(dict)
    broken = set()
    committed, fouls_all, since_start, history = Counter(), 0, 0, []
    tf_total, tf_late, tf_uncertain, tf_seen_start = Counter(), Counter(), set(), set()
    out, j = [], 0
    for i in range(len(events) + 1):
        while j < len(starts) and starts[j] == i:
            if j:
                history.append(int(since_start > 0))
            since_start = 0
            period, offense, defense = sides[j]
            lag1 = history[-1] if history else None
            lag2 = history[-2] if len(history) > 1 else None
            recent = 1.0 if 1 in (lag1, lag2) else 0.0 if (lag1 == 0 and lag2 == 0) else float("nan")
            snap = {"prev_end": decisive.get(period, "period_start"),
                    "after_timeout": float(timeout_after.get(period, False)),
                    "game_possessions_so_far": float(j),
                    "game_foul_rate_so_far": fouls_all / j if j else float("nan"),
                    "def_committed_so_far": float(committed[defense]),
                    "off_committed_so_far": float(committed[offense]),
                    "recent_foul": recent,
                    "_team_fouls": {t: (tf_total[(period, t)] if period in tf_seen_start
                                        and (period, t) not in tf_uncertain else None, tf_late[(period, t)])
                                    for t in teams}}
            snap["foul_differential"] = snap["def_committed_so_far"] - snap["off_committed_so_far"]
            limit = TROUBLE_BY_PERIOD.get(period, TROUBLE_LATE)
            for side, team in (("def", defense), ("off", offense)):
                on = sorted(p for p, here in status[(period, team)].items() if here)
                usable = ((period, team) not in broken and len(on) == 5
                          and all(personal.get(p, 0) < FOUL_OUT and p not in conflicted for p in on))
                lineup = tuple(on) if usable else None
                snap[f"{side}_players"] = lineup
                pf = None if lineup is None else [personal.get(p, 0) for p in lineup]
                snap[f"{side}_max_pf"] = float("nan") if pf is None else float(max(pf))
                snap[f"{side}_in_trouble"] = float("nan") if pf is None else float(sum(f >= limit for f in pf))
                if side == "def":
                    snap["def_sum_pf"] = float("nan") if pf is None else float(sum(pf))
            out.append(snap)
            j += 1
        if i == len(events):
            break
        event, raw = events[i], raws[i]
        if raw is None:                                  # memo: team-foul counts of the period become uncertain
            tf_uncertain.update((event.period, t) for t in teams)
            continue
        if event.kind == "period" and event.subtype == "start":
            tf_seen_start.add(event.period)
        if event.kind == "foul" and event.classification != "administrative":
            team_foul = is_team_foul(event)
            if team_foul is None:
                tf_uncertain.update((event.period, t) for t in teams)
            elif team_foul:
                tf_total[(event.period, event.team_id)] += 1
                tf_late[(event.period, event.team_id)] += event.clock <= TEAM_FOUL_LATE_SECONDS
        if event.action_number in counted:
            fouls_all += 1
            since_start += 1
            committed[event.team_id] += 1
        _add_personal_foul(personal, event, raw)
        for kind, team, person in on_court_facts(event, raw, teams, team_of):
            if kind == "broken":
                broken.update((event.period, t) for t in ((team,) if team is not None else teams))
                continue
            if team_of.setdefault(person, team) != team:
                conflicted.add(person)
                continue
            status[(event.period, team)][person] = kind != "out"
        label = prev_end_label(event, raw)
        if label is not None:
            decisive[event.period] = label
            timeout_after[event.period] = False
        elif event.kind == "timeout":
            timeout_after[event.period] = True
    if j != len(starts):
        raise ReplayError("possession starts are not increasing event positions")
    return out


# --- team fouls and the penalty (NBA Rule No. 12, Section B.V; own code) ------------------------------
TEAM_FOUL_SUBTYPES = frozenset({"personal", "shooting", "loose ball", "flagrant1", "flagrant2", "clear path",
                                "away from play", "transition take", "take"})
NON_TEAM_FOUL_SUBTYPES = frozenset({"offensive", "technical", "double technical", "double personal"})
TEAM_FOUL_LATE_SECONDS = 120.0   # one team foul without penalty in the last two minutes (B.V.1.c)


def team_foul_quota(period: int) -> int:
    """Team fouls allowed before the penalty: 4 in regulation, 3 in overtime (B.V.1, V.1.b)."""
    return 4 if period <= REGULATION_PERIODS else 3


def in_penalty(total, late, clock, period):
    """1 when the team's next common foul is penalized, 0 when not, None when unknown (a foul at exactly 120.0
    seconds counts as a last-two-minutes foul)."""
    if total is None:
        return None
    if total >= team_foul_quota(period):
        return 1
    if clock is None:
        return None
    return int(clock <= TEAM_FOUL_LATE_SECONDS and late >= 1)


def is_team_foul(event):
    """Team foul (True), not one (False) or unclassifiable (None) for one normalized foul event."""
    if event.team_id is None or event.subtype not in TEAM_FOUL_SUBTYPES | NON_TEAM_FOUL_SUBTYPES:
        return None
    if event.subtype in NON_TEAM_FOUL_SUBTYPES:
        return False
    descriptor = str(json.loads(event.raw_json).get("descriptor") or "").lower()
    return not (event.subtype == "personal" and descriptor == "double")


def team_foul_features(snap: dict, period: int, clock: float, offense: int, defense: int) -> dict:
    """Team fouls/penalty (Rule 12 B.V via team_fouls) and fouls to give from one snapshot."""
    (d_count, d_late), (o_count, o_late) = snap["_team_fouls"][defense], snap["_team_fouls"][offense]
    d_pen = in_penalty(d_count, d_late, clock, period)
    o_pen = in_penalty(o_count, o_late, clock, period)
    if d_count is None or d_pen is None:
        to_give = None
    elif d_pen:
        to_give = 0
    elif clock <= TEAM_FOUL_LATE_SECONDS:
        to_give = 1
    else:
        to_give = team_foul_quota(period) - d_count
    return {"defense_team_fouls": d_count, "offense_team_fouls": o_count, "defense_in_penalty": d_pen,
            "offense_in_penalty": o_pen, "fouls_to_give_defense": to_give,
            "defense_last2min_foul": None if d_count is None else int(d_late >= 1)}


def retro_lineups(events, raws, starts, periods, teams):
    """{team: sorted 5-tuple or None} per possession, from every event of the period (tallies only)."""
    team_of, conflicts = {}, set()
    for event, raw in zip(events, raws):
        if raw is None:
            continue
        for kind, team, person in on_court_facts(event, raw, teams, team_of):
            if kind != "broken" and team_of.setdefault(person, team) != team:
                conflicts.add(person)
    timeline = defaultdict(lambda: defaultdict(list))
    broken = set()
    personal, fouled_out_at = {}, {}
    for i, (event, raw) in enumerate(zip(events, raws)):
        if raw is None:
            continue
        person = _add_personal_foul(personal, event, raw)
        if person is not None and personal[person] >= FOUL_OUT:
            fouled_out_at.setdefault(person, i)
        for kind, team, who in on_court_facts(event, raw, teams, team_of):
            if kind == "broken":
                broken.update((event.period, t) for t in ((team,) if team is not None else teams))
            elif who not in conflicts and team_of.get(who) == team:
                timeline[(event.period, team)][who].append((i, kind))
    out = []
    for start, period in zip(starts, periods):
        lineup = {}
        for team in teams:
            key = (period, team)
            ambiguous, on = key in broken, []
            for person, marks in timeline.get(key, {}).items():
                cut = bisect_left([m[0] for m in marks], start)
                before = marks[cut - 1][1] if cut else None
                after = marks[cut][1] if cut < len(marks) else None
                was_on_before = None if before is None else before != "out"
                was_on_after = None if after is None else after != "in"
                if was_on_before is not None and was_on_after is not None and was_on_before != was_on_after:
                    ambiguous = True
                    break
                if was_on_before if was_on_before is not None else was_on_after:
                    on.append(person)
            if ambiguous or len(on) != 5 or any(fouled_out_at.get(p, len(events)) < start for p in on):
                lineup[team] = None
            else:
                lineup[team] = tuple(sorted(on))
        out.append(lineup)
    return out


def _shot_distance(raw) -> float | None:
    value = raw.get("shotDistance")
    try:
        value = None if value is None else float(value)
    except (TypeError, ValueError):
        return None
    return value if value is not None and math.isfinite(value) else None


def _score_difference(possession, home: int):
    """Defense minus offense score immediately before the possession (its reconstructed start state)."""
    before = possession.start_state
    if before.home_score is None or before.away_score is None:
        return None
    difference = before.home_score - before.away_score
    return difference if possession.defense_team_id == home else -difference


def counted_defensive_fouls(possession, events_by_number: dict) -> tuple[int, ...]:
    """Action numbers of the possession's counted defensive fouls, by the replay's own rule (spec section 2): a foul
    event among the possession's reconstructed events, not administrative (technical fouls are), with a subtype in
    ``COUNTED_FOUL_SUBTYPES`` (a personal foul described as double excluded), committed by the possession's defense."""
    out = []
    for number in possession.event_action_numbers:
        event, raw = events_by_number[number]
        if raw is None or event.kind != "foul" or event.classification == "administrative":
            continue
        if event.subtype not in COUNTED_FOUL_SUBTYPES:
            continue
        if event.subtype == "personal" and str(raw.get("descriptor") or "").lower() == "double":
            continue
        if event.team_id is None or event.team_id != possession.defense_team_id:
            continue
        out.append(number)
    return tuple(out)


def replay_game(result, meta: dict, cohort_rows: list, team_states: dict | None = None):
    """Rows (in-game features), player/team/game tallies and per-row foul counts for one game.

    ``team_states`` (Stage 1 ``team_foul_states``, optional) are compared with the replayed team fouls when
    given; foul_guard refuses that file outside foul_lock, so ``archive_task`` passes None and the replayed
    team-foul features are checked against the Stage 2 table by ``--feature-crosscheck`` instead.
    """
    gid = meta["game_id"]
    home, away = meta["home_team_id"], meta["away_team_id"]
    if (result.home_team_id, result.away_team_id) != (home, away):
        raise ReplayError("archive team ids differ from metadata")
    teams = (home, away)
    possessions = list(result.possessions)
    rows = sorted(cohort_rows, key=lambda r: r["possession_number"])
    if [r["possession_number"] for r in rows] != [p.possession_number for p in possessions]:
        raise ReplayError("cohort rows do not align one-to-one with the reconstructed possessions")
    if team_states is not None and set(team_states) != {r["possession_number"] for r in rows}:
        raise ReplayError("team-foul states do not cover exactly the cohort rows")
    if any(p.foul_indicator is None or p.audit_flags or not p.complete for p in possessions):
        raise ReplayError("included game has an uncertain, flagged or incomplete possession")
    for p, r in zip(possessions, rows):
        if (p.period, p.offense_team_id, p.defense_team_id) != (r["period"], r["offense_team_id"],
                                                                 r["defense_team_id"]):
            raise ReplayError(f"possession {p.possession_number} sides/period differ from the cohort row")
        if r["date"] != meta["date"] or r["season"] != meta["season"] or r["game_type"] != meta["game_type"]:
            raise ReplayError("cohort row date/season/game_type differ from metadata")
        if r.get("home_defense") is not None and r["home_defense"] != int(p.defense_team_id == home):
            raise ReplayError("cohort row home_defense disagrees with metadata home team")
    events = list(result.events)
    raws = [None if e.kind == "memo" else json.loads(e.raw_json) for e in events]
    index = {e.action_number: i for i, e in enumerate(events)}
    if len(index) != len(events):
        raise ReplayError("duplicate action numbers")
    try:
        starts = [index[p.start_action_number] for p in possessions]
    except KeyError:
        raise ReplayError("a start event is missing from the event order") from None
    if any(b <= a for a, b in zip(starts, starts[1:])):
        raise ReplayError("start events are not strictly increasing")
    events_by_number = {e.action_number: (e, raw) for e, raw in zip(events, raws)}
    own = [counted_defensive_fouls(p, events_by_number) for p in possessions]
    counted = {n for numbers in own for n in numbers}
    sides = [(p.period, p.offense_team_id, p.defense_team_id) for p in possessions]
    snaps = prefix_snapshots(events, raws, starts, sides, counted, teams)

    out_rows, prev = [], None
    for p, r, snap in zip(possessions, rows, snaps):
        clock = float(r["clock"])
        fouls = team_foul_features(snap, p.period, clock, p.offense_team_id, p.defense_team_id)
        # Independent check: the replayed team-foul state must equal the cohort's team_foul_states (when given).
        if team_states is not None and any(fouls[k] != team_states[p.possession_number][k]
                                           for k in TEAM_STATE_FIELDS):
            raise ReplayError(f"replayed team fouls differ from team_foul_states at possession {p.possession_number}")
        same_period = prev is not None and prev["period"] == r["period"]
        out_rows.append({
            "game_id": gid, "possession_number": int(p.possession_number), "season": meta["season"],
            "game_type": meta["game_type"], "date": meta["date"], "archive": meta["archive"],
            "period": int(r["period"]), "clock": clock, "score_difference": _score_difference(p, home),
            "offense_home": float(p.offense_team_id == home), "offense_team_id": int(p.offense_team_id),
            "defense_team_id": int(p.defense_team_id), **{k: _nan(v) for k, v in fouls.items()},
            "prev_possession_seconds": float(prev["clock"]) - clock if same_period else float("nan"),
            **{k: v for k, v in snap.items() if not k.startswith("_")},
        })
        prev = r

    retro = retro_lineups(events, raws, starts, [p.period for p in possessions], teams)
    player = defaultdict(Counter)
    player_team = {}
    team = {t: Counter() for t in teams}
    counts = []
    for p, lineup, numbers in zip(possessions, retro, own):
        off, de = p.offense_team_id, p.defense_team_id
        n_counted = len(numbers)
        counts.append(n_counted)
        team[de]["def_poss"] += 1
        team[off]["off_poss"] += 1
        team[de]["fouls_committed"] += n_counted
        team[off]["fouls_drawn"] += n_counted
        def_set, off_set = lineup[de], lineup[off]
        for person in def_set or ():
            player[person]["def_poss"] += 1
            player_team[person] = de
        for person in off_set or ():
            player[person]["off_poss"] += 1
            player_team[person] = off
        here = set(numbers)
        for number in p.event_action_numbers:
            event, raw = events_by_number[number]
            if raw is None:
                continue
            actor = _pid(raw.get("personId"))
            if number in here:
                if def_set is not None and actor in def_set:
                    player[actor]["fouls_committed"] += 1
                drawer = _pid(raw.get("foulDrawnPersonId"))
                if off_set is not None and drawer in off_set:
                    player[drawer]["fouls_drawn"] += 1
                continue
            if off_set is None or actor not in off_set or event.team_id != off:
                continue
            stats = player[actor]
            if event.kind in ("2pt", "3pt"):
                stats["fga"] += 1
                distance = _shot_distance(raw)
                if distance is not None:
                    stats["fga_distance_known"] += 1
                    stats["fga_rim"] += distance <= RIM_FEET
            elif event.kind == "freethrow" and event.classification != "administrative":
                stats["fta"] += 1
                stats["ftm"] += event.shot_result == "made"
            elif event.kind == "rebound" and event.classification != "administrative":
                stats["reb"] += event.subtype in ("offensive", "defensive")
            elif event.kind == "turnover":
                stats["tov"] += 1
    players = [{"game_id": gid, "date": meta["date"], "person_id": person,
                **{k: stats.get(k, 0) for k in FRAME_COLUMNS["players"][3:]}}
               for person, stats in sorted(player.items()) if person in player_team]
    teams_rows = [{"game_id": gid, "date": meta["date"], "team_id": t,
                   **{k: team[t].get(k, 0) for k in ("def_poss", "off_poss", "fouls_committed", "fouls_drawn")}}
                  for t in teams]
    game_row = {"game_id": gid, "date": meta["date"], "possessions": len(possessions), "fouls": sum(counts),
                "home_fouls": team[home]["fouls_committed"], "away_fouls": team[away]["fouls_committed"]}
    selfcheck = [(gid, int(p.possession_number), c, len(p.counted_foul_action_numbers))
                 for p, c in zip(possessions, counts)]
    return out_rows, players, teams_rows, [game_row], selfcheck


def _canonical_game_id(value) -> str:
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,10}", text):
        raise ReplayError(f"invalid game ID: {text!r}")
    return text.zfill(10)


class verified_snapshot:
    """Copy the archive bytes once into a spooled file, hashing them; refuse unless size and sha256 match."""

    def __init__(self, path: Path, size: int, sha256: str):
        self.path, self.size, self.sha256, self.file = Path(path), int(size), str(sha256), None

    def __enter__(self):
        import tempfile

        digest, total = hashlib.sha256(), 0
        self.file = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        with self.path.open("rb") as source:
            for block in iter(lambda: source.read(1 << 20), b""):
                self.file.write(block)
                digest.update(block)
                total += len(block)
        if total != self.size or digest.hexdigest() != self.sha256:
            self.file.close()
            raise ReplayError(f"{self.path.name} does not match its declared size and sha256")
        self.file.seek(0)
        return self.file

    def __exit__(self, *exc):
        self.file.close()
        return False


def archive_games(stream):
    """Yield (game_id, event rows) one contiguous game at a time from a verified ``.tar.xz`` of event CSVs."""
    import csv
    import tarfile

    seen = set()
    with tarfile.open(fileobj=stream, mode="r|xz") as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith(".csv"):
                continue
            with archive.extractfile(member) as raw:
                reader = csv.DictReader(line.decode("utf-8-sig") for line in raw)
                fields = reader.fieldnames
                if not fields or len(fields) != len(set(fields)) or "gameId" not in fields:
                    raise ReplayError("invalid or duplicate event CSV columns")
                current, records = None, []
                for row in reader:
                    if None in row or any(value is None for value in row.values()):
                        raise ReplayError("malformed event CSV row")
                    gid = _canonical_game_id(row["gameId"])
                    if current is not None and current != gid:
                        yield current, records
                        seen.add(current)
                        records = []
                    if gid in seen:
                        raise ReplayError("noncontiguous or duplicate game in the archive")
                    current = gid
                    records.append({k: (None if v in {"", "NA", "NaN", "nan"} else v) for k, v in row.items()})
                if current is not None:
                    yield current, records
                    seen.add(current)


def archive_task(archive: str, path: str, size: int, sha256: str, games: dict, cohort: str) -> dict:
    """Replay the wanted games of one verified archive (run in a guarded pool worker)."""
    cohort_dir, wanted = Path(cohort), set(games)
    rows = _read_cohort_rows(cohort_dir, archive, wanted)
    states = None  # Stage 1 team_foul_states: refused by foul_guard outside foul_lock (see replay_game)
    out = {"rows": [], "players": [], "teams": [], "games": [], "selfcheck": [], "failures": {}, "seen": []}
    with verified_snapshot(Path(path), size, sha256) as snapshot:
        for gid, actions in archive_games(snapshot):
            if gid not in wanted:
                continue
            if gid in out["seen"]:
                raise ReplayError(f"duplicate game in archive: {gid}")
            out["seen"].append(gid)
            meta = games[gid]
            try:
                result = foul_parser.reconstruct_game(foul_parser.PARSER_VERSION, actions, gid,
                                                      {"home": meta["home_tricode"], "away": meta["away_tricode"]},
                                                      meta["archive_sha256"])
                parts = replay_game(result, meta, rows.get(gid, []), None if states is None else states.get(gid, {}))
            except (ReplayError, ValueError, KeyError, TypeError) as exc:
                out["failures"][gid] = f"{type(exc).__name__}: {exc}"
                continue
            for key, part in zip(("rows", "players", "teams", "games", "selfcheck"), parts):
                out[key].extend(part)
    for gid in sorted(wanted - set(out["seen"])):
        out["failures"][gid] = "included game missing from the archive"
    # DataFrames pickle far more compactly than lists of dicts across the process boundary.
    for key, columns in FRAME_COLUMNS.items():
        out[key] = pd.DataFrame(out[key], columns=list(columns) if columns else None)
    return out


FRAME_COLUMNS = {
    "rows": None,
    "players": ("game_id", "date", "person_id", "def_poss", "off_poss", "fouls_committed", "fouls_drawn", "fga",
                "fga_rim", "fga_distance_known", "fta", "ftm", "reb", "tov"),
    "teams": ("game_id", "date", "team_id", "def_poss", "off_poss", "fouls_committed", "fouls_drawn"),
    "games": ("game_id", "date", "possessions", "fouls", "home_fouls", "away_fouls"),
    "selfcheck": ("game_id", "possession_number", "n_counted", "n_counted_parser"),
}


def check_archives(universe: dict, root: Path) -> None:
    """Every archive the replay will stream is declared, in its manifest and cache, and matches the metadata sha256
    (checked before the final replay's marker; ``replay_archives`` verifies each archive's bytes when streamed)."""
    by_archive = defaultdict(set)
    for gid, meta in universe.items():
        by_archive[meta["archive"]].add(gid)
    for name, games in sorted(by_archive.items()):
        entry = archive_entry(name, root)
        if any(universe[g]["archive_sha256"] != entry["sha256"] for g in games):
            raise ReplayError(f"metadata archive_sha256 differs from the manifest for archive {name}")


def replay_archives(universe: dict, cohort: Path, root: Path, workers: int) -> dict:
    """Run the in-game pass over every universe game; fail closed on any game failure."""
    by_archive = defaultdict(dict)
    for gid, meta in universe.items():
        by_archive[meta["archive"]][gid] = meta
    tasks = []
    for name in sorted(by_archive, key=lambda a: (foul_archives.ARCHIVES[a]["season"],
                                                  foul_archives.ARCHIVES[a]["game_type"])):
        entry = archive_entry(name, root)
        ids = sorted(by_archive[name])
        for gid in ids:
            if by_archive[name][gid]["archive_sha256"] != entry["sha256"]:
                raise ReplayError(f"metadata archive_sha256 differs from the manifest for {gid}")
        for a in range(0, len(ids), CHUNK_GAMES):
            chunk = {g: by_archive[name][g] for g in ids[a:a + CHUNK_GAMES]}
            tasks.append((name, entry["path"], entry["bytes"], entry["sha256"], chunk, str(cohort)))
    parts = {key: [] for key in FRAME_COLUMNS}
    failures = {}
    with ProcessPoolExecutor(max_workers=max(1, min(workers, len(tasks))), initializer=foul_guard.install) as pool:
        futures = [pool.submit(foul_guard.call_guarded, archive_task, *task) for task in tasks]
        for future in futures:
            part = future.result()
            for key in FRAME_COLUMNS:
                parts[key].append(part[key])
            failures.update(part["failures"])
    if failures:
        sample = dict(list(sorted(failures.items()))[:5])
        raise ReplayError(f"{len(failures)} included games failed the replay, e.g. {sample}")
    merged = {key: pd.concat(frames, ignore_index=True) for key, frames in parts.items()}
    if len(merged["rows"]) != len(merged["selfcheck"]):
        raise ReplayError("row and self-check counts differ")
    return merged


# ================================================================================================
# row-level and pre-game features
# ================================================================================================

def context_features(rows: pd.DataFrame) -> pd.DataFrame:
    """game_clock_score and endgame_pressure from the cohort row values (period, clock, score).

    ``late_close`` follows plan_stage5 (missing when the margin is missing); the other endgame
    columns are 0 outside their window and missing inside it when the margin is missing.
    """
    period = rows["period"].astype(float)
    clock = rows["clock"].astype(float)
    margin = -pd.to_numeric(rows["score_difference"], errors="coerce").astype(float)
    regulation = period <= REGULATION_PERIODS
    late = ((period >= REGULATION_PERIODS) & (clock <= LATE_CLOSE_SECONDS)
            & (margin.abs() <= LATE_CLOSE_MARGIN)).astype(float)
    late[clock.isna() | margin.isna()] = np.nan
    window = (period >= REGULATION_PERIODS) & (clock <= ENDGAME_SECONDS)
    trailing = pd.Series(np.where(window, (margin > 0).astype(float), 0.0), index=rows.index)
    trailing[window & margin.isna()] = np.nan
    deficit = np.ceil(margin.clip(lower=0) / POINTS_PER_POSSESSION)
    left = (clock / SECONDS_PER_OWN_POSSESSION).where(window)
    final_shot = (period >= REGULATION_PERIODS) & (clock <= FOUL_UP_3_SECONDS)
    up3 = pd.Series(np.where(final_shot, (margin == -3).astype(float), 0.0), index=rows.index)
    up3[final_shot & margin.isna()] = np.nan
    return pd.DataFrame({
        "game_seconds_left": np.where(regulation, (REGULATION_PERIODS - period) * REGULATION_SECONDS + clock, clock),
        "is_overtime": (~regulation).astype(float), "offense_margin": margin,
        "clock_squared": clock * clock, "margin_squared": margin * margin,
        "endgame_window": window.astype(float), "defense_trailing_late": trailing, "deficit_possessions": deficit,
        "possessions_left_est": left, "deficit_vs_time": deficit - left, "foul_up_3": up3, "late_close": late,
    }, index=rows.index)


def _season_of_date(day: str) -> str:
    year = int(day[:4]) if int(day[5:7]) >= 7 else int(day[:4]) - 1
    return f"{year}-{(year + 1) % 100:02d}"


def schedule_table(meta: dict, cup_finals=CUP_FINALS) -> tuple[dict, dict]:
    """(game, team) -> (rest days capped, season opener) and game -> setting, over every metadata game.

    Previous games are every metadata game plus the NBA Cup finals inside the metadata's date range (rest
    only). A team's first game of a season is an opener and gets the cap (an off-season always exceeds it).
    """
    per_team = defaultdict(list)
    for gid, g in meta.items():
        for t in (g["home_team_id"], g["away_team_id"]):
            if t is not None:
                per_team[t].append((g["date"], gid, g["season"]))
    dates = [g["date"] for g in meta.values()]
    for day, a, b in cup_finals:
        if dates and min(dates) <= day <= max(dates):
            for t in (a, b):
                if t not in per_team:
                    raise ReplayError(f"NBA Cup final {day} names a team absent from the metadata")
                per_team[t].append((day, f"cup_final_{day}_{t}", _season_of_date(day)))
    rest = {}
    for t, games in per_team.items():
        games.sort()
        for n, (day, gid, season) in enumerate(games):
            opener = n == 0 or games[n - 1][2] != season
            if n and (pd.Timestamp(day) - pd.Timestamp(games[n - 1][0])).days == 0:
                raise ReplayError(f"team {t} has two games on {day}")
            if gid.startswith("cup_final_"):
                if opener:
                    raise ReplayError(f"NBA Cup final {day} would be team {t}'s first game of its season")
                continue
            gap = REST_CAP_DAYS if opener else (pd.Timestamp(day) - pd.Timestamp(games[n - 1][0])).days
            rest[(gid, t)] = (float(min(gap, REST_CAP_DAYS)), float(opener))
    series = defaultdict(list)
    for gid, g in meta.items():
        if g["game_type"] == "playoffs":
            series[(g["season"], tuple(sorted((g["home_team_id"], g["away_team_id"]))))].append((g["date"], gid))
    game_number = {}
    for games in series.values():
        for n, (_, gid) in enumerate(sorted(games), 1):
            game_number[gid] = float(n)
    setting = {}
    for gid, g in meta.items():
        start = _season_start(g["season"])
        setting[gid] = {"playoff": float(g["game_type"] == "playoffs"),
                        "playoff_game_number": game_number.get(gid, float("nan")),
                        "era_2021": float(start >= ERA_2021_FIRST_START), "era_2022": float(start >= ERA_2022_FIRST_START),
                        "era_2024b": float(g["date"] >= ERA_2024B_DATE)}
    return rest, setting


# ================================================================================================
# prior-date rates (re-implemented)
# ================================================================================================

_P = ("def_poss", "off_poss", "fouls_committed", "fouls_drawn", "fga", "fga_rim", "fga_distance_known", "fta", "ftm",
      "reb", "usage")
_T = ("def_poss", "off_poss", "fouls_committed", "fouls_drawn")


def _ratio(num: float, den: float, fallback: float) -> float:
    return num / den if den > 0 else fallback


def _shrink(num, den, prior, k):
    return (np.asarray(num, float) + k * prior) / (np.asarray(den, float) + k)


def _by_date(frame: pd.DataFrame, index: dict, id_col: str, cols) -> dict:
    out = {}
    if frame.empty:
        return out
    frame = frame.assign(_i=frame[id_col].map(index))
    for day, part in frame.groupby("date", sort=True):
        summed = part.groupby("_i", sort=True)[list(cols)].sum()
        out[day] = (summed.index.to_numpy(np.int64), summed.to_numpy(float))
    return out


def prior_rate_features(rows: pd.DataFrame, players: pd.DataFrame, teams: pd.DataFrame, games: pd.DataFrame,
                        crews: dict, crews_current: dict | None = None) -> pd.DataFrame:
    """Shrunk prior rates for rows sorted by (date, game_id, possession_number); strictly earlier dates only.

    ``crews`` are the officials of history games (any source); ``crews_current`` (default ``crews``) the
    current game's pre-game crew. ``crew_defense_bias`` signs the crew's home bias toward the defense.
    """
    crews_current = crews if crews_current is None else crews_current
    if not rows["date"].is_monotonic_increasing:
        raise ReplayError("rows must be sorted by date")
    players = players.assign(usage=players["fga"] + USAGE_FTA_WEIGHT * players["fta"] + players["tov"])
    def_lu = np.array([list(x) if isinstance(x, (tuple, list)) else [-1] * 5 for x in rows["def_players"]],
                      dtype=np.int64).reshape(-1, 5)
    off_lu = np.array([list(x) if isinstance(x, (tuple, list)) else [-1] * 5 for x in rows["off_players"]],
                      dtype=np.int64).reshape(-1, 5)
    ids = np.unique(np.concatenate([players["person_id"].to_numpy(np.int64), def_lu.ravel(), off_lu.ravel()]))
    ids = ids[ids > 0]
    p_index = {int(p): i for i, p in enumerate(ids)}
    def_known, off_known = def_lu[:, 0] > 0, off_lu[:, 0] > 0
    def_ix = np.where(def_known[:, None], np.searchsorted(ids, def_lu), 0)
    off_ix = np.where(off_known[:, None], np.searchsorted(ids, off_lu), 0)
    team_ids = sorted(set(teams["team_id"].astype(int)) | set(rows["offense_team_id"].astype(int))
                      | set(rows["defense_team_id"].astype(int)))
    t_index = {t: i for i, t in enumerate(team_ids)}
    off_t = rows["offense_team_id"].map(t_index).to_numpy()
    def_t = rows["defense_team_id"].map(t_index).to_numpy()
    refs = sorted({r for c in crews.values() if c for r in c})
    r_index = {r: i for i, r in enumerate(refs)}

    p_add = _by_date(players, p_index, "person_id", _P)
    t_add = _by_date(teams, t_index, "team_id", _T)
    g_add = {day: part[["possessions", "fouls", "home_fouls", "away_fouls"]].sum().to_numpy(float)
             for day, part in games.groupby("date", sort=True)}
    r_rows = [(g["date"], r_index[r], g["fouls"], g["possessions"], g["home_fouls"] - g["away_fouls"])
              for g in games.to_dict("records") for r in (crews.get(g["game_id"]) or ())]
    r_add = {}
    if r_rows:
        frame = pd.DataFrame(r_rows, columns=["date", "_i", "fouls", "poss", "hm"])
        for day, part in frame.groupby("date", sort=True):
            summed = part.groupby("_i", sort=True)[["fouls", "poss", "hm"]].sum()
            r_add[day] = (summed.index.to_numpy(np.int64), summed.to_numpy(float))

    P = np.zeros((len(ids), len(_P)))
    T = np.zeros((len(team_ids), len(_T)))
    R = np.zeros((len(refs), 3))
    G = np.zeros(4)
    pc = {k: i for i, k in enumerate(_P)}
    names = [c for g, cols in MAIN_GROUPS if g in ("lineup_player_rates", "lineup_profiles", "referee_crew",
                                                   "team_prior_rates") for c in cols]
    out = {c: np.full(len(rows), np.nan) for c in names}
    dates = rows["date"].to_numpy(object)
    gids = rows["game_id"].to_numpy(object)
    toward_defense = 1.0 - 2.0 * pd.to_numeric(rows["offense_home"], errors="raise").to_numpy(float)
    spans = {}
    for i, day in enumerate(dates):
        spans.setdefault(day, [i, i])[1] = i + 1

    def lineup(values, ix, known, how):
        res = np.full(len(ix), np.nan)
        if known.any():
            v = values[ix[known]]
            res[known] = {"sum": v.sum(1), "max": v.max(1), "min": v.min(1), "mean": v.mean(1)}[how]
        return res

    for day in sorted(set(spans) | set(p_add) | set(t_add) | set(g_add) | set(r_add)):
        if day in spans:
            a, b = spans[day]
            tot = P.sum(0)
            col = lambda k: P[:, pc[k]]  # noqa: E731
            commit = _shrink(col("fouls_committed"), col("def_poss"),
                             _ratio(tot[pc["fouls_committed"]], tot[pc["def_poss"]], FIRST_DATE_PLAYER_RATE), K_PLAYER)
            draw = _shrink(col("fouls_drawn"), col("off_poss"),
                           _ratio(tot[pc["fouls_drawn"]], tot[pc["off_poss"]], FIRST_DATE_PLAYER_RATE), K_PLAYER)
            rim = _shrink(col("fga_rim"), col("fga_distance_known"),
                          _ratio(tot[pc["fga_rim"]], tot[pc["fga_distance_known"]], np.nan), K_RIM_FGA)
            ft = _shrink(col("ftm"), col("fta"), _ratio(tot[pc["ftm"]], tot[pc["fta"]], np.nan), K_FTA)
            fta_rate = _shrink(col("fta"), col("off_poss"), _ratio(tot[pc["fta"]], tot[pc["off_poss"]], np.nan),
                               K_PLAYER)
            on_court = col("def_poss") + col("off_poss")
            reb = _shrink(col("reb"), on_court, _ratio(tot[pc["reb"]], tot[pc["def_poss"]] + tot[pc["off_poss"]],
                                                       np.nan), K_PLAYER)
            league_usage = _ratio(tot[pc["usage"]], tot[pc["off_poss"]], np.nan)
            usage = _shrink(col("usage"), col("off_poss"), league_usage, K_PLAYER)
            eligible = col("off_poss") >= STAR_MIN_OFF_POSS
            if eligible.sum() >= STAR_TOP_N and not np.isnan(league_usage):
                threshold = np.sort(usage[eligible])[::-1][STAR_TOP_N - 1]
                star = (eligible & (usage >= threshold)).astype(float)
            else:
                star = np.full(len(ids), np.nan)
            dk, ok, di, oi = def_known[a:b], off_known[a:b], def_ix[a:b], off_ix[a:b]
            for name, values, ix, known, how in (
                    ("def_lineup_commit_sum", commit, di, dk, "sum"), ("def_lineup_commit_max", commit, di, dk, "max"),
                    ("off_lineup_draw_sum", draw, oi, ok, "sum"), ("off_lineup_draw_max", draw, oi, ok, "max"),
                    ("off_lineup_rim_share_mean", rim, oi, ok, "mean"), ("off_lineup_rim_share_max", rim, oi, ok, "max"),
                    ("off_lineup_ft_pct_mean", ft, oi, ok, "mean"), ("off_lineup_ft_pct_min", ft, oi, ok, "min"),
                    ("off_lineup_fta_rate_sum", fta_rate, oi, ok, "sum"),
                    ("def_lineup_reb_share_max", reb, di, dk, "max"), ("off_lineup_reb_share_max", reb, oi, ok, "max"),
                    ("off_lineup_usage_max", usage, oi, ok, "max"),
                    ("off_star", star, oi, ok, "max"), ("def_star", star, di, dk, "max")):
                out[name][a:b] = lineup(values, ix, known, how)
            ttot = T.sum(0)
            t_commit = _shrink(T[:, 2], T[:, 0], _ratio(ttot[2], ttot[0], FIRST_DATE_FOUL_RATE), K_TEAM)
            t_draw = _shrink(T[:, 3], T[:, 1], _ratio(ttot[3], ttot[1], FIRST_DATE_FOUL_RATE), K_TEAM)
            out["def_team_commit_rate"][a:b] = t_commit[def_t[a:b]]
            out["off_team_draw_rate"][a:b] = t_draw[off_t[a:b]]
            rate = _shrink(R[:, 0], R[:, 1], _ratio(G[1], G[0], FIRST_DATE_FOUL_RATE), K_REFEREE)
            bias = _shrink(R[:, 2], R[:, 1], _ratio(G[2] - G[3], G[0], FIRST_DATE_HOME_BIAS), K_REFEREE)
            for gid in dict.fromkeys(gids[a:b]):
                crew = crews_current.get(gid)
                if not crew:
                    continue
                sel = np.flatnonzero(gids[a:b] == gid) + a
                ix = [r_index[r] for r in crew]
                out["crew_rate_mean"][sel] = float(np.mean(rate[ix]))
                out["crew_rate_max"][sel] = float(np.max(rate[ix]))
                out["crew_rate_min"][sel] = float(np.min(rate[ix]))
                out["crew_defense_bias"][sel] = float(np.mean(bias[ix])) * toward_defense[sel]
        # this date's games become history for strictly later dates only
        if day in p_add:
            np.add.at(P, p_add[day][0], p_add[day][1])
        if day in t_add:
            np.add.at(T, t_add[day][0], t_add[day][1])
        if day in g_add:
            G += g_add[day]
        if day in r_add:
            np.add.at(R, r_add[day][0], r_add[day][1])
    return pd.DataFrame(out, index=rows.index)


def build_feature_table(replayed: dict, meta: dict) -> pd.DataFrame:
    """Keys + MAIN_FEATURES + team ids for every replayed row."""
    rows = replayed["rows"].sort_values(["date", "game_id", "possession_number"], kind="mergesort").reset_index(drop=True)
    if rows.duplicated(["game_id", "possession_number"]).any():
        raise ReplayError("duplicate replayed rows")
    players, teams, games = replayed["players"], replayed["teams"], replayed["games"]
    crews = {gid: meta[gid]["crew"] for gid in meta}
    current = dict(crews)  # CURRENT_CREW_RULE: the metadata crew of the game (empty when unknown)
    rates = prior_rate_features(rows, players, teams, games, crews, current)
    context = context_features(rows)
    rest, setting = schedule_table(meta)
    sched = {}
    for side, col in (("off", "offense_team_id"), ("def", "defense_team_id")):
        pairs = [rest[(g, int(t))] for g, t in zip(rows["game_id"], rows[col])]
        sched[f"{side}_rest_days"] = np.array([p[0] for p in pairs])
        sched[f"{side}_season_opener"] = np.array([p[1] for p in pairs])
        sched[f"{side}_b2b"] = np.where(np.isnan(sched[f"{side}_rest_days"]), np.nan,
                                        (sched[f"{side}_rest_days"] == 1).astype(float))
    for col in ("playoff", "playoff_game_number", "era_2021", "era_2022", "era_2024b"):
        sched[col] = np.array([setting[g][col] for g in rows["game_id"]])
    sched = pd.DataFrame(sched, index=rows.index)
    table = pd.concat([rows, context, rates, sched], axis=1)
    table["prev_end"] = pd.Categorical(table["prev_end"], categories=list(PREV_END))
    if table["prev_end"].isna().any():
        raise ReplayError("prev_end outside its declared categories")
    for col in MAIN_FEATURES:
        if col != "prev_end":
            table[col] = table[col].astype(float)
    return table[list(FEATURE_TABLE_COLUMNS)].copy()


def feature_digest(table: pd.DataFrame) -> str:
    """sha256 over rows sorted by key and columns sorted by name (floats as little-endian f8)."""
    table = table.sort_values(["game_id", "possession_number"], kind="mergesort").reset_index(drop=True)
    h = hashlib.sha256()
    for col in sorted(table.columns):
        h.update(col.encode() + b"\x00")
        s = table[col]
        if pd.api.types.is_numeric_dtype(s) and not isinstance(s.dtype, pd.CategoricalDtype):
            h.update(np.ascontiguousarray(s.to_numpy(float, na_value=np.nan), dtype="<f8").tobytes())
        else:
            h.update("\x1f".join("\x00" if pd.isna(v) else str(v) for v in s.tolist()).encode())
        h.update(b"\x1e")
    return h.hexdigest()


def crosscheck_features(table: pd.DataFrame, other_path: Path) -> dict:
    """Diagnostic only: per-column agreement with another feature table.

    ``other_path`` is a Stage 2 feature directory (its table is locked per season, so the replayed seasons
    are read through ``foul_lock.load_locked_frame``, which refuses a locked season) or a pickle file.
    """
    other_path = Path(other_path)
    if other_path.is_dir():
        seasons = sorted(set(table["season"].astype(str)))
        other = foul_lock.load_locked_frame(other_path, "features", seasons,
                                            purpose=f"{REPLAY_VERSION} diagnostic feature cross-check")
        sha = _sha256_file(other_path / "locked" / "features" / "manifest.json")
    else:
        other = pd.read_pickle(other_path)
        sha = _sha256_file(other_path)
    keys = ["game_id", "possession_number"]
    other = other.assign(game_id=other["game_id"].astype(str), possession_number=other["possession_number"].astype(int))
    merged = table.merge(other, on=keys, how="inner", suffixes=("", "__other"), validate="1:1")
    report = {"file": str(other_path), "sha256": sha, "rows_replay": int(len(table)),
              "rows_other": int(len(other)), "rows_matched": int(len(merged)), "columns": {}}
    for col in MAIN_FEATURES:
        if f"{col}__other" not in merged.columns:
            report["columns"][col] = "absent from the other table"
            continue
        a, b = merged[col], merged[f"{col}__other"]
        if col in CATEGORICAL_MAIN:
            equal = a.astype(str).to_numpy() == b.astype(str).to_numpy()
            report["columns"][col] = {"share_equal": float(equal.mean()) if len(equal) else None}
            continue
        x = a.to_numpy(float)
        y = pd.to_numeric(b, errors="coerce").to_numpy(float)
        both = np.isnan(x) & np.isnan(y)
        close = both | (np.abs(x - y) <= 1e-9 * np.maximum(1.0, np.abs(y)))
        finite = ~np.isnan(x) & ~np.isnan(y)
        report["columns"][col] = {"share_equal": float(close.mean()) if len(close) else None,
                                  "nan_mismatch": int((np.isnan(x) != np.isnan(y)).sum()),
                                  "max_abs_diff": float(np.max(np.abs(x[finite] - y[finite]))) if finite.any() else 0.0}
    return report


# ================================================================================================
# configuration
# ================================================================================================

def resolve_config(obj) -> dict:
    """The frozen main-model configuration {family, params, n_iter, calibration, ...}.

    Accepted: the freeze manifest (its ``main_model`` block), a ``foul_model`` model sidecar (``main.json``), or a
    mapping with ``family`` at top level or under one of ``CONFIG_CONTAINERS``; ``params`` (mapping); the iteration
    count under one of ``N_ITER_KEYS``; ``calibration`` (None, ``{"a", "b"}`` (the frozen Platt map), ``{"method":
    "none"}`` or ``{"method": "platt", "intercept", "slope"}``). Declared ``features``, ``design`` (the prev_end
    encoding), ``threads`` and ``fixed`` learner settings must equal the replay's own declarations (fail closed).
    """
    if not isinstance(obj, dict):
        raise ReplayError("configuration must be a JSON object")
    if isinstance(obj.get("main_model"), dict):
        found = obj["main_model"]
    else:
        found = obj if "family" in obj else next((obj[k] for k in CONFIG_CONTAINERS
                                                  if isinstance(obj.get(k), dict) and "family" in obj[k]), None)
    if found is None:
        raise ReplayError("configuration has no 'family' (main_model block, top level or a known container)")
    family = FAMILIES.get(str(found["family"]).strip().lower())
    if family is None:
        raise ReplayError(f"unknown learner family {found['family']!r}")
    params = found.get("params", found.get("hyperparameters"))
    if not isinstance(params, dict):
        raise ReplayError("configuration lacks a params mapping")
    present = [k for k in N_ITER_KEYS if found.get(k) is not None]
    if len(present) > 1 and len({int(found[k]) for k in present}) > 1:
        raise ReplayError(f"conflicting iteration counts {[found[k] for k in present]}")
    n_iter = int(found[present[0]]) if present else None
    if n_iter is not None and n_iter < 1:
        raise ReplayError("iteration count must be positive")
    calibration = _resolve_calibration(found.get("calibration"))
    features = found.get("features")
    if features is not None and list(features) != list(MAIN_FEATURES):
        raise ReplayError("configuration features differ from the replay's MAIN_FEATURES (spec drift)")
    design = found.get("design")
    if design is not None and list(design) != design_columns(MAIN_FEATURES):
        raise ReplayError("the frozen design columns (prev_end encoding) differ from the replay's")
    threads = found.get("threads")
    if isinstance(threads, dict):
        declared = (threads.get("threadpool_limits"), threads.get("lightgbm_num_threads"))
        if any(v is not None and int(v) != THREADS for v in declared):
            raise ReplayError(f"the frozen thread settings {declared} differ from the replay's {THREADS}")
    own_fixed = HGB_FIXED if family == "hgb" else LGBM_FIXED
    fixed = found.get("fixed", found.get("fixed_params"))
    if fixed is not None and dict(fixed) != own_fixed:
        raise ReplayError("the frozen fixed learner settings differ from the replay's declarations (spec drift)")
    return {"family": family, "params": dict(params), "n_iter": n_iter, "calibration": calibration,
            "features": MAIN_FEATURES, "fixed_params": dict(own_fixed),
            "fixed_params_checked": fixed is not None, "design_checked": design is not None}


def _resolve_calibration(value) -> dict:
    """{"method": "none"} or {"method": "platt", "intercept": a, "slope": b} (the frozen Platt map).

    Accepts None (no recalibration), a ``foul_model`` map ``{"a", "b"}``, a method string, ``{"method": ...}`` with
    ``intercept``/``slope`` or a nested ``platt``/``map`` mapping, or a calibration decision with ``map``.
    """
    if value is None:
        return {"method": "none"}
    if isinstance(value, str):
        value = {"method": value}
    if not isinstance(value, dict):
        raise ReplayError("calibration must be null, a string or a mapping")
    nested = next((value[k] for k in ("platt", "map") if isinstance(value.get(k), dict)), None)
    source = nested or value
    if "a" in source and "b" in source:
        source = {"intercept": source["a"], "slope": source["b"]}
    method = value.get("method")
    if method is None:
        method = "platt" if ("intercept" in source and "slope" in source) else "none"
    method = str(method).strip().lower()
    if method not in ("none", "platt"):
        raise ReplayError(f"unknown calibration method {method!r}")
    if method == "none":
        return {"method": "none"}
    a, b = source.get("intercept"), source.get("slope")
    if a is None or b is None:
        raise ReplayError("the frozen Platt map needs both coefficients")
    return {"method": "platt", "intercept": float(a), "slope": float(b)}


# ================================================================================================
# models
# ================================================================================================

def reference_design(table: pd.DataFrame) -> np.ndarray:
    numeric = table[list(REFERENCE_NUMERIC)].to_numpy(float)
    return np.hstack([numeric, np.isnan(numeric).astype(float), table[list(REFERENCE_TEAMS)].to_numpy(float)])


def fit_reference(table: pd.DataFrame, y: np.ndarray):
    """plan_stage5 context logistic, re-implemented: impute/scale numeric + indicators, one-hot teams."""
    from sklearn.compose import ColumnTransformer
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    width = 2 * len(REFERENCE_NUMERIC)
    pipe = Pipeline([
        ("columns", ColumnTransformer([
            ("numeric", Pipeline([("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
                                  ("scale", StandardScaler())]), list(range(width))),
            ("teams", OneHotEncoder(handle_unknown="ignore", sparse_output=False),
             list(range(width, width + len(REFERENCE_TEAMS))))])),
        ("logistic", LogisticRegression(C=REFERENCE_C, solver="lbfgs", max_iter=REFERENCE_MAX_ITER,
                                        random_state=REFERENCE_RANDOM_STATE))])
    if len(np.unique(y)) != 2:
        raise ReplayError("single-class training data for the reference")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ConvergenceWarning)
        pipe.fit(reference_design(table), y)
    if any(issubclass(w.category, ConvergenceWarning) for w in caught):
        raise ReplayError("reference logistic did not converge")
    return pipe


def predict_reference(pipe, table: pd.DataFrame) -> np.ndarray:
    return pipe.predict_proba(reference_design(table))[:, 1]


def encode_prev_end(values) -> np.ndarray:
    """PREV_END position codes as floats; a missing or undeclared category fails closed."""
    codes = pd.Series(values, dtype=object).map({c: float(i) for i, c in enumerate(PREV_END)})
    if codes.isna().any():
        raise ReplayError("prev_end outside its declared categories")
    return codes.to_numpy(float)


def design_columns(features=MAIN_FEATURES) -> list[str]:
    """Tree design columns: prev_end replaced, at its position, by one indicator per PREV_END category."""
    out = []
    for col in features:
        out.extend([f"prev_end={c}" for c in PREV_END] if col in CATEGORICAL_MAIN else [col])
    return out


def main_design(table: pd.DataFrame, features=MAIN_FEATURES) -> np.ndarray:
    """float64 design matrix of ``features`` (``design_columns`` order); prev_end as 0/1 indicators."""
    columns = []
    for col in features:
        if col in CATEGORICAL_MAIN:
            codes = encode_prev_end(table[col])
            columns.extend((codes == i).astype(float) for i in range(len(PREV_END)))
        else:
            columns.append(table[col].to_numpy(float))
    return np.column_stack(columns) if columns else np.empty((len(table), 0))


def _hgb(config: dict, n_iter: int, **extra):
    from sklearn.ensemble import HistGradientBoostingClassifier

    settings = {**config["fixed_params"], **config["params"], "max_iter": int(n_iter), "early_stopping": False}
    settings.update(extra)
    return HistGradientBoostingClassifier(**settings)


def _lgbm_params(config: dict) -> dict:
    return {**config["fixed_params"], **config["params"]}


def holdout_games(games: np.ndarray) -> np.ndarray:
    """Row mask of the early-stopping holdout: the first max(1, floor(0.1 n + 0.5)) (at most n - 1) games of
    default_rng([SEED, 11]).permutation over the n distinct games sorted by id."""
    unique, inverse = np.unique(np.asarray(games).astype(str), return_inverse=True)
    if len(unique) < 2:
        raise ReplayError("the early-stopping holdout needs at least two games")
    size = min(len(unique) - 1, max(1, math.floor(EARLY_STOP_HOLDOUT_SHARE * len(unique) + 0.5)))
    held = np.zeros(len(unique), dtype=bool)
    held[np.random.default_rng(list(EARLY_STOP_STREAM)).permutation(len(unique))[:size]] = True
    return held[inverse.reshape(-1)]


def select_iterations_dev(x: np.ndarray, y: np.ndarray, games: np.ndarray, config: dict) -> dict:
    """Development fallback only (no frozen n*): early stopping on the declared game holdout (patience 50, cap
    3000); n* = 1 + the first minimum of the holdout losses."""
    from threadpoolctl import threadpool_limits

    val = holdout_games(games)
    if config["family"] == "hgb":
        model = _hgb(config, EARLY_STOP_MAX_ITER, early_stopping=True)
        with threadpool_limits(limits=THREADS):
            model.fit(x[~val], y[~val], X_val=x[val], y_val=y[val])
        losses = -np.asarray(model.validation_score_, dtype=float)[1:]
    else:
        import lightgbm as lgb

        train = lgb.Dataset(x[~val], y[~val])
        record: dict = {}
        lgb.train(_lgbm_params(config), train, num_boost_round=EARLY_STOP_MAX_ITER,
                  valid_sets=[lgb.Dataset(x[val], y[val], reference=train)], valid_names=["holdout"],
                  callbacks=[lgb.early_stopping(EARLY_STOP_PATIENCE, first_metric_only=True, verbose=False,
                                                min_delta=0.0), lgb.record_evaluation(record)])
        losses = np.asarray(record["holdout"]["binary_logloss"], dtype=float)
    if not len(losses):
        raise ReplayError("early stopping recorded no holdout loss")
    best = int(np.argmin(losses)) + 1
    return {"n_iter": best, "holdout_games": int(len(set(np.asarray(games)[val]))), "holdout_rows": int(val.sum())}


def fit_main(x: np.ndarray, y: np.ndarray, config: dict, n_iter: int | None = None):
    n_iter = int(config["n_iter"] if n_iter is None else n_iter)
    if config["family"] == "hgb":
        from threadpoolctl import threadpool_limits

        model = _hgb(config, n_iter)
        with threadpool_limits(limits=THREADS):
            model.fit(x, y)
        return ("hgb", model, n_iter)
    import lightgbm as lgb

    booster = lgb.train(_lgbm_params(config), lgb.Dataset(x, y), num_boost_round=n_iter)
    return ("lightgbm", booster, n_iter)


def predict_main(model, x: np.ndarray) -> np.ndarray:
    kind, fitted, n_iter = model
    if kind == "hgb":
        from threadpoolctl import threadpool_limits

        with threadpool_limits(limits=THREADS):
            return fitted.predict_proba(x)[:, 1]
    return np.asarray(fitted.predict(x, num_iteration=n_iter, num_threads=THREADS), dtype=float)


# ================================================================================================
# metrics, bootstrap, decision (own code)
# ================================================================================================

def clip(p) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=float), CLIP, 1 - CLIP)


def row_log_loss(y, p) -> np.ndarray:
    y, p = np.asarray(y, dtype=float), clip(p)
    return -(y * np.log(p) + (1 - y) * np.log1p(-p))


def mcfadden(y, p, base_rate: float) -> float:
    """1 - LL(model) / LL(constant training base rate), both on the same rows."""
    return float(1 - row_log_loss(y, p).mean() / row_log_loss(y, np.full(len(y), base_rate)).mean())


def roc_auc(y, p) -> float:
    y, p = np.asarray(y, dtype=int), np.asarray(p, dtype=float)
    ranks = pd.Series(p).rank(method="average").to_numpy()
    n1, n0 = int(y.sum()), int(len(y) - y.sum())
    if n1 == 0 or n0 == 0:
        return float("nan")
    return float((ranks[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def _logit(p):
    p = clip(p)
    return np.log(p) - np.log1p(-p)


def calibration_fit(y, p, era) -> tuple[float, float | None, float, str | None]:
    """(a, c, b, note) of the unpenalized logistic regression y ~ a + c * era + b * logit(clip(p)) by IRLS (the
    declared calibration statistic, own code: at most 100 Newton steps, converged when every step is below 1e-12).
    With a constant ``era`` (the development split) the era term is not identified: (a, None, b) from y ~ a + b
    logit(p), with a note."""
    y, era = np.asarray(y, dtype=float), np.asarray(era, dtype=float)
    if era.min() == era.max():
        a, b = platt_fit(y, p)
        return a, None, b, "era_2024b constant on these rows (development split): y ~ a + b logit(p)"
    x = np.column_stack([np.ones(len(y)), era, _logit(p)])
    beta = np.zeros(3)
    for _ in range(100):
        q = 1 / (1 + np.exp(-(x @ beta)))
        step = np.linalg.solve(x.T @ (x * (q * (1 - q))[:, None]), x.T @ (y - q))
        beta += step
        if np.max(np.abs(step)) < 1e-12:
            return float(beta[0]), float(beta[1]), float(beta[2]), None
    raise ReplayError("the calibration fit did not converge")


def platt_fit(y, p) -> tuple[float, float]:
    """Unpenalized logistic regression of y on logit(p) by Newton-Raphson: (intercept, slope)."""
    x = np.column_stack([np.ones(len(p)), _logit(p)])
    beta = np.zeros(2)
    y = np.asarray(y, dtype=float)
    for _ in range(100):
        q = 1 / (1 + np.exp(-(x @ beta)))
        step = np.linalg.solve(x.T @ (x * (q * (1 - q))[:, None]), x.T @ (y - q))
        beta += step
        if np.max(np.abs(step)) < 1e-12:
            return float(beta[0]), float(beta[1])
    raise ReplayError("logistic recalibration did not converge")


def platt_apply(p, intercept: float, slope: float) -> np.ndarray:
    """The Platt map sigmoid(a + b logit(clip(p))) (the era term c is never applied)."""
    return 1 / (1 + np.exp(-(intercept + slope * _logit(p))))


def paired_bootstrap(game_ids, delta, seed: int, k: int, resamples: int = RESAMPLES) -> dict:
    """Whole-game percentile bootstrap of the possession-weighted mean paired difference.

    Games sorted by id; ``rng = default_rng([seed, k])``; one ``rng.integers(n_games, size=(resamples,
    n_games))`` draw; per draw, resampled game sums / resampled game possession counts; numpy linear
    quantiles at (1 - CONFIDENCE) / 2 and 1 - (1 - CONFIDENCE) / 2.
    """
    frame = pd.DataFrame({"g": np.asarray(game_ids, dtype=object), "d": np.asarray(delta, dtype=float)})
    grouped = frame.groupby("g", sort=True)["d"].agg(["sum", "count"])
    sums, counts = grouped["sum"].to_numpy(), grouped["count"].to_numpy(float)
    rng = np.random.default_rng([seed, k])
    draws = rng.integers(len(sums), size=(resamples, len(sums)))
    stats = sums[draws].sum(1) / counts[draws].sum(1)
    alpha = (1 - CONFIDENCE) / 2
    lo, hi = np.quantile(stats, [alpha, 1 - alpha])
    return {"mean": float(sums.sum() / counts.sum()), "ci95": [float(lo), float(hi)], "games": int(len(sums)),
            "resamples": int(resamples), "seed": [int(seed), int(k)]}


def season_conditions(skill: float, interval) -> dict:
    return {"statistical": bool(interval[1] < 0), "practical": bool(skill >= BAR_SKILL)}


def decide(per_season: list[dict]) -> str:
    """PROPOSED_BAR.md categories over the evaluation seasons (each dict: statistical, practical); on the final
    split these are the two test seasons."""
    if not per_season:
        raise ReplayError("no evaluation season")
    stat = [s["statistical"] for s in per_season]
    if all(stat) and all(s["practical"] for s in per_season):
        return "useful"
    if all(stat):
        return "real_but_below_bar"
    if not any(stat):
        return "unsupported"
    return "inconclusive"


# ================================================================================================
# comparison with the runner
# ================================================================================================

_CATEGORY_ALIASES = {"useful": "useful", "real but below the bar": "real_but_below_bar",
                     "real_but_below_bar": "real_but_below_bar", "real_below_bar": "real_but_below_bar",
                     "real but below bar": "real_but_below_bar", "unsupported": "unsupported",
                     "inconclusive": "inconclusive"}
_SKILL_KEYS = ("mcfadden", "mcfadden_skill", "skill", "mcfadden_model")
_INTERVAL_KEYS = ("delta_interval_95", "delta_log_loss_ci95", "delta_ci95", "ci95", "interval")
_DELTA_KEYS = ("delta_log_loss", "paired_delta_log_loss", "delta")


def normalize_category(value) -> str:
    key = re.sub(r"[\s\-]+", " ", str(value).strip().lower()).replace("_", " ")
    for alias, category in _CATEGORY_ALIASES.items():
        if key == alias.replace("_", " "):
            return category
    raise ReplayError(f"unknown decision category {value!r}")


def _first(mapping: dict, keys):
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _season_summary(entry: dict) -> dict:
    if isinstance(entry.get("bar"), dict):          # foul_runner per-season primary step: numbers under "bar"
        entry = {**entry, **entry["bar"]}
    skill = _first(entry, _SKILL_KEYS)
    interval = _first(entry, _INTERVAL_KEYS)
    delta = _first(entry, _DELTA_KEYS)
    if interval is None and isinstance(delta, dict):
        interval = _first(delta, ("ci95", "interval", "ci"))
        if interval is None and "lo" in delta and "hi" in delta:
            interval = [delta["lo"], delta["hi"]]
    if isinstance(skill, dict):
        skill = _first(skill, ("model", "value", "mcfadden"))
    if skill is None or interval is None or len(interval) != 2:
        raise ReplayError(f"runner season entry lacks McFadden skill or a two-sided interval: {sorted(entry)}")
    return {"mcfadden": float(skill), "ci95": [float(interval[0]), float(interval[1])]}


def normalize_runner_results(objects) -> dict:
    """{"seasons": {season: {mcfadden, ci95}}, "decision": category or None} from runner output(s).

    Each object may hold ``seasons`` / ``per_season`` (mapping season -> entry, or a list of entries
    with ``season``), or be one season's receipt (``season`` plus the entry fields, or nested under
    ``bar`` as foul_runner's primary step writes them). The decision is read from ``decision`` /
    ``category`` when present (foul_runner's decision hook: ``category`` plus ``seasons`` with ``skill``
    and ``delta_interval_95``).
    """
    seasons, decision = {}, None
    for obj in objects:
        if not isinstance(obj, dict):
            raise ReplayError("runner result must be a JSON object")
        block = obj.get("seasons", obj.get("per_season"))
        entries = []
        if isinstance(block, dict):
            entries = [(s, e) for s, e in block.items()]
        elif isinstance(block, list):
            entries = [(e.get("season"), e) for e in block]
        elif "season" in obj:
            entries = [(obj["season"], obj)]
        for season, entry in entries:
            if not season or not isinstance(entry, dict):
                raise ReplayError("runner season entry without a season label")
            if season in seasons:
                raise ReplayError(f"runner results give season {season} twice")
            seasons[str(season)] = _season_summary(entry)
        value = _first(obj, ("decision", "category"))
        if isinstance(value, dict):
            value = _first(value, ("category", "decision"))
        if value is not None:
            category = normalize_category(value)
            if decision is not None and decision != category:
                raise ReplayError("runner results disagree on the decision")
            decision = category
    if not seasons:
        raise ReplayError("runner results hold no season")
    return {"seasons": seasons, "decision": decision}


def _within(diff: float, tolerance: float) -> bool:
    return bool(abs(diff) <= tolerance + FLOAT_SLACK)


def compare_with_runner(replay: dict, runner: dict, skill_tol: float = SKILL_TOLERANCE,
                        interval_tol: float = INTERVAL_TOLERANCE) -> dict:
    """Declared agreement: same category; per season |d skill| <= 0.002 and both endpoints within 0.0005.

    ``replay``/``runner`` are {"seasons": {season: {mcfadden, ci95}}, "decision": category}. A season
    present in one but not the other is a disagreement. The categories are compared once the replay has one (both
    test seasons replayed): then a missing or different runner decision is a disagreement. Before that (a single
    test season, or the development split, where no category is defined) the decision is reported as not compared.
    """
    seasons = sorted(set(replay["seasons"]) | set(runner["seasons"]))
    out, ok = {}, True
    for season in seasons:
        a, b = replay["seasons"].get(season), runner["seasons"].get(season)
        if a is None or b is None:
            out[season] = {"ok": False, "reason": "season missing from " + ("replay" if a is None else "runner")}
            ok = False
            continue
        d_skill = a["mcfadden"] - b["mcfadden"]
        d_lo, d_hi = a["ci95"][0] - b["ci95"][0], a["ci95"][1] - b["ci95"][1]
        checks = {"skill": _within(d_skill, skill_tol), "ci_lo": _within(d_lo, interval_tol),
                  "ci_hi": _within(d_hi, interval_tol)}
        out[season] = {"replay": a, "runner": b, "diff": {"mcfadden": d_skill, "ci_lo": d_lo, "ci_hi": d_hi},
                       "checks": checks, "ok": all(checks.values())}
        ok &= out[season]["ok"]
    if replay.get("decision") is None:
        same, compared = None, False
    else:
        same, compared = runner.get("decision") is not None and runner["decision"] == replay["decision"], True
    return {"tolerances": {"mcfadden": skill_tol, "interval_endpoint": interval_tol, "float_slack": FLOAT_SLACK},
            "seasons": out, "decision": {"replay": replay.get("decision"), "runner": runner.get("decision"),
                                         "same": same, "compared": compared},
            "agree": bool(ok and (same if compared else True))}


# ================================================================================================
# run
# ================================================================================================

def _module_hashes() -> dict:
    import whistle_research

    here = Path(whistle_research.__file__).resolve().parent
    names = ("foul_archives", "foul_guard", "foul_lock", "foul_parser", "possessions", "features", "reconcile",
             "sources", "audit", "metrics")
    out = {n: _sha256_file(here / f"{n}.py") for n in names if (here / f"{n}.py").is_file()}
    out["replay.py"] = _sha256_file(Path(__file__).resolve())
    return out


def _environment() -> dict:
    import sklearn

    env = {"python": platform.python_version(), "platform": platform.platform(), "numpy": np.__version__,
           "pandas": pd.__version__, "scikit_learn": sklearn.__version__,
           "dyld_fallback_library_path": os.environ.get("DYLD_FALLBACK_LIBRARY_PATH")}
    try:
        import lightgbm

        env["lightgbm"] = lightgbm.__version__
    except (ImportError, OSError):
        env["lightgbm"] = None
    return env


def _universe(meta: dict, included: set, last: str) -> dict:
    """Every included game through season ``last`` (prior rates need every earlier game)."""
    return {g: m for g, m in meta.items() if g in included and m["season"] <= last}


def run(args) -> dict:
    started = time.time()
    timing = {}
    split = SPLITS[args.split]
    seasons_scored = tuple(args.season or split.evaluate)
    if not seasons_scored or set(seasons_scored) - set(split.evaluate) or len(set(seasons_scored)) != len(seasons_scored):
        raise ReplayError(f"--season must name distinct evaluation seasons of the {split.name} split {split.evaluate}")
    out_dir = Path(args.output)
    if out_dir.exists():
        raise ReplayError("output exists; choose a new directory")
    assert_independent("start")
    target_seasons = tuple(sorted(set(split.train) | set(seasons_scored) | set(split.tune_train)
                                  | {split.tune_evaluate}))
    if args.feature_crosscheck and not set(target_seasons) <= set(foul_archives.DEVELOPMENT):
        raise ReplayError("--feature-crosscheck is a development diagnostic (development seasons only)")
    preconditions, config_source, verification = None, None, None
    if split.name == "final":
        if args.config is not None:
            raise ReplayError("the final replay reads its configuration from the verified freeze manifest only "
                              "(no --config)")
        outside = final_input_problems(args)
        if outside:
            raise ReplayError(f"the final replay reads inputs from this checkout only: {outside}")
        # Fail fast: a locked season refuses here, in the child, before any archive is read or target derived.
        verification = final_verification(seasons_scored, target_seasons, args.targets)
        lock_check = verification.pop("lock_check")
        config_source, config = frozen_config(verification["manifest_sha256"])
    else:
        if args.config is not None:
            config_source = {"path": str(args.config), "sha256": _sha256_file(args.config)}
            config = resolve_config(json.loads(Path(args.config).read_text(encoding="utf-8")))
        else:
            config = resolve_config(DEV_FALLBACK_CONFIG)
        lock_check = locked_targets(args.targets, target_seasons, f"{REPLAY_VERSION} lock check", check_only=True)
    if split.name == "final" and config["n_iter"] is None:
        raise ReplayError("the frozen configuration lacks an iteration count")
    if config["family"] == "lightgbm":
        ensure_lightgbm_runtime()  # main() already re-executed before any marker; here it only imports
    assert_independent("after the lock check")
    runner = None
    if args.runner_results:
        runner = normalize_runner_results([json.loads(Path(p).read_text(encoding="utf-8"))
                                           for p in args.runner_results])
    prior = _prior_seasons(args.prior_receipt, split, config_source) if args.prior_receipt else {}
    if split.name == "final":  # before the marker: inputs that cannot be compared would use up the single replay
        unusable = final_comparison_problems(runner, seasons_scored, prior, split)
        if unusable:
            raise ReplayError(f"the final replay cannot compare with these runner results (spec 10P agreement): "
                              f"{unusable}")

    cohort, metadata, root = Path(args.cohort), Path(args.metadata), Path(args.root)
    inputs = {"cohort": str(cohort), "metadata": str(metadata), "cohort_files_sha256": verify_cohort(cohort, metadata)}
    meta = read_metadata(metadata)
    universe = _universe(meta, included_games(cohort / "cohort_ledger.csv"), max(target_seasons))
    check_archives(universe, root)
    out_dir.mkdir(parents=True)
    if verification is not None:  # every check passed: the single replay of each season starts here
        preconditions = {**verification, "markers": create_markers(seasons_scored, verification)}
    timing["inputs_seconds"] = round(time.time() - started, 1)

    t0 = time.time()
    replayed = replay_archives(universe, cohort, root, args.workers)
    table = build_feature_table(replayed, meta)
    timing["features_seconds"] = round(time.time() - t0, 1)
    table.to_pickle(out_dir / "replay_features.pkl")
    digest = feature_digest(table)
    crosscheck = crosscheck_features(table, Path(args.feature_crosscheck)) if args.feature_crosscheck else None

    # Own targets (counted defensive fouls re-derived from the raw events), then the row-by-row cross-check.
    check = replayed["selfcheck"].assign(game_id=lambda f: f["game_id"].astype(str),
                                         possession_number=lambda f: f["possession_number"].astype(int))
    data = table[table["season"].isin(target_seasons)].merge(check, on=["game_id", "possession_number"], how="left",
                                                             validate="1:1")
    if data["n_counted"].isna().any():
        raise ReplayError("replayed rows without an own target")
    data["y_any"] = (data["n_counted"] > 0).astype(int)
    parser_differences = int((data["n_counted"] != data["n_counted_parser"]).sum())
    assert_independent("before load_targets")
    loaded_before_targets = loaded_forbidden_modules()
    loaded = locked_targets(args.targets, target_seasons, f"{REPLAY_VERSION} cross-check of its own targets "
                                                          f"({split.name} split)")
    assert_independent("after load_targets")
    targets = loaded["frame"]
    targets = targets.assign(game_id=targets["game_id"].astype(str),
                             possession_number=targets["possession_number"].astype(int))
    targets = targets[targets["season"].astype(str).isin(target_seasons)]
    joined = data[["game_id", "possession_number", "y_any"]].merge(
        targets[["game_id", "possession_number", "y_any"]].rename(columns={"y_any": "y_loaded"}),
        on=["game_id", "possession_number"], how="outer", validate="1:1", indicator=True)
    unmatched = int((joined["_merge"] != "both").sum())
    both = joined[joined["_merge"] == "both"]
    target_mismatches = int((both["y_any"].astype(int) != both["y_loaded"].astype(int)).sum())
    if unmatched or target_mismatches:
        raise ReplayError(f"own targets disagree with foul_lock.load_targets: {target_mismatches} differing rows, "
                          f"{unmatched} rows on one side only")

    t0 = time.time()
    fitted = fit_and_score(data, split, config, seasons_scored, args.bootstrap_seed)
    timing["models_seconds"] = round(time.time() - t0, 1)
    per_season = fitted["seasons"]
    summary = {s: {"mcfadden": per_season[s]["mcfadden_model"], "ci95": per_season[s]["delta_log_loss"]["ci95"],
                   **season_conditions(per_season[s]["mcfadden_model"], per_season[s]["delta_log_loss"]["ci95"])}
               for s in seasons_scored}
    combined = {**prior, **summary}
    # The bar decision is defined over the two test seasons: final split only, once both are available.
    decision = (decide([combined[s] for s in split.evaluate])
                if split.name == "final" and set(split.evaluate) <= set(combined) else None)
    replay_summary = {"seasons": summary, "decision": decision}
    comparison = compare_with_runner(replay_summary, runner) if runner is not None else None
    timing["total_seconds"] = round(time.time() - started, 1)
    receipt = {
        "version": REPLAY_VERSION, "spec": SPEC_ID, "split": asdict(split), "seasons_scored": list(seasons_scored),
        "inputs": {**inputs, "root": str(root), "targets": str(args.targets), "config": config_source,
                   "runner_results": [{"path": str(p), "sha256": _sha256_file(Path(p))}
                                      for p in (args.runner_results or [])],
                   "prior_receipt": (None if not args.prior_receipt else
                                     {"path": str(args.prior_receipt), "sha256": _sha256_file(args.prior_receipt)})},
        "config": {**config, "source": "frozen" if config_source else "dev_fallback"},
        "iterations": fitted["iterations"], "calibration": fitted["calibration"],
        "constants": {"skill_tolerance": SKILL_TOLERANCE, "interval_tolerance": INTERVAL_TOLERANCE,
                      "float_slack": FLOAT_SLACK, "threads": THREADS, "bar_skill": BAR_SKILL,
                      "confidence": CONFIDENCE, "resamples": RESAMPLES, "bootstrap_seed": args.bootstrap_seed,
                      "season_key_rule": SEASON_KEY_RULE, "clip": CLIP, "reference_c": REFERENCE_C,
                      "reference_max_iter": REFERENCE_MAX_ITER, "hgb_fixed": HGB_FIXED, "lightgbm_fixed": LGBM_FIXED,
                      "counted_foul_subtypes": sorted(COUNTED_FOUL_SUBTYPES),
                      "early_stop": [EARLY_STOP_HOLDOUT_SHARE, EARLY_STOP_PATIENCE, EARLY_STOP_MAX_ITER,
                                     list(EARLY_STOP_STREAM)]},
        "features": {"main": list(MAIN_FEATURES), "groups": {g: list(c) for g, c in MAIN_GROUPS},
                     "rows": int(len(table)), "games": int(table["game_id"].nunique()),
                     "content_sha256": digest, "file_sha256": _sha256_file(out_dir / "replay_features.pkl"),
                     "crosscheck": crosscheck},
        "training": fitted["training"], "seasons": per_season, "summary": summary,
        "prior_seasons": prior or None, "decision": decision,
        "decision_note": None if decision is not None else (
            "computed when both test seasons are available (this run plus --prior-receipt)" if split.name == "final"
            else "development split: no decision category (the bar decision is defined over the two test seasons)"),
        "comparison": comparison, "seasons_alternative_calibration": fitted["seasons_alternative_calibration"],
        "target_check": {"rows_compared": int(len(both)), "mismatches": target_mismatches, "unmatched": unmatched,
                         "own_targets": "counted_defensive_fouls on the raw events (spec section 2)",
                         "rows_where_the_parser_counts_differ": parser_differences},
        "team_foul_states_check": ("not run: foul_guard refuses the Stage 1 team_foul_states file outside foul_lock; "
                                   "the replayed team-foul features are compared with the Stage 2 feature table by "
                                   "--feature-crosscheck on the development seasons"),
        "independence": {"allowed_direct": list(ALLOWED_DIRECT), "forbidden": list(FORBIDDEN_MODULES),
                         "loaded_before_targets": loaded_before_targets, "loaded_at_end": loaded_forbidden_modules(),
                         "lock_evaluation": "separate guarded child interpreter (locked_targets)"},
        "final_preconditions": preconditions,
        "lock": {"check": lock_check.get("access_log"), "load": loaded.get("access_log"),
                 "in_process": foul_lock.access_log()}, "guard_violations": foul_guard.violations(),
        "module_sha256": _module_hashes(), "environment": _environment(), "timing": timing,
    }
    with (out_dir / "replay_receipt.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True, default=_json_default)
        stream.write("\n")
    return receipt


def final_comparison_problems(runner: dict | None, seasons_scored, prior: dict, split: Split) -> list[str]:
    """Why a final replay could not compare with the runner (empty = it can); checked before the marker.

    Spec 10P agreement is per season and on the decision category. ``--runner-results`` must therefore give
    exactly the seasons this run scores (each season's ``primary/result.json``), and when this run computes the
    category (both test seasons: this run plus ``--prior-receipt``) also the runner's decision
    (``decision/decision.json`` from ``foul_runner --decide``, which therefore runs before the second season's
    replay). The prior receipt may not hold a season scored here. Otherwise the comparison would report "not
    reproduced" for an input mistake, after the season's single replay was used up (review finding ENG-3)."""
    if runner is None:
        return ["pass each scored season's runner primary/result.json with --runner-results"]
    problems = []
    if set(runner["seasons"]) != set(seasons_scored):
        problems.append(f"--runner-results give the seasons {sorted(runner['seasons'])}; this run scores "
                        f"{list(seasons_scored)} (one primary/result.json per scored season)")
    overlap = sorted(set(prior) & set(seasons_scored))
    if overlap:
        problems.append(f"--prior-receipt already holds {overlap}, which this run scores")
    if set(split.evaluate) <= set(seasons_scored) | set(prior) and runner["decision"] is None:
        problems.append("this run computes the decision category: also pass the runner's decision/decision.json "
                        "(foul_runner --decide runs before this replay) with --runner-results")
    return problems


def _prior_seasons(path, split: Split, config_source) -> dict:
    """Per-season summaries of an earlier replay receipt of the same split, configuration and script (decision only)."""
    receipt = json.loads(Path(path).read_text(encoding="utf-8"))
    if receipt.get("version") != REPLAY_VERSION or receipt.get("split", {}).get("name") != split.name:
        raise ReplayError("the prior receipt is not a replay receipt of this split")
    if (receipt.get("module_sha256") or {}).get("replay.py") != _sha256_file(Path(__file__).resolve()):
        raise ReplayError("the prior receipt was written by another replay script")
    prior_config = (receipt.get("inputs") or {}).get("config") or {}
    if config_source is not None and prior_config.get("sha256") != config_source.get("sha256"):
        raise ReplayError("the prior receipt used another configuration")
    return {s: dict(v) for s, v in (receipt.get("summary") or {}).items()}


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"not JSON serializable: {type(value)}")


def season_key(season: str) -> int:
    """Bootstrap season key k (``SEASON_KEY_RULE``): ``SEASON_INDEX[season]``, 0 for other seasons."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", str(season))
    if not match or (int(match[1]) + 1) % 100 != int(match[2]):
        raise ReplayError(f"not a season label: {season!r}")
    return SEASON_INDEX.get(str(season), 0)


def score_season(part: pd.DataFrame, p_main, p_ref, base_rate: float, seed: int) -> dict:
    """Bar metrics for one evaluation season (both probability vectors already clipped)."""
    y = part["y_any"].to_numpy(int)
    loss_main, loss_ref = row_log_loss(y, p_main), row_log_loss(y, p_ref)
    k = season_key(part["season"].iloc[0])
    boot = paired_bootstrap(part["game_id"].to_numpy(object), loss_main - loss_ref, seed, k)
    skill = mcfadden(y, p_main, base_rate)
    return {"k": k, "rows": int(len(part)), "games": int(part["game_id"].nunique()),
            "rows_by_game_type": {str(t): int(n) for t, n in part["game_type"].value_counts().sort_index().items()},
            "log_loss_model": float(loss_main.mean()), "log_loss_reference": float(loss_ref.mean()),
            "log_loss_base": float(row_log_loss(y, np.full(len(y), base_rate)).mean()),
            "mcfadden_model": skill, "mcfadden_reference": mcfadden(y, p_ref, base_rate),
            "auc_model": roc_auc(y, p_main), "auc_reference": roc_auc(y, p_ref),
            "delta_log_loss": boot, **season_conditions(skill, boot["ci95"])}


def fit_and_score(data: pd.DataFrame, split: Split, config: dict, seasons=None,
                  bootstrap_seed: int = BOOTSTRAP_SEED) -> dict:
    """Fit the reference and the main model on ``split.train`` (rows with the replay's own ``y_any``) and score each
    of ``seasons`` (default: every evaluation season).

    Primary: the frozen Platt map (a, b) from the configuration when recalibration was chosen, else raw. Alternative
    (reported only): the replay's own re-estimate of the declared calibration rule: its tuning refit (all tuning-fold
    training rows, n* iterations) scored on the tuning evaluation season, y ~ a + c era_2024b + b logit(p) by IRLS,
    Platt (a, b) iff b lies outside the band (on the development split, where era_2024b is constant, y ~ a + b
    logit(p), labelled). Rows are sorted by (game_id, possession_number) before every fit and score.
    """
    seasons = tuple(split.evaluate if seasons is None else seasons)
    data = data.sort_values(["game_id", "possession_number"], kind="mergesort").reset_index(drop=True)
    features = config["features"]
    train = data[data["season"].isin(split.train)].reset_index(drop=True)
    y_train = train["y_any"].to_numpy(int)
    x_train = main_design(train, features)
    iterations = {"source": "frozen configuration", "n_iter": config["n_iter"]}
    if config["n_iter"] is None:
        chosen = select_iterations_dev(x_train, y_train, train["game_id"].to_numpy(object), config)
        config = {**config, "n_iter": chosen["n_iter"]}
        iterations = {"source": "dev_early_stopping", **chosen}
    model = fit_main(x_train, y_train, config)
    reference = fit_reference(train, y_train)
    base_rate = float(y_train.mean())
    frozen = config["calibration"]
    frozen_map = (frozen["intercept"], frozen["slope"]) if frozen["method"] == "platt" else None
    tune_fit = data[data["season"].isin(split.tune_train)].reset_index(drop=True)
    tune_eval = data[data["season"] == split.tune_evaluate].reset_index(drop=True)
    tuned = fit_main(main_design(tune_fit, features), tune_fit["y_any"].to_numpy(int), config)
    p_tune = clip(predict_main(tuned, main_design(tune_eval, features)))
    a, c, b, note = calibration_fit(tune_eval["y_any"].to_numpy(int), p_tune, tune_eval["era_2024b"].to_numpy(float))
    own_map = None if CALIBRATION_BAND[0] <= b <= CALIBRATION_BAND[1] else (a, b)
    calibration = {"applied": "frozen Platt map" if frozen_map else "none (no recalibration chosen)",
                   "frozen": None if frozen_map is None else {"a": frozen_map[0], "b": frozen_map[1]},
                   "replay_estimate": {"a": a, "c": c, "b": b, "platt": own_map is not None, "note": note,
                                       "tuning_fit_rows": int(len(tune_fit)), "tuning_rows": int(len(tune_eval)),
                                       "role": "alternative only (spec 10P)"}}
    out, alternative = {}, {}
    for season in seasons:
        part = data[data["season"] == season].reset_index(drop=True)
        raw = clip(predict_main(model, main_design(part, features)))
        p_ref = clip(predict_reference(reference, part))
        primary = clip(platt_apply(raw, *frozen_map)) if frozen_map else raw
        out[season] = score_season(part, primary, p_ref, base_rate, bootstrap_seed)
        p_alt = clip(platt_apply(raw, *own_map)) if own_map else raw
        alt = score_season(part, p_alt, p_ref, base_rate, bootstrap_seed)
        alternative[season] = {"mcfadden_model": alt["mcfadden_model"], "delta_ci95": alt["delta_log_loss"]["ci95"],
                               **season_conditions(alt["mcfadden_model"], alt["delta_log_loss"]["ci95"])}
    training = {"seasons": list(split.train), "rows": int(len(train)), "games": int(train["game_id"].nunique()),
                "base_rate": base_rate, "features": list(features), "design": design_columns(features)}
    return {"seasons": out, "seasons_alternative_calibration": alternative, "iterations": iterations,
            "calibration": calibration, "training": training}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=sorted(SPLITS), default="dev")
    parser.add_argument("--season", action="append", default=None,
                        help="evaluation season to score (repeatable; default every evaluation season of the split)")
    parser.add_argument("--cohort", type=Path, required=True, help="Stage 1 cohort directory")
    parser.add_argument("--metadata", type=Path, required=True, help="Stage 1 game_metadata.csv")
    parser.add_argument("--targets", type=Path, required=True,
                        help="target store written by foul_lock.write_targets (Stage 2 feature directory)")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root holding the archive caches")
    parser.add_argument("--output", type=Path, required=True, help="new directory for replay_receipt.json")
    parser.add_argument("--config", type=Path, default=None,
                        help="development: a foul_model main.json sidecar or a manifest with a main_model block "
                             "(the final split always reads the verified freeze manifest)")
    parser.add_argument("--runner-results", type=Path, action="append", default=None,
                        help="runner result JSON (repeatable: one file or one per season)")
    parser.add_argument("--prior-receipt", type=Path, default=None,
                        help="the replay receipt of the other test season (for the decision category)")
    parser.add_argument("--bootstrap-seed", type=int, default=BOOTSTRAP_SEED,
                        help="must equal the spec's SEED")
    parser.add_argument("--feature-crosscheck", type=Path, default=None,
                        help="diagnostic: compare replayed features with a Stage 2 feature directory (or a pickle)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    return parser


def main(argv=None) -> int:
    foul_guard.install()
    args = build_parser().parse_args(argv)
    if args.bootstrap_seed != BOOTSTRAP_SEED and args.split == "final":
        raise ReplayError("the final replay uses the spec's SEED")
    if args.split == "final" and frozen_family() == "lightgbm":
        ensure_lightgbm_runtime()  # may re-execute this process: done before any check or marker (review R1)
    receipt = run(args)
    summary = {"output": str(Path(args.output) / "replay_receipt.json"), "decision": receipt["decision"],
               "seasons": {s: {"mcfadden": round(v["mcfadden"], 5), "delta_ci95": [round(x, 5) for x in v["ci95"]]}
                           for s, v in receipt["summary"].items()},
               "target_check": receipt["target_check"],
               "agree_with_runner": None if receipt["comparison"] is None else receipt["comparison"]["agree"],
               "timing": receipt["timing"]}
    print(json.dumps(summary, indent=2, default=_json_default))
    return 0


if __name__ == "__main__":
    sys.exit(main())
