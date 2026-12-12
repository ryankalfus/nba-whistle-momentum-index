"""Stage 5 one-time scoring runner for the foul-predictor study (`foul-runner-v1`).

Spec ``foul-predictor-v1`` sections 8-12 (every constant from ``foul_spec``). ``score(season, freeze_manifest,
output)`` scores one declared test season with the frozen models, exactly once:

1. Refusals, before anything is written: the season must be a declared test
   season (``TEST_SEASONS``); ``output`` must be a new directory inside the
   repository; ``freeze_manifest`` must be the committed manifest path; the
   results ledger (``LEDGER_RELPATH``) must hold no entry for the season in the
   working tree, in ``HEAD``, in any committed version reachable from a local ref
   or reflog entry, or on ``origin/main`` (fetched), the working-tree ledger must
   equal the committed one, no attempt marker may exist, and the checkout may not
   be shallow (its history could lack a committed scoring);
   ``foul_freeze.verify_report(deep=True)`` must pass (every hash recomputed
   from disk and the freeze tag on origin holding the same manifest); every
   existing ledger entry must carry this verified freeze (manifest sha256, tag
   commit, spec sha256: one freeze for both seasons, no re-freeze); every
   scoring hook must resolve to a function in a bound module; every bound
   module already imported must match its frozen bytes; ``foul_lock``
   must report no locked season; the checkout must be a clean checkout of the
   freeze tag (``foul_freeze.clean_tag_checkout_problems``: only the ledger, the
   attempt markers and the new output directory may differ); and the feature
   directory must be the bound Stage 2 run (``foul_model.check_stage2_binding``).
   ``frozen_inputs_problems`` and ``freeze_binding_problems`` must be empty
   (every registry model, every sequence network, ``threshold.json``,
   ``oof_predictions.pkl``, the sequence, crowd and metadata inputs bound to
   the committed Stage 1/Stage 2 hashes, models fitted under split ``real`` on
   exactly the training seasons).
2. An attempt marker is created exclusively and a ``scoring_started`` entry is
   appended to the ledger, and both are committed locally (hardened git), BEFORE
   any row of the season is read (the feature table's history columns are
   outcome-bearing). From here on the season counts as scored: a crash leaves the
   entry, and the runner refuses to score that season again. A process that ends
   without a ``scoring_completed`` entry (hard kill) is recorded with ``abandon``
   (CLI ``--abandon``) as aborted, which withholds that season's comparison.
3. Predictions (no target is loaded yet): the lock evaluated before the marker
   is kept for the run (``foul_analysis.lock_scope``); the season's and the
   training seasons' feature and lineup rows are read in one locked read per
   table through ``foul_lock.load_locked_frame`` (its manifest must still hash to
   the frozen value; a refused read is retried a bounded number of times), every
   predictor hook returns
   ``p_*`` probabilities keyed by ``(game_id, possession_number)`` from a context
   whose ``load_targets`` refuses (and any target read during a hook is an
   error); they are validated (1:1 with the feature rows, finite, in [0, 1],
   ``REQUIRED_PREDICTIONS`` present) and written to ``predictions.pkl``.
4. Outcomes: the season's targets and the pooled training targets (for the
   McFadden base rate) are loaded in one read only through ``foul_lock.load_targets``.
5. Every analysis hook runs in declared order (primary, section 9 metrics,
   secondary analyses A-O; O only for 2025-26). Variant, family and network
   contrasts use raw probabilities (``p_main@raw`` where the main model is one
   side); the primary analysis, G, N and O use the final main model ``p_main``. Each writes
   ``<step>/result.json`` (and any files it writes under ``<step>/``); a
   failure is recorded with its traceback in ``<step>/error.txt`` and the
   remaining steps still run.
6. Integrity: bound modules are re-hashed, imported modules re-checked, guard
   violations, target accesses outside the scored season and the training
   seasons, and any target read before ``predictions.pkl`` was written are
   recorded; any problem marks the receipt ``invalid``.
7. ``receipt.json`` (output file hashes) is written and a
   ``scoring_completed`` entry (season, time, manifest sha256, tag commit,
   output hashes, status) is appended to the ledger and committed locally. Push
   that commit before scoring the next season: the runner refuses while the
   ledger has uncommitted changes.

``decide(freeze_manifest, output)`` combines the two completed test seasons'
primary results (each checked against the ledger hashes and scored under the
currently verified freeze) through the decision hook and records the decision once. Every 2025-26 result carries the
playoff coverage statement (``PLAYOFF_GAP_2025_26``).

``score_prospective(freeze_manifest, output, build_dir, metadata)`` (CLI
``--prospective``) scores 2026-27 once (k = 3) and records
``foul_spec.prospective_state``; it never changes the bar decision. It finds
2026-27, its tables and the lock only through
``foul_spec.prospective_protocol()["runner"]`` (amendment
``foul-predictor-v1.1``): ``foul_prospective.read_registry(REPO_ROOT,
require_stage1=True)`` and ``foul_prospective.verify_stage2`` (the scored
season's features, lineups, targets and event store come from that verified
prospective Stage 2 build; the training seasons' from the frozen
``features_v5``), ``foul_lock.study_seasons()`` and
``foul_lock.lock_state()["phase3"]["lifted"]``, ``foul_lock.phase3_record`` for
the ledger and attempt marker it writes, and
``foul_lock.prospective_output_problems(output)``, empty before the marker;
never ``foul_lock.SEASONS`` or a registry reader of its own. Every file the
build's manifests list must exist before the marker (``build_file_problems``).
The working-tree ledger must be ``origin/main``'s committed ledger (the one that
holds the test seasons), and no earlier 2026-27 scoring may be recorded on
origin's ``PROSPECTIVE_RECORD_REF`` either. Phase 3 requires ``HEAD`` to stay
the tag commit, so the prospective single-scoring records are committed on the
local ref ``PROSPECTIVE_RECORD_REF`` (plumbing only: what ``HEAD`` names, the
index and the working tree are unchanged; each record is also entered in
``HEAD``'s reflog), never on ``HEAD``. Right after the run the operator pushes
that ref to origin and appends its records to ``main`` with
``publish_prospective`` (CLI ``--publish-prospective``; ``PROSPECTIVE_PUBLISH_STEPS``,
printed and written into ``receipt.json``). The crews of 2026-27 (analysis J)
come from the prospective Stage 1 metadata file whose sha256 the verified
registry records.

``run_dev(model_dir, features_dir, output)`` (CLI ``--dev``) runs the same
pipeline on the development split (train 2020-21, score 2021-22) with
dev-trained models, without ``verify`` or the ledger, into a new directory.
It exists only to exercise the code path; its receipt says so.

Frozen hooks (``PREDICTOR_HOOKS``, ``ANALYSIS_HOOKS``, ``DECISION_HOOK``): the
predictors are ``predict_tabular`` (every model of the ``foul_model fit-all``
directory: ``manifest.json``, ``models/<stem>.pkl`` + sidecars; raw probabilities,
and for the final main model ``p_main`` with the frozen Platt map plus
``p_main@raw``) and ``foul_seqmodel.predict_frozen`` (the five networks under
``<model_dir>/seqmodel/``, raw). The analysis steps are functions of this module
(``step_primary`` ... ``step_playoffs_alone``) that feed the frozen predictions,
the scored season's targets and the Stage 4 artifacts in the model directory
(``threshold.json``, ``oof_predictions.pkl``) to ``foul_eval`` and
``foul_analysis``. Further inputs: ``sequences`` (F), ``crowd`` (K) and
``metadata`` (Stage 1 ``game_metadata.csv``, crews for J).

Hook contract (all hooks receive a ``ScoringContext``; ``kwargs`` from the hook
table are passed as keywords):

- predictor hooks: ``fn(ctx) -> DataFrame`` with ``game_id``,
  ``possession_number`` and one or more ``p_<model>`` probability columns;
  ``ctx.targets`` is ``None`` while they run.
- analysis hooks: ``fn(ctx, **kwargs) -> Mapping`` (JSON-serializable after
  numpy/pandas conversion; NaN/inf become null); files go under ``ctx.output``.
- decision hook: ``fn({season: primary result}) -> Mapping``.

``ctx.features``, ``ctx.lineups``, ``ctx.predictions`` and ``ctx.targets`` share
one row order (sorted by ``game_id``, ``possession_number``).
``ctx.load_targets`` serves only the training seasons and the scored season.

Analysis P (independent replay) is a separate script by design and is not
run here.

CLI::

    python -m whistle_research.foul_runner --season 2024-25 \\
        --manifest research/foul_predictors_2026_12_11/freeze/freeze_manifest.json \\
        --output output/foul-study/stage5/2024-25
    python -m whistle_research.foul_runner --decide --manifest <manifest> --output <new dir>
    python -m whistle_research.foul_runner --abandon 2024-25   # only after a hard-killed scoring
    python -m whistle_research.foul_runner --dev --models <dev model dir> \\
        --features output/foul-study/stage2/features [--input sequences=<dir>] --output <new dir>
    python -m whistle_research.foul_runner --status

``main`` installs ``foul_guard`` first and calls ``ensure_lightgbm_runtime``
(on macOS it may re-execute the runner with scikit-learn's bundled OpenMP on
the library path). Exit status: 0 done, 3 refused, 4 completed with failures or invalid.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import hashlib
import importlib
import json
import math
import os
import re
import sys
import time
import traceback
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from whistle_research import foul_freeze, foul_guard, foul_lock, foul_prospective, foul_spec

RUNNER_VERSION = "foul-runner-v1"
LEDGER_VERSION = "foul-scoring-ledger-v1"
LEDGER_RELPATH = foul_spec.RESULTS_LEDGER
ATTEMPTS_RELDIR = "research/foul_predictors_2026_12_11/results/attempts"
LEDGER_REMOTE_BRANCH = "main"
TEST_SEASONS = tuple(foul_spec.TEST_SEASONS)
FINAL_TRAIN_SEASONS = tuple(foul_spec.TRAINING_SEASONS)
DEV_TRAIN_SEASONS = tuple(foul_spec.DEVELOPMENT_SEASONS[:1])
DEV_SEASON = foul_spec.DEVELOPMENT_SEASONS[1]
PLAYOFFS_ALONE_SEASON = "2025-26"  # analysis O (descriptive, not a bar test)
KEYS = tuple(foul_spec.KEY)
TARGETS = (foul_spec.PRIMARY_TARGET, *foul_spec.SECONDARY_TARGETS)
PRIMARY_TARGET = foul_spec.PRIMARY_TARGET
PREDICTION_PREFIX = "p_"
REQUIRED_PREDICTIONS = ("p_main", "p_main@raw", "p_reference")
EVENTS = ("scoring_started", "scoring_completed", "decision_recorded")
FREEZE_KEYS = ("manifest_sha256", "tag_commit", "spec_sha256")  # every scoring entry carries the freeze it ran under
STAGE1_RECEIPT_RELPATH = foul_spec.STAGE1_RECEIPT  # bound Stage 1 receipt: the metadata input must match its hash
# A locked read refused after the attempt marker (for example a transient git or network failure in the lock
# evaluation) is retried after these delays (seconds) before the run is aborted; before the marker a failure refuses.
LOCKED_READ_DELAYS = (0, 20, 60, 180)
# Commit identity of the runner's ledger commits when the checkout configures none (hardened git reads no global
# configuration).
RUNNER_GIT_IDENTITY = ("foul-runner", "foul-runner@localhost")
WITHHELD = foul_spec.WITHHELD  # reported when a test season's comparison is withheld; not a category

assert set(DEV_TRAIN_SEASONS) | {DEV_SEASON} <= set(foul_spec.DEVELOPMENT_SEASONS)
assert not set(TEST_SEASONS) & set(FINAL_TRAIN_SEASONS)
assert PLAYOFFS_ALONE_SEASON in TEST_SEASONS


class RunnerRefusal(RuntimeError):
    """The runner refused before reading any outcome."""


class WithheldPrediction(RuntimeError):
    """A frozen fit was withheld (logistic or reference nonconvergence, spec 6 and 10F): every comparison that needs
    it is reported as withheld, never imputed."""


class ScoringError(RuntimeError):
    """A frozen component returned something the runner cannot accept."""


# --- declarations -----------------------------------------------------------------

@dataclass(frozen=True)
class ScoringSplit:
    """Which seasons trained the models and which season is scored."""

    name: str
    train_seasons: tuple[str, ...]
    score_season: str

    def as_dict(self) -> dict:
        return {"name": self.name, "train_seasons": list(self.train_seasons), "score_season": self.score_season}


def final_split(season: str) -> ScoringSplit:
    return ScoringSplit("final", FINAL_TRAIN_SEASONS, season)


DEV_SPLIT = ScoringSplit("dev", DEV_TRAIN_SEASONS, DEV_SEASON)


@dataclass(frozen=True)
class Hook:
    """One scoring step: ``target`` is ``"module:function"`` (a callable is accepted in dev mode only)."""

    step: str
    target: str | Callable
    covers: tuple[str, ...]
    kwargs: tuple[tuple[str, object], ...] = ()
    only_seasons: tuple[str, ...] | None = None

    def describe(self) -> dict:
        target = self.target if isinstance(self.target, str) else getattr(self.target, "__qualname__", "callable")
        return {"step": self.step, "target": target, "covers": list(self.covers), "kwargs": dict(self.kwargs),
                "only_seasons": list(self.only_seasons) if self.only_seasons else None}


# Pre-declared secondary analyses (spec section 10; foul_spec.secondary_analyses(), list frozen). P is the separate
# replay script.
SECONDARY_ANALYSES = tuple((letter, entry["title"]) for letter, entry in foul_spec.secondary_analyses().items())
SECONDARY_IDS = tuple(a for a, _ in SECONDARY_ANALYSES)

_R = "whistle_research.foul_runner"
PREDICTOR_HOOKS = (
    Hook("predict_tabular", f"{_R}:predict_tabular",
         ("8", "9", "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "L", "M", "N", "O")),
    Hook("predict_sequence", "whistle_research.foul_seqmodel:predict_frozen", ("F",)),
)
ANALYSIS_HOOKS = (
    Hook("primary", f"{_R}:step_primary", ("8",)),
    Hook("secondary_metrics", f"{_R}:step_secondary_metrics", ("9",)),
    Hook("analysis_A", f"{_R}:step_drop_group", ("A",)),
    Hook("analysis_B", f"{_R}:step_add_one", ("B",)),
    Hook("analysis_C", f"{_R}:step_permutation", ("C",)),
    Hook("analysis_D", f"{_R}:step_shap", ("D",)),
    Hook("analysis_E", f"{_R}:step_partial_dependence", ("E",)),
    Hook("analysis_F", f"{_R}:step_families", ("F",)),
    Hook("analysis_G", f"{_R}:step_subsets", ("G",)),
    Hook("analysis_H", f"{_R}:step_foul_types", ("H",)),
    Hook("analysis_I", f"{_R}:step_players", ("I",)),
    Hook("analysis_J", f"{_R}:step_referees", ("J",)),
    Hook("analysis_K", f"{_R}:step_crowd", ("K",)),
    Hook("analysis_L", f"{_R}:step_history", ("L",)),
    Hook("analysis_M", f"{_R}:step_learning_curve", ("M",)),
    Hook("analysis_N", f"{_R}:step_calibration", ("N",)),
    Hook("analysis_O", f"{_R}:step_playoffs_alone", ("O",), only_seasons=(PLAYOFFS_ALONE_SEASON,)),
)
DECISION_HOOK = f"{_R}:decide_category"
PRIMARY_STEP = "primary"
_NOT_RUN_HERE = {"P": "separate independent replay script"}


def secondary_analysis_list() -> list[dict]:
    """The frozen secondary-analysis list with the step that runs each one (bound by the freeze)."""
    steps = {}
    for hook in ANALYSIS_HOOKS:
        for item in hook.covers:
            steps.setdefault(item, []).append(hook.step)
    return [{"id": a, "title": title, "run_by": steps.get(a) or _NOT_RUN_HERE[a]} for a, title in SECONDARY_ANALYSES]


def hook_table() -> dict:
    return {"predictors": [h.describe() for h in PREDICTOR_HOOKS], "analyses": [h.describe() for h in ANALYSIS_HOOKS],
            "decision": DECISION_HOOK}


# --- context ----------------------------------------------------------------------

@dataclass
class ScoringContext:
    """What every hook sees. Frames share one row order (sorted by game_id, possession_number)."""

    mode: str
    season: str
    split: ScoringSplit
    model_dir: Path
    inputs: dict
    features: object
    lineups: object = None
    predictions: object = None
    targets: object = None
    train_base_rate: dict | None = None
    output: Path | None = None
    freeze: dict | None = None
    cache: dict = dataclasses.field(default_factory=dict)  # shared by every hook of one run (loaded models etc.)
    targets_allowed: bool = True  # False in the views given to predictor hooks (predictions precede outcomes)
    lock_state: dict | None = None  # final/prospective: the foul_lock state evaluated once before the marker

    def load_targets(self, seasons, purpose: str):
        """Targets through ``foul_lock``, restricted to the training seasons and the scored season."""
        if not self.targets_allowed:
            raise ScoringError("predictor hooks may not load targets: predictions are made before any outcome")
        requested = [seasons] if isinstance(seasons, str) else list(seasons)
        allowed = set(self.split.train_seasons) | {self.season}
        if not requested or set(requested) - allowed:
            raise ScoringError(f"hooks may load targets only for {sorted(allowed)}; asked for {requested}")
        return load_target_rows(self, requested, purpose)


# --- small helpers -----------------------------------------------------------------

def _now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _display(path) -> str:
    """Repository-relative path (portable); outside the repository, relative to it."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(foul_freeze._repo_root()).as_posix()
    except ValueError:
        return Path(os.path.relpath(resolved, foul_freeze._repo_root())).as_posix()


def _jsonable(value):
    """JSON-safe copy: numpy/pandas to Python, NaN/inf to None, paths portable."""
    import numpy as np
    import pandas as pd

    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, pd.DataFrame):
        return {"columns": [str(c) for c in value.columns], "rows": _jsonable(value.to_dict(orient="records"))}
    if isinstance(value, pd.Series):
        return _jsonable(value.to_dict())
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return [_jsonable(v) for v in sorted(value, key=str)]
    if isinstance(value, Path):
        return _display(value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _write_json(path: Path, payload) -> str:
    data = (json.dumps(_jsonable(payload), indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(data)
    return hashlib.sha256(data).hexdigest()


def _output_hashes(output: Path, *, exclude=("receipt.json",)) -> dict:
    files = {}
    for current, dirs, names in os.walk(output):
        dirs.sort()
        for name in sorted(names):
            path = Path(current) / name
            rel = path.relative_to(output).as_posix()
            if rel not in exclude:
                files[rel] = foul_freeze.sha256_file(path)
    return files


def _resolve(hook: Hook, *, final: bool):
    if callable(hook.target) and not isinstance(hook.target, str):
        if final:
            raise RunnerRefusal(f"hook {hook.step}: final scoring needs a 'module:function' in a bound module")
        return hook.target
    module_name, sep, attr = str(hook.target).partition(":")
    if not sep or not attr:
        raise RunnerRefusal(f"hook {hook.step}: target {hook.target!r} is not 'module:function'")
    if final:
        package, _, short = module_name.rpartition(".")
        if package != "whistle_research" or short not in foul_freeze.FREEZE_MODULES:
            raise RunnerRefusal(f"hook {hook.step}: {module_name} is not a frozen study module")
    module = importlib.import_module(module_name)
    func = getattr(module, attr, None)
    if not callable(func):
        raise RunnerRefusal(f"hook {hook.step}: {module_name} has no callable {attr}")
    return func


def preflight(predictor_hooks, analysis_hooks, *, final: bool) -> tuple[list, list]:
    """Resolve every hook before anything is computed; one refusal lists every problem."""
    problems, resolved = [], ([], [])
    steps = [h.step for h in (*predictor_hooks, *analysis_hooks)]
    if len(set(steps)) != len(steps):
        problems.append("hook step names are not unique")
    if not predictor_hooks or not analysis_hooks:
        problems.append("no predictor or no analysis hooks")
    for group, hooks in zip(resolved, (predictor_hooks, analysis_hooks)):
        for hook in hooks:
            try:
                group.append((hook, _resolve(hook, final=final)))
            except Exception as exc:
                problems.append(f"{hook.step}: {type(exc).__name__}: {exc}")
    if problems:
        raise RunnerRefusal("scoring hooks do not resolve: " + "; ".join(problems))
    return resolved


# --- inputs ------------------------------------------------------------------------

def _normalize_keys(frame):
    frame = frame.copy()
    frame["game_id"] = frame["game_id"].astype(str)
    frame["possession_number"] = frame["possession_number"].astype("int64")
    return frame


def load_features(features_dir: Path, seasons, files: Mapping, purpose: str, table: str = foul_freeze.FEATURE_TABLE):
    """Rows of ``seasons`` of a locked Stage 2 table (``locked/<table>/<season>.pkl``: features or lineups).

    The table manifest must still hash to the frozen value (``files``); ``foul_lock.load_locked_frame`` then
    refuses a locked season before any file is touched and checks every season file against that manifest.
    """
    relpath = {foul_freeze.FEATURE_TABLE: foul_freeze.FEATURES_MANIFEST,
               foul_freeze.LINEUP_TABLE: foul_freeze.LINEUPS_MANIFEST}[table]
    if foul_freeze.sha256_file(Path(features_dir) / relpath) != files[relpath]["sha256"]:
        raise RunnerRefusal(f"the locked {table} manifest changed since it was hashed; refusing")
    return foul_lock.load_locked_frame(features_dir, table, sorted(set(seasons)),
                                       purpose=f"{RUNNER_VERSION}: {purpose}")


def locked_read(ctx_or_mode, label: str, read: Callable):
    """``read()`` (a ``foul_lock`` read); outside development runs a refused read (``OutcomeLocked``: the lock
    evaluation failed, for example on a transient git or network error) is retried after ``LOCKED_READ_DELAYS``.
    Used only after the attempt marker, where a failure would abort the season; every retry is recorded."""
    mode = ctx_or_mode if isinstance(ctx_or_mode, str) else ctx_or_mode.mode
    if mode == "dev":
        return read()
    for attempt, delay in enumerate(LOCKED_READ_DELAYS):
        if delay:
            time.sleep(delay)
        try:
            return read()
        except foul_lock.OutcomeLocked as exc:
            _RETRIES.append({"read": label, "attempt": attempt + 1, "at_utc": _now(), "error": str(exc)[:500]})
            if attempt == len(LOCKED_READ_DELAYS) - 1:
                raise


_RETRIES: list[dict] = []  # locked reads retried in this process (receipt: lock.retries)


def load_feature_tables(features_dir: Path, seasons, files: Mapping, purpose: str) -> tuple:
    """(features, lineups) rows of ``seasons`` in ONE locked read per table, keys normalized, sorted by keys, the
    lineup rows aligned 1:1 with the feature rows; bytes must match the frozen manifest hashes (``files``)."""
    seasons = sorted({str(s) for s in seasons})
    features = load_features(features_dir, seasons, files, f"features of {purpose}")
    missing = [c for c in (*KEYS, "season") if c not in features.columns]
    if missing:
        raise ScoringError(f"the feature table lacks {missing}")
    leaked = sorted(set(features.columns) & (set(TARGETS) | {"outcome"}))
    if leaked:
        raise ScoringError(f"the feature table carries target columns {leaked}")
    features = features[features["season"].astype(str).isin(seasons)]
    absent = sorted(set(seasons) - set(features["season"].astype(str)))
    if absent:
        raise ScoringError(f"the feature table has no rows for {absent}")
    features = _normalize_keys(features).sort_values(list(KEYS), kind="mergesort").reset_index(drop=True)
    if features.duplicated(list(KEYS)).any():
        raise ScoringError("the feature table has duplicate (game_id, possession_number) keys")
    lineups = load_features(features_dir, seasons, files, f"lineups of {purpose}", table=foul_freeze.LINEUP_TABLE)
    if any(c not in lineups.columns for c in KEYS):
        raise ScoringError(f"the lineup table lacks the keys {list(KEYS)}")
    lineups = _normalize_keys(lineups)
    lineups = features[[*KEYS, "season"]].merge(lineups.drop(columns=[c for c in ("season",) if c in lineups.columns]),
                                                on=list(KEYS), how="left", validate="1:1")
    return features, lineups


def season_rows(features, lineups, seasons) -> tuple:
    """The rows of ``seasons`` of frames returned by ``load_feature_tables`` (order kept, index reset)."""
    seasons = {seasons} if isinstance(seasons, str) else set(seasons)
    mask = features["season"].astype(str).isin(seasons).to_numpy()
    return features[mask].reset_index(drop=True), lineups[mask].reset_index(drop=True)


def load_season_inputs(features_dir: Path, season: str, files: Mapping) -> tuple:
    """(features, lineups) rows of ``season``, sorted by keys, from bytes matching ``files`` hashes."""
    return load_feature_tables(features_dir, [season], files, f"the scored season {season}")


def load_run_inputs(mode: str, features_dir: Path, season: str, train_seasons, files: Mapping,
                    scored: Mapping | None = None) -> dict:
    """The scored season's and the training seasons' feature and lineup rows: {"season": (features, lineups),
    "training": (features, lineups)}. Read together (two locked reads), except for the prospective season, whose rows
    come from the verified prospective Stage 2 build (``scored``: {"features": dir, "files": manifest hashes}) while
    the training rows come from the frozen feature run (four locked reads)."""
    if scored is not None:
        training = locked_read(mode, "training features and lineups", lambda: load_feature_tables(
            features_dir, train_seasons, files, "the training seasons"))
        season_tables = locked_read(mode, "scored features and lineups", lambda: load_feature_tables(
            Path(scored["features"]), [season], scored["files"],
            f"the scored season {season} (verified prospective build)"))
        return {"season": season_tables, "training": training}
    features, lineups = locked_read(mode, "features and lineups", lambda: load_feature_tables(
        features_dir, [season, *train_seasons], files, f"the scored season {season} and the training seasons"))
    return {"season": season_rows(features, lineups, season),
            "training": season_rows(features, lineups, train_seasons)}


def _targets_dir(ctx: ScoringContext, season: str) -> Path:
    """Where ``season``'s targets are read: the verified prospective build for the prospective season, the frozen
    feature run otherwise."""
    if ctx.mode == "prospective" and season == ctx.season:
        return Path(ctx.inputs["prospective_features"])
    return Path(ctx.inputs["features"])


def load_target_rows(ctx: ScoringContext, seasons, purpose: str):
    """Targets of ``seasons`` through ``foul_lock.load_targets``: one read per target store (one in final and
    development runs; the prospective season's store and the frozen training store in a prospective run)."""
    import pandas as pd

    groups = {}
    for season in seasons:
        groups.setdefault(_targets_dir(ctx, season), []).append(season)
    frames = [foul_lock.load_targets(directory, group, purpose=f"{RUNNER_VERSION}: {purpose}")
              for directory, group in groups.items()]
    if len(frames) == 1:
        return frames[0]
    combined = pd.concat(frames, ignore_index=True)
    combined.attrs["foul_lock"] = {"reads": [dict(f.attrs.get("foul_lock", {})) for f in frames]}
    return combined


def _check_predictions(frame, keys, step: str) -> list[str]:
    import numpy as np
    import pandas as pd

    if not isinstance(frame, pd.DataFrame):
        raise ScoringError(f"{step} returned {type(frame).__name__}, not a DataFrame")
    if any(c not in frame.columns for c in KEYS):
        raise ScoringError(f"{step} predictions lack the keys {list(KEYS)}")
    columns = [c for c in frame.columns if c not in KEYS]
    bad = [c for c in columns if not str(c).startswith(PREDICTION_PREFIX)]
    if not columns or bad:
        raise ScoringError(f"{step} returned no p_* columns or non-probability columns {bad}")
    frame = _normalize_keys(frame)
    if frame.duplicated(list(KEYS)).any() or len(frame) != len(keys):
        raise ScoringError(f"{step} predictions are not one row per scored possession")
    joined = keys.merge(frame[list(KEYS)], on=list(KEYS), how="outer", indicator=True)
    if (joined["_merge"] != "both").any():
        raise ScoringError(f"{step} predictions do not cover exactly the scored possessions")
    for column in columns:
        values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
        if not np.isfinite(values).all() or (values < 0).any() or (values > 1).any():
            raise ScoringError(f"{step} column {column} has missing, non-finite or out-of-range probabilities")
    return columns


def predict(ctx: ScoringContext, resolved) -> tuple:
    """Run the predictor hooks (no outcomes loaded); (predictions frame, {column: step})."""
    import pandas as pd

    if ctx.targets is not None:
        raise ScoringError("predictions must be made before any outcome is loaded")
    keys = ctx.features[list(KEYS)].copy()
    merged, sources = keys.copy(), {}
    for hook, func in resolved:
        before = len(foul_lock.access_log())
        frame = func(dataclasses.replace(ctx, features=ctx.features.copy(), targets_allowed=False),
                     **dict(hook.kwargs))
        peeked = target_records(foul_lock.access_log()[before:])
        if peeked:
            raise ScoringError(f"predictor hook {hook.step} loaded targets {[r.get('seasons') for r in peeked]}; "
                               "predictions must be made before any outcome is read")
        columns = _check_predictions(frame, keys, hook.step)
        clash = sorted(set(columns) & set(sources))
        if clash:
            raise ScoringError(f"{hook.step} repeats prediction columns {clash}")
        aligned = keys.merge(_normalize_keys(frame)[[*KEYS, *columns]], on=list(KEYS), how="left", validate="1:1")
        for column in columns:
            merged[column] = pd.to_numeric(aligned[column]).astype(float).to_numpy()
            sources[column] = hook.step
    withheld = withheld_models(ctx.model_dir)
    missing = [c for c in REQUIRED_PREDICTIONS if c not in merged.columns
               and c[len(PREDICTION_PREFIX):] not in withheld]
    if missing:
        raise ScoringError(f"required predictions {missing} were not produced")
    return merged, sources


def target_records(records) -> list[dict]:
    """``foul_lock`` access records of target reads (locked-table reads carry a ``table`` key)."""
    return [r for r in records if isinstance(r, Mapping) and "table" not in r]


def load_outcomes(ctx: ScoringContext) -> tuple:
    """(season targets aligned to the feature rows, pooled training base rates, access records).

    One ``foul_lock.load_targets`` read for the scored season and the training seasons; the training targets are kept
    in ``ctx.cache["training_targets"]`` for the secondary analyses."""
    seasons = [ctx.season, *ctx.split.train_seasons]
    everything = locked_read(ctx, "targets", lambda: load_target_rows(
        ctx, seasons, f"{ctx.mode}: score {ctx.season} (with the pooled training base rate)"))
    if "season" not in everything.columns:
        raise ScoringError("the target store lacks the season column")
    record = dict(everything.attrs.get("foul_lock", {}))
    labels = everything["season"].astype(str)
    frame = everything[(labels == ctx.season).to_numpy()]
    train = everything[labels.isin(ctx.split.train_seasons).to_numpy()].reset_index(drop=True)
    ctx.cache["training_targets"] = train
    columns = [c for c in TARGETS if c in frame.columns]
    if PRIMARY_TARGET not in columns:
        raise ScoringError(f"targets lack {PRIMARY_TARGET}")
    frame = _normalize_keys(frame[[*KEYS, *columns]])
    if frame.duplicated(list(KEYS)).any() or len(frame) != len(ctx.features):
        raise ScoringError("targets are not one row per scored possession")
    targets = ctx.features[list(KEYS)].merge(frame, on=list(KEYS), how="left", validate="1:1", indicator=True)
    if (targets["_merge"] != "both").any():
        raise ScoringError("targets do not cover exactly the scored possessions")
    targets = targets.drop(columns="_merge")
    if sorted(set(train["season"].astype(str))) != sorted(ctx.split.train_seasons):
        raise ScoringError("the target store does not cover every training season")
    base = {"seasons": list(ctx.split.train_seasons), "rows": int(len(train)),
            "rates": {c: float(train[c].astype(float).mean()) for c in columns if c in train.columns}}
    if not 0.0 < base["rates"].get(PRIMARY_TARGET, float("nan")) < 1.0:
        raise ScoringError("the pooled training base rate is not strictly between 0 and 1")
    records = {"season_and_training": record}
    return targets, base, records


def run_analyses(ctx: ScoringContext, resolved, output: Path) -> dict:
    steps = {}
    for hook, func in resolved:
        step_dir = output / hook.step
        step_dir.mkdir()
        record = {"covers": list(hook.covers), "target": hook.describe()["target"]}
        applies = hook.only_seasons is None or ctx.season in hook.only_seasons
        if not applies and ctx.mode != "dev":
            steps[hook.step] = {**record, "status": "not_applicable",
                                "reason": f"declared only for {list(hook.only_seasons)}"}
            continue
        view = dataclasses.replace(ctx, features=ctx.features.copy(), predictions=ctx.predictions.copy(),
                                   targets=ctx.targets.copy(),
                                   lineups=ctx.lineups.copy() if hasattr(ctx.lineups, "copy") else ctx.lineups,
                                   output=step_dir)
        start = time.perf_counter()
        try:
            result = func(view, **dict(hook.kwargs))
            if result is not None and not isinstance(result, Mapping):
                raise ScoringError(f"{hook.step} returned {type(result).__name__}, not a mapping")
            sha = _write_json(step_dir / "result.json", result or {})
            record.update(status="ok", result_sha256=sha)
        except WithheldPrediction as exc:  # a withheld frozen fit: the step's comparison is withheld, not failed
            sha = _write_json(step_dir / "result.json", {"withheld": True, "reason": str(exc), "season": ctx.season,
                                                         "coverage_note": coverage_note(ctx.season)})
            record.update(status="withheld", reason=str(exc), result_sha256=sha)
        except Exception:
            (step_dir / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            record.update(status="failed", error=traceback.format_exc().strip().splitlines()[-1])
        record["seconds"] = round(time.perf_counter() - start, 3)
        if not applies:
            record["note"] = f"dev code-path run; declared only for {list(hook.only_seasons)}"
        steps[hook.step] = record
    return steps


def _execute(ctx: ScoringContext, resolved, output: Path, *, before_outcomes: Callable | None = None) -> dict:
    """Predict, persist, (hook), load outcomes, analyse. Returns the run record."""
    from whistle_research import foul_features

    predictor_hooks, analysis_hooks = resolved
    timing = {}
    start = time.perf_counter()
    predictions, sources = predict(ctx, predictor_hooks)
    timing["predict"] = round(time.perf_counter() - start, 3)
    predictions.to_pickle(output / "predictions.pkl")
    pred_info = {"file": "predictions.pkl", "sha256": foul_freeze.sha256_file(output / "predictions.pkl"),
                 "content_sha256": foul_features.content_digest(predictions), "rows": int(len(predictions)),
                 "games": int(predictions["game_id"].nunique()), "columns": sources,
                 "access_index": len(foul_lock.access_log())}
    _write_json(output / "predictions.json", pred_info)
    ctx.predictions = predictions
    started = before_outcomes(pred_info) if before_outcomes else None
    start = time.perf_counter()
    ctx.targets, ctx.train_base_rate, access = load_outcomes(ctx)
    timing["outcomes"] = round(time.perf_counter() - start, 3)
    start = time.perf_counter()
    steps = run_analyses(ctx, analysis_hooks, output)
    timing["analyses"] = round(time.perf_counter() - start, 3)
    return {"predictions": pred_info, "started": started, "train_base_rate": ctx.train_base_rate,
            "target_access": access, "steps": steps, "timing_seconds": timing}


def _integrity(ctx: ScoringContext, violations_before: int, access_before: int,
               predictions_index: int | None = None) -> list[str]:
    """Problems that invalidate a run: guard refusals, target reads outside the scored and training seasons,
    and any target read before the predictions were written (``predictions_index`` = access-log length then)."""
    problems = []
    refused = foul_guard.violations()[violations_before:]
    if refused:
        problems.append(f"foul_guard refused {len(refused)} open(s) during the run")
    allowed = set(ctx.split.train_seasons) | {ctx.season}
    log = foul_lock.access_log()
    for record in log[access_before:]:
        if set(record.get("seasons", [])) - allowed:
            problems.append(f"targets loaded outside the scored and training seasons: {record.get('seasons')}")
    if predictions_index is not None:
        early = target_records(log[access_before:predictions_index])
        if early:
            problems.append(f"targets were read before the predictions were written: {[r.get('seasons') for r in early]}")
    return problems


# --- scoring steps: the frozen glue between the runner and foul_model/foul_eval/foul_analysis ---------

# foul_model.SPLITS name the models of each runner mode must have been fitted under.
MODEL_SPLIT_NAMES = {"final": "real", "dev": "dev", "prospective": "real"}
TABULAR_MANIFEST = "manifest.json"       # foul_model fit-all output: {split, models: {name: {file, sha256}}}
TABULAR_SUBDIR = "models"
THRESHOLD_FILE = "threshold.json"        # max out-of-fold F1 threshold of the main model (Platt map applied if chosen)
OOF_FILE = "oof_predictions.pkl"         # out-of-fold training predictions (raw; main@calibrated for the threshold)
METADATA_FILE = "game_metadata.csv"      # Stage 1 metadata (the owner-rule crews for J)
CROWD_TABLE = "crowd"                    # Stage 2 crowd table (K): locked/crowd/<season>.pkl via foul_lock
CROWD_REPORT = "crowd_report.json"       # its receipt (records the locked manifest sha256)
SEQUENCE_DIR = "seqmodel"                # foul_seqmodel networks: <model_dir>/seqmodel/<network>/
MAIN_RAW = "main@raw"                    # every variant, family and network contrast uses the main model's raw side
# F (spec 10F): families and networks on raw probabilities, and the declared paired tests.
NETWORKS = tuple(foul_spec.FINAL_NETWORKS)
FAMILY_MODELS = (MAIN_RAW, "logistic_all", "hgb_best", "lightgbm_best", *NETWORKS)
FAMILY_PAIRS = (("nn_fused_gru", "nn_features"), ("nn_fused_transformer", "nn_features"),
                ("nn_fused_gru", MAIN_RAW), ("nn_fused_transformer", MAIN_RAW))
TYPE_TARGETS = tuple(foul_spec.SECONDARY_TARGETS)
PROFILE_SETS = {"lineup_profiles": "lineup_profiles", "bigs": ("def_lineup_reb_share_max", "off_lineup_reb_share_max",
                                                               "off_lineup_rim_share_max", "off_lineup_rim_share_mean"),
                "star_usage": ("off_star", "def_star", "off_lineup_usage_max")}
HACK_FEATURE = "off_lineup_ft_pct_min"
HACK_CLOCK_SECONDS = foul_spec.HACK_CLOCK_SECONDS   # I(ii): hack-a-player PDP on rows with clock > 120
CREW_PBP_VARIANT = "crew_pbp"
# K fit sets (spec 10K): the pooled training seasons and 2024-25 regular season only; 2025-26 has no L2M attendance,
# so its fit is reported as missing, not fitted.
L2M_FIT_SETS = {"2024-25": ("regular_season",)}
# Spec sections 5, 8, 10O: stated wherever a 2025-26 result appears.
PLAYOFF_GAP_SEASON = "2025-26"
PLAYOFF_GAP_2025_26 = foul_spec.PLAYOFF_GAP_2025_26


def coverage_note(season: str) -> str | None:
    """The 2025-26 playoff coverage statement for results of that season (None for other seasons)."""
    return PLAYOFF_GAP_2025_26 if season == PLAYOFF_GAP_SEASON else None


def _cached(ctx: ScoringContext, key: str, build: Callable):
    if key not in ctx.cache:
        ctx.cache[key] = build()
    return ctx.cache[key]


def _p(ctx: ScoringContext, name: str):
    column = f"{PREDICTION_PREFIX}{name}"
    if ctx.predictions is None or column not in ctx.predictions.columns:
        withheld = _cached(ctx, "withheld_models", lambda: withheld_models(ctx.model_dir))
        if name in withheld:
            raise WithheldPrediction(f"the frozen {name} fit was withheld: {withheld[name]}")
        raise ScoringError(f"no frozen predictions for {name}")
    return ctx.predictions[column].to_numpy(dtype=float)


def _p_or_withheld(ctx: ScoringContext, name: str):
    """(predictions, None) or (None, {'withheld': True, 'reason'}) for a withheld frozen fit."""
    try:
        return _p(ctx, name), None
    except WithheldPrediction as exc:
        return None, {"withheld": True, "reason": str(exc)}


def _has(ctx: ScoringContext, name: str) -> bool:
    return ctx.predictions is not None and f"{PREDICTION_PREFIX}{name}" in ctx.predictions.columns


def _y(ctx: ScoringContext, target: str = PRIMARY_TARGET):
    return ctx.targets[target].to_numpy(dtype=float)


def _games(ctx: ScoringContext):
    return ctx.features["game_id"].astype(str).to_numpy()


def _base_rate(ctx: ScoringContext, target: str = PRIMARY_TARGET) -> float:
    return float(ctx.train_base_rate["rates"][target])


def _k(ctx: ScoringContext) -> int:
    """k of the scored season (foul_spec.SEASON_INDEX; 0 for the development season)."""
    from whistle_research import foul_eval

    return foul_eval.season_key(ctx.season)


def _plan(ctx: ScoringContext):
    """The primary draw matrix of the scored season (stream('primary_bootstrap', k) = [SEED, k]); reused by every
    paired bootstrap on the full season (primary, delta AUC, A, B, F, J(iv), L)."""
    from whistle_research import foul_eval

    return _cached(ctx, "plan", lambda: foul_eval.GameBootstrap(_games(ctx), foul_eval.primary_stream(ctx.season)))


def _seasons_guard(seasons) -> list[str]:
    """``foul_analysis.guard``: the run's lock scope in final runs (no git per summary), ``summarize_guard``
    otherwise."""
    from whistle_research import foul_analysis

    labels = sorted({str(s) for s in ([seasons] if isinstance(seasons, str) else seasons)})
    foul_analysis.guard(labels)
    return labels


def tabular_models(ctx: ScoringContext) -> dict:
    """Every model in the foul_model fit-all manifest, bytes checked, trained on the split's training seasons."""
    def build():
        from whistle_research import foul_model

        directory = Path(ctx.model_dir)
        manifest = json.loads((directory / TABULAR_MANIFEST).read_text(encoding="utf-8"))
        if manifest.get("split") != MODEL_SPLIT_NAMES[ctx.mode]:
            raise ScoringError(f"models were fitted under split {manifest.get('split')!r}, "
                               f"not {MODEL_SPLIT_NAMES[ctx.mode]!r}")
        models = {}
        for name, entry in manifest.get("models", {}).items():
            path = directory / TABULAR_SUBDIR / entry["file"]
            if foul_freeze.sha256_file(path) != entry["sha256"]:
                raise ScoringError(f"{entry['file']} does not match the model manifest")
            model = foul_model.load_model(path)
            seasons = list((model.train or {}).get("seasons") or [])
            if seasons != list(ctx.split.train_seasons):
                raise ScoringError(f"{name} was trained on {seasons}, not {list(ctx.split.train_seasons)}")
            if model.calibration and name != "main":
                raise ScoringError(f"{name} carries a Platt map; only the final main model may")
            models[name] = model
        missing = sorted({"main", "reference"} - set(models) - set(withheld_models(directory)))
        if missing:
            raise ScoringError(f"the model manifest lacks {missing}")
        return models
    return _cached(ctx, "tabular_models", build)


def pool(ctx: ScoringContext):
    from whistle_research import foul_model

    return _cached(ctx, "pool", lambda: foul_model.pool_matrix(ctx.features))


def predict_tabular(ctx: ScoringContext):
    """Predictor hook: ``p_<variant>`` for every tabular model: raw probabilities for every variant, and for the final
    main model ``p_main`` with the frozen Platt map (if chosen) plus ``p_main@raw``."""
    from whistle_research import foul_model

    models, x = tabular_models(ctx), pool(ctx)
    out = ctx.features[list(KEYS)].copy()
    for name, model in models.items():
        out[f"{PREDICTION_PREFIX}{name}"] = foul_model.predict_variant(name, model, ctx.features, matrix=x)
        if name == "main":
            out[f"{PREDICTION_PREFIX}{MAIN_RAW}"] = foul_model.predict_variant(name, model, ctx.features, raw=True,
                                                                              matrix=x)
    return out


def model_frame(ctx: ScoringContext, model, rows=None):
    """Keys plus the model's design columns exactly as the estimator saw them (prev_end as indicators)."""
    import pandas as pd
    from whistle_research import foul_model

    design = list(model.design)
    x = pool(ctx)[:, foul_model.column_indices(design)]
    keys = ctx.features[[*KEYS, "season"]]
    if rows is not None:
        x, keys = x[rows], keys.iloc[rows]
    frame = pd.DataFrame(x, columns=design, index=keys.index)
    return pd.concat([keys, frame], axis=1).reset_index(drop=True)


def _model(ctx: ScoringContext, name: str):
    models = tabular_models(ctx)
    if name not in models:
        raise ScoringError(f"no frozen model {name}")
    return models[name]


def _threshold(ctx: ScoringContext) -> float:
    """The frozen classification threshold; a missing file is a failure, never a silent omission."""
    path = Path(ctx.model_dir) / THRESHOLD_FILE
    if not path.is_file():
        raise ScoringError(f"the frozen {THRESHOLD_FILE} is missing")
    return float(json.loads(path.read_text(encoding="utf-8"))["threshold"])


def _platt(model):
    cal = model.calibration
    return None if not cal else (float(cal["a"]), float(cal["b"]))


def training_rows(ctx: ScoringContext) -> dict:
    """Training-season features, lineups, targets and out-of-fold predictions, aligned by keys."""
    def build():
        import pandas as pd

        seasons = list(ctx.split.train_seasons)
        tables = ctx.cache.get("training_tables")
        if tables is None:  # not preloaded (hooks run outside the runner): one locked read per table
            tables = locked_read(ctx, "training features and lineups", lambda: load_feature_tables(
                Path(ctx.inputs["features"]), seasons, ctx.freeze["features"]["files"],
                "the training seasons (secondary analyses)"))
        frame, lineups = tables
        targets = ctx.cache.get("training_targets")
        if targets is None:
            targets = ctx.load_targets(seasons, "training rows for secondary analyses")
        targets = _normalize_keys(targets)
        cols = [c for c in TARGETS if c in targets.columns]
        aligned = frame[list(KEYS)].merge(targets[[*KEYS, *cols]], on=list(KEYS), how="left", validate="1:1")
        if aligned[PRIMARY_TARGET].isna().any():
            raise ScoringError("training targets do not cover the training feature rows")
        oof_path = Path(ctx.model_dir) / OOF_FILE
        if not oof_path.is_file():
            raise ScoringError(f"the frozen {OOF_FILE} is missing")
        oof = _normalize_keys(pd.read_pickle(oof_path))
        oof = frame[list(KEYS)].merge(oof.drop(columns=[c for c in ("season", "game_type", "date") if c in oof.columns]),
                                      on=list(KEYS), how="left", validate="1:1")
        return {"seasons": seasons, "frame": frame, "targets": aligned, "lineups": lineups, "oof": oof}
    return _cached(ctx, "training_rows", build)


def _oof(ctx: ScoringContext, name: str):
    withheld = withheld_models(ctx.model_dir, "oof_withheld")
    if name in withheld:
        raise WithheldPrediction(f"the out-of-fold {name} fits were withheld: {withheld[name]}")
    train = training_rows(ctx)
    if train["oof"] is None or name not in train["oof"].columns or train["oof"][name].isna().any():
        raise ScoringError(f"no complete out-of-fold training predictions for {name}")
    return train["oof"][name].to_numpy(dtype=float)


OOF_LABEL = ("out-of-fold on the training seasons (5 game folds, configuration and n* reused from the tuning fold; "
             "raw probabilities: the Platt map applies to the final main model and the threshold only)")


def step_primary(ctx: ScoringContext) -> dict:
    """[8] The approved bar on the scored season: McFadden skill of the final main model and the paired whole-game
    bootstrap of mean[logloss(main) - logloss(reference)] (primary draw matrix [SEED, k])."""
    from whistle_research import foul_eval

    _seasons_guard(ctx.season)
    bar = foul_eval.bar_test(_y(ctx), _p(ctx, "main"), _p(ctx, "reference"), _games(ctx), _base_rate(ctx),
                             _k(ctx), plan=_plan(ctx))
    return {"season": ctx.season, "k": _k(ctx), "model": "final main model (frozen Platt map applied if chosen)",
            "reference": "reference (plan-stage5-v1 Model A refit on the same training rows)",
            "base_rate": ctx.train_base_rate, "bar": bar, "coverage_note": coverage_note(ctx.season),
            "eval_constants": foul_eval.constants()}


def decide_category(per_season: Mapping) -> dict:
    """Decision hook: ``foul_eval.decide`` (``foul_spec.decision_category``) on each test season's bar flags; a
    withheld season makes the decision ``withheld``."""
    from whistle_research import foul_eval

    seasons = {}
    for season, result in per_season.items():
        seasons[season] = ({"withheld": result.get("reason") or "withheld"} if result.get("withheld")
                           else result["bar"])
    category = foul_eval.decide(seasons)
    notes = {s: coverage_note(s) for s in sorted(per_season) if coverage_note(s)}
    if category == WITHHELD:
        return {"category": WITHHELD, "label": "withheld: a test-season comparison could not be computed",
                "withheld_seasons": {s: v["withheld"] for s, v in seasons.items() if v.get("withheld")},
                "coverage_notes": notes}
    return {"category": category, "label": foul_eval.CATEGORY_LABELS[category],
            "seasons": {s: {k: b[k] for k in ("skill", "delta_mean_log_loss", "delta_interval_95", "statistical",
                                                "practical")} for s, b in sorted(seasons.items())},
            "coverage_notes": notes}


def prospective_state(primary: Mapping) -> dict:
    """``foul_spec.prospective_state`` on the prospective season's bar flags (never part of the bar decision)."""
    bar = primary["bar"]
    conditions = {k: bar[k] for k in ("statistical", "practical")}
    return {"state": foul_spec.prospective_state(conditions), "season": primary.get("season"),
            "conditions": {k: bar[k] for k in ("skill", "delta_interval_95", "statistical", "practical")}}


def step_secondary_metrics(ctx: ScoringContext) -> dict:
    """[9] ROC/PR AUC, Brier skill, calibration, reliability, paired AUC (primary draw matrix), DeLong (sensitivity),
    classification report at the out-of-fold threshold; overall and end game vs other ([SEED, k, 1000 + j])."""
    from whistle_research import foul_eval

    _seasons_guard(ctx.season)
    y, games, base = _y(ctx), _games(ctx), _base_rate(ctx)
    p_model = _p(ctx, "main")
    p_ref, withheld = _p_or_withheld(ctx, "reference")
    threshold, k = _threshold(ctx), _k(ctx)
    out = {"season": ctx.season, "threshold": threshold, "coverage_note": coverage_note(ctx.season),
           "paired_auc": withheld or foul_eval.paired_auc_bootstrap(y, p_model, p_ref, games, k, plan=_plan(ctx)),
           "delong_sensitivity": withheld or foul_eval.delong_test(y, p_model, p_ref),
           "model": foul_eval.secondary_metrics(y, p_model, base, threshold=threshold),
           "reference": withheld or foul_eval.secondary_metrics(y, p_ref, base, threshold=threshold)}
    late = foul_eval.endgame_mask(ctx.features["period"], ctx.features["clock"])
    for name, mask in (("endgame", late), ("other", ~late)):
        if mask.sum() == 0 or y[mask].min() == y[mask].max() or len(set(games[mask])) < 2:
            out[name] = {"available": False, "rows": int(mask.sum())}
            continue
        sub = foul_eval.GameBootstrap(games[mask], foul_eval.subset_stream(k, name))
        out[name] = {"available": True,
                     "bar_rule_values": withheld or foul_eval.bar_test(y[mask], p_model[mask], p_ref[mask],
                                                                       games[mask], base, sub.season_index, plan=sub),
                     "paired_auc": withheld or foul_eval.paired_auc_bootstrap(y[mask], p_model[mask], p_ref[mask],
                                                                              games[mask], sub.season_index, plan=sub),
                     "model": foul_eval.secondary_metrics(y[mask], p_model[mask], base, threshold=threshold),
                     "reference": withheld or foul_eval.secondary_metrics(y[mask], p_ref[mask], base,
                                                                          threshold=threshold)}
    return out


def _variant_predictions(ctx: ScoringContext, prefix: str, groups) -> dict:
    return {g: _p(ctx, f"{prefix}{g}") for g in groups}


def step_drop_group(ctx: ScoringContext) -> dict:
    """[A] Drop-group refits vs the main model, both raw; primary draw matrix; 95% and 99.5% intervals; Holm."""
    from whistle_research import foul_analysis

    groups = foul_analysis.ABLATION_GROUPS
    result = foul_analysis.drop_group_table(ctx.season, _y(ctx), _games(ctx), _p(ctx, MAIN_RAW),
                                            _variant_predictions(ctx, "drop:", groups), plan=_plan(ctx))
    ctx.cache["drop_group"] = result
    return {"baseline": "main (raw)", **result, "coverage_note": coverage_note(ctx.season)}


def step_add_one(ctx: ScoringContext) -> dict:
    """[B] Context + one group vs the context-only trees (raw), primary draw matrix."""
    from whistle_research import foul_analysis

    result = foul_analysis.add_one_table(ctx.season, _y(ctx), _games(ctx), _p(ctx, "addone:context"),
                                         _variant_predictions(ctx, "addone:", foul_analysis.ADD_ONE_GROUPS),
                                         plan=_plan(ctx))
    ctx.cache["add_one"] = result
    return {**result, "coverage_note": coverage_note(ctx.season)}


def _design_predictor(ctx: ScoringContext, name: str, model):
    from whistle_research import foul_model

    columns = foul_model.column_indices(list(model.design))
    base = pool(ctx)

    def predict(X):
        matrix = base.copy()
        matrix[:, columns] = X.to_numpy(dtype=float)
        return foul_model.predict_variant(name, model, ctx.features, matrix=matrix, raw=True)
    return predict


def step_permutation(ctx: ScoringContext) -> dict:
    """[C] Grouped permutation importance of the final main model (raw probabilities), one generator per season
    stream('permutation_importance', k)."""
    from whistle_research import foul_analysis

    model = _model(ctx, "main")
    return {**foul_analysis.grouped_permutation_importance(
        ctx.season, _design_predictor(ctx, "main", model), model_frame(ctx, model), list(model.design), _y(ctx),
        k=_k(ctx), expected_p=_p(ctx, MAIN_RAW)), "coverage_note": coverage_note(ctx.season)}


def _shap(ctx: ScoringContext, name: str = "main") -> dict:
    """SHAP of a frozen model on the D sample; {'withheld': True, 'reason'} when the additivity check fails."""
    from whistle_research import foul_analysis

    def build():
        model = _model(ctx, name)
        try:
            return foul_analysis.shap_importance(ctx.season, model.estimator, model_frame(ctx, model),
                                                 list(model.design), k=_k(ctx), return_values=True)
        except foul_analysis.SHAPWithheld as exc:
            return {"withheld": True, "reason": str(exc)}
    return _cached(ctx, f"shap:{name}", build)


def _shap_interactions(ctx: ScoringContext) -> dict:
    from whistle_research import foul_analysis

    def build():
        if _shap(ctx).get("withheld"):
            return {"withheld": True, "reason": "D's SHAP values are withheld"}
        model = _model(ctx, "main")
        try:
            return foul_analysis.shap_interactions(ctx.season, model.estimator, model_frame(ctx, model),
                                                   list(model.design), k=_k(ctx))
        except foul_analysis.SHAPWithheld as exc:
            return {"withheld": True, "reason": str(exc)}
    return _cached(ctx, "shap_interactions", build)


def _public(result: Mapping) -> dict:
    return {k: v for k, v in result.items() if k not in ("values", "positions", "declared_values", "declared")}


def step_shap(ctx: ScoringContext) -> dict:
    """[D] Mean |SHAP| on the D sample and the named and top-5 interaction pairs of the final main model, raw log-odds
    (fail closed: an additivity failure withholds the output and every read that ranks or plots by it)."""
    importance = _shap(ctx)
    return {"importance": importance if importance.get("withheld") else _public(importance),
            "interactions": _shap_interactions(ctx), "coverage_note": coverage_note(ctx.season)}


def frozen_classifier(name: str, model):
    """A fitted scikit-learn classifier view of a frozen model on its design columns (raw probabilities, exactly
    ``foul_model.predict_variant(..., raw=True)``), for ``sklearn.inspection``."""
    import numpy as np
    from sklearn.base import BaseEstimator, ClassifierMixin
    from whistle_research import foul_model

    columns = foul_model.column_indices(list(model.design))

    class FrozenClassifier(ClassifierMixin, BaseEstimator):
        def fit(self, X=None, y=None):
            self.classes_ = np.array([0, 1])
            self.n_features_in_ = len(columns)
            return self

        def predict_proba(self, X):
            x = X.to_numpy(dtype=float) if hasattr(X, "to_numpy") else np.asarray(X, dtype=float)
            matrix = np.full((len(x), len(foul_model.POOL_COLUMNS)), np.nan)
            matrix[:, columns] = x
            p = foul_model.predict_variant(name, model, x, raw=True, matrix=matrix)
            return np.column_stack([1 - p, p])

    return FrozenClassifier().fit()


def _pdp(ctx: ScoringContext, features, *, row_mask=None, label=None) -> dict:
    """E's constants: the pd sample of the scored season (filtered by ``row_mask``), foul_spec.pd_grid, the missing
    value, calibrated probabilities (the frozen Platt map) and centred ICE quantiles."""
    from whistle_research import foul_analysis

    model = _model(ctx, "main")
    return foul_analysis.partial_dependence_table(ctx.season, frozen_classifier("main", model), model_frame(ctx, model),
                                                  list(model.design), list(features), k=_k(ctx), row_mask=row_mask,
                                                  platt=_platt(model), label=label)


def step_partial_dependence(ctx: ScoringContext) -> dict:
    """[E] Partial dependence and centred ICE for the top 8 features by mean |SHAP| (calibrated probabilities);
    withheld with D's SHAP values (no substitute ranking)."""
    from whistle_research import foul_analysis

    importance = _shap(ctx)
    if importance.get("withheld"):
        return {"withheld": True, "reason": "D's SHAP values are withheld; no substitute ranking"}
    return {**_pdp(ctx, foul_analysis.top_features(importance)), "coverage_note": coverage_note(ctx.season)}


def step_families(ctx: ScoringContext) -> dict:
    """[F] Model families on identical rows, raw probabilities: each family and network vs the reference, nn_fused_gru
    and nn_fused_transformer vs nn_features, each fused network vs the main model (primary draw matrix, 95%); every
    family's two bar conditions are descriptive and never change the decision."""
    from whistle_research import foul_analysis, foul_eval

    _seasons_guard(ctx.season)
    y, games, base, plan = _y(ctx), _games(ctx), _base_rate(ctx), _plan(ctx)
    withheld_fits = _cached(ctx, "withheld_models", lambda: withheld_models(ctx.model_dir))
    missing = [m for m in FAMILY_MODELS if not _has(ctx, m) and m not in withheld_fits]
    if missing:
        raise ScoringError(f"model families without frozen predictions: {missing}")
    out = {"season": ctx.season, "probabilities": "raw for every family and network (main: raw)", "models": {},
           "vs_reference": {}, "pairs": {},
           "bar_note": "the decision category comes only from the pre-selected final main model; these bar "
                       "conditions are descriptive", "coverage_note": coverage_note(ctx.season)}
    p_ref, ref_withheld = _p_or_withheld(ctx, "reference")
    for name in FAMILY_MODELS:
        p, withheld = _p_or_withheld(ctx, name)
        if withheld:
            out["models"][name] = out["vs_reference"][name] = withheld
            continue
        ll = foul_eval.mean_log_loss(y, p)
        skill = foul_eval.mcfadden(ll, foul_eval.base_rate_log_loss(y, base))
        vs_ref = ref_withheld or foul_analysis.paired_comparison(ctx.season, y, p, p_ref, games, plan=plan)
        out["models"][name] = {"log_loss": ll, "mcfadden": skill, "roc_auc": foul_eval.roc_auc(y, p),
                               "pr_auc": foul_eval.pr_auc(y, p),
                               "bar_conditions_descriptive": ref_withheld or foul_spec.season_conditions(
                                   skill, tuple(vs_ref["interval_95"]))}
        out["vs_reference"][name] = vs_ref
    for a, b in FAMILY_PAIRS:
        out["pairs"][f"{a} - {b}"] = foul_analysis.paired_comparison(ctx.season, y, _p(ctx, a), _p(ctx, b), games,
                                                                     plan=plan)
    return out


def step_subsets(ctx: ScoringContext) -> dict:
    """[G] Declared subsets for the final main model and the reference: the scored season (subset streams
    [SEED, k, 1000 + j]) and the training seasons out of fold (labelled; [SEED, 0, 1000 + j] and [SEED, 0, 1100 + i])."""
    from whistle_research import foul_analysis

    train = training_rows(ctx)
    y_train = train["targets"][PRIMARY_TARGET].to_numpy(dtype=float)
    rates = foul_analysis.subset_base_rates(train["frame"], y_train)
    out = {"scored": foul_analysis.subset_metrics(
        ctx.season, ctx.features, _y(ctx), _p(ctx, "main"), _p(ctx, "reference"), _base_rate(ctx),
        source="test" if ctx.mode != "dev" else "dev_evaluation", k=_k(ctx), plan=_plan(ctx), subset_rates=rates),
        "coverage_note": coverage_note(ctx.season)}
    out["training_out_of_fold"] = {**foul_analysis.subset_metrics(
        train["seasons"], train["frame"], y_train, _oof(ctx, "main"), _oof(ctx, "reference"), _base_rate(ctx),
        source="out_of_fold", k=0, subset_rates=rates, by_season=True, training_seasons=train["seasons"]),
        "label": OOF_LABEL}
    return out


def step_foul_types(ctx: ScoringContext) -> dict:
    """[H] Shooting and non-shooting foul models (raw): skill over their pooled training base rates, AUC, top 10
    features by mean |SHAP| on the D sample (withheld if the additivity check fails)."""
    from whistle_research import foul_analysis

    present = [t for t in TYPE_TARGETS if t in ctx.targets.columns and _has(ctx, t)]
    if len(present) != len(TYPE_TARGETS):
        raise ScoringError(f"foul-type targets or models missing: {sorted(set(TYPE_TARGETS) - set(present))}")
    shap = {t: _shap(ctx, t) for t in present}
    return {**foul_analysis.foul_type_summary(
        ctx.season, {t: _y(ctx, t) for t in present}, {t: _p(ctx, t) for t in present},
        {t: _base_rate(ctx, t) for t in present},
        shap_by_type={t: (v if v.get("withheld") else _public(v)) for t, v in shap.items()}),
        "coverage_note": coverage_note(ctx.season)}


def _declared_frame(ctx: ScoringContext, positions, declared):
    """Declared feature values of the SHAP rows (prev_end as its category code) plus the season column."""
    import pandas as pd
    from whistle_research import foul_model

    x = pool(ctx)[positions]
    out = pd.DataFrame({name: x[:, foul_model.column_indices([name])[0]] for name in declared})
    out.insert(0, "season", ctx.features["season"].astype(str).to_numpy()[positions])
    return out


def _table_row(result: Mapping | None, group: str):
    if not result:
        return None
    rows = result.get("table") or []
    return next((r for r in rows if isinstance(r, Mapping) and r.get("group") == group), None)


def step_players(ctx: ScoringContext) -> dict:
    """[I] (i) player on-court effects (offset: main without the lineup groups; out-of-fold on training, frozen on the
    test season; training lambda on the test season) with replication; (ii) lineup profiles and bigs: SHAP reads, PDP
    and the lineup_profiles ablation, the hack-a-player PDP (clock > 120) and the intentional-fouling PDP
    (endgame_window = 1) of off_lineup_ft_pct_min with its D interaction; (iii) stars and usage: SHAP and PDP."""
    import numpy as np
    from whistle_research import foul_analysis, foul_features

    out = {"coverage_note": coverage_note(ctx.season)}
    train = training_rows(ctx)
    trained = foul_analysis.player_effects(train["seasons"], train["lineups"],
                                           train["targets"][PRIMARY_TARGET].to_numpy(dtype=float),
                                           _oof(ctx, "main_no_lineup"), k=0)
    out["training_out_of_fold"] = {**trained, "label": OOF_LABEL}
    test = foul_analysis.player_effects(ctx.season, ctx.lineups, _y(ctx), _p(ctx, "main_no_lineup"), k=_k(ctx),
                                        penalty=trained["penalty"]["lambda"])
    out["test"] = test
    out["eligibility"] = foul_analysis.eligibility_counts(train["lineups"], ctx.lineups)
    out["replication"] = foul_analysis.player_replication([*train["seasons"], ctx.season], trained, test)
    shap = _shap(ctx)
    endgame = ctx.features["endgame_window"].to_numpy(dtype=float) == 1
    ablation = _table_row(ctx.cache.get("drop_group"), "lineup_profiles")
    sets = {label: (foul_features.FEATURE_GROUPS[f] if isinstance(f, str) else f) for label, f in PROFILE_SETS.items()}
    for label, features in sets.items():
        record = {"pdp": _pdp(ctx, features, label=label)}
        if shap.get("withheld"):
            record["shap"] = {"withheld": True, "reason": shap["reason"]}
        else:
            positions = shap["positions"]
            record["shap"] = foul_analysis.feature_profile_summary(
                ctx.season, shap["declared_values"], _declared_frame(ctx, positions, shap["declared"]),
                list(features), endgame[positions])
        if label in ("lineup_profiles", "bigs"):
            record["lineup_profiles_ablation_A"] = ablation
        out[label] = record
    clock = ctx.features["clock"].to_numpy(dtype=float)
    out["hack_a_player"] = _pdp(ctx, [HACK_FEATURE], row_mask=clock > HACK_CLOCK_SECONDS,
                                label=f"clock > {HACK_CLOCK_SECONDS:g} (outside the last 2 minutes of a period)")
    interactions = _shap_interactions(ctx)
    pair = (interactions if interactions.get("withheld") else
            next((r for r in interactions.get("named", []) if r["feature_a"] == HACK_FEATURE), None))
    out["intentional_fouling_when_trailing"] = {
        "pdp": _pdp(ctx, [HACK_FEATURE], row_mask=np.asarray(endgame, dtype=bool), label="endgame_window == 1"),
        "shap_interaction": pair}
    return out


def _metadata(ctx: ScoringContext):
    import pandas as pd

    path = Path(ctx.inputs.get("metadata") or "")
    if path.is_dir():
        path = path / METADATA_FILE
    if not path.is_file():
        raise ScoringError("the 'metadata' input (Stage 1 game_metadata.csv) is required for the referee analysis")
    return pd.read_csv(path, dtype=str, keep_default_na=False, usecols=["game_id", "crew"])


def _crews(ctx: ScoringContext) -> dict:
    """{game_id: crew} from the Stage 1 metadata (outcome-free): the owner's crew rule, whatever its source. In a
    prospective run the games absent from the bound metadata (2026-27) take their crews from the prospective Stage 1
    metadata file, whose sha256 the verified registry records (checked before the attempt marker)."""
    import pandas as pd

    meta = _metadata(ctx)
    crews = dict(zip(meta["game_id"], meta["crew"]))
    if ctx.mode == "prospective":
        path = Path(ctx.inputs.get("prospective_metadata") or "")
        if not path.is_file():
            raise ScoringError("the prospective Stage 1 metadata (2026-27 crews) is required for the referee analysis")
        extra = pd.read_csv(path, dtype=str, keep_default_na=False, usecols=["game_id", "crew"])
        crews.update({g: c for g, c in zip(extra["game_id"], extra["crew"]) if g not in crews})
    return crews


def step_referees(ctx: ScoringContext) -> dict:
    """[J] (i)/(ii) official variance component (Laplace ML; VB cross-check), share of between-game variance and
    per-official conditional modes (offset: the drop-referee_crew model; metadata crews, unknown crews excluded and
    counted) on the scored season and the pooled training seasons out of fold; (iii) the referee_crew rows of A and
    B; (iv) the pbp-crew sensitivity vs the main model (raw, primary draw matrix)."""
    from whistle_research import foul_analysis

    crews = _crews(ctx)
    train = training_rows(ctx)
    y_train = train["targets"][PRIMARY_TARGET].to_numpy(dtype=float)
    return {"coverage_note": coverage_note(ctx.season),
            "crew_definition": foul_spec.CREW_RULE["current_game"],
            "test": foul_analysis.official_effects(ctx.season, ctx.features, _y(ctx), _p(ctx, "drop:referee_crew"),
                                                   crews),
            "training_out_of_fold": {**foul_analysis.official_effects(
                train["seasons"], train["frame"], y_train, _oof(ctx, "drop:referee_crew"), crews), "label": OOF_LABEL},
            "held_out_value": {"drop_group_A": _table_row(ctx.cache.get("drop_group"), "referee_crew"),
                               "add_one_B": _table_row(ctx.cache.get("add_one"), "referee_crew")},
            "pbp_crew_sensitivity": {"baseline": "main (raw)", **foul_analysis.paired_comparison(
                ctx.season, _y(ctx), _p(ctx, CREW_PBP_VARIANT), _p(ctx, MAIN_RAW), _games(ctx), plan=_plan(ctx))}}


def _crowd(ctx: ScoringContext, seasons) -> object:
    """Crowd rows of ``seasons`` from one locked read of the training seasons and the scored season (cached)."""
    directory = ctx.inputs.get("crowd")
    if directory is None:
        raise ScoringError("the 'crowd' input (Stage 2 crowd directory) is required")
    # The prospective build has no crowd table (foul_prospective builds state, sequences and features only), so a
    # prospective run reads the training seasons' crowd rows alone; K reports the scored season's L2M part as missing.
    every = sorted({*ctx.split.train_seasons, *(() if ctx.mode == "prospective" else (ctx.season,))})
    table = _cached(ctx, "crowd", lambda: locked_read(ctx, "crowd", lambda: load_crowd(Path(directory), every)))
    wanted = [seasons] if isinstance(seasons, str) else list(seasons)
    return table[table["season"].astype(str).isin(wanted)].reset_index(drop=True)


def load_crowd(directory: Path, seasons) -> object:
    """Rows of ``seasons`` of the Stage 2 crowd table (``foul-crowd-v3``: ``locked/crowd/<season>.pkl``).

    The L2M flag is score-derived, so the table is locked per season and read only through
    ``foul_lock.load_locked_frame``; the locked manifest must equal the one ``crowd_report.json`` records.
    """
    seasons = [seasons] if isinstance(seasons, str) else list(seasons)
    report = json.loads((directory / CROWD_REPORT).read_text(encoding="utf-8"))
    recorded = ((report.get("outputs") or {}).get(CROWD_TABLE) or {}).get("manifest_sha256")
    if recorded is None or foul_lock.locked_manifest_sha256(directory, CROWD_TABLE) != recorded:
        raise ScoringError("the locked crowd manifest differs from crowd_report.json")
    crowd = foul_lock.load_locked_frame(directory, CROWD_TABLE, seasons,
                                        purpose=f"{RUNNER_VERSION}: crowd table of {seasons} (analysis K)")
    return crowd[crowd["season"].astype(str).isin(seasons)].copy()


def step_crowd(ctx: ScoringContext) -> dict:
    """[K] The L2M attendance model on the pooled training seasons and on the declared test fit set (2024-25 regular
    season; 2025-26 reported as missing, not fitted), and the all-games home effect by season with the pooled-training
    2020-21 contrast."""
    import pandas as pd
    from whistle_research import foul_analysis

    train = training_rows(ctx)
    y_train = train["targets"][PRIMARY_TARGET].to_numpy(dtype=float)
    out = {"coverage_note": coverage_note(ctx.season),
           "l2m_training": foul_analysis.crowd_l2m_model(train["seasons"], train["frame"], y_train,
                                                         _crowd(ctx, train["seasons"]))}
    if ctx.mode == "dev" or ctx.season in L2M_FIT_SETS:
        types = L2M_FIT_SETS.get(ctx.season, tuple(foul_spec.GAME_TYPES))
        mask = ctx.features["game_type"].astype(str).isin(types).to_numpy()
        frame = ctx.features[mask].reset_index(drop=True)
        out["l2m_scored"] = {**foul_analysis.crowd_l2m_model(ctx.season, frame, _y(ctx)[mask],
                                                             _crowd(ctx, ctx.season)),
                             "fit_set_game_types": list(types),
                             **({"note": "development code path"} if ctx.mode == "dev" else {})}
    else:
        out["l2m_scored"] = {"available": False, "reason": f"{ctx.season} has no L2M attendance: reported as missing, "
                                                           "not fitted (spec 10K)"}
    pooled = pd.concat([train["frame"], ctx.features], ignore_index=True)
    out["home_effect_by_season"] = foul_analysis.home_effect_by_season(
        [*train["seasons"], ctx.season], pooled, [*y_train, *_y(ctx)], pooled_seasons=train["seasons"])
    return out


def step_history(ctx: ScoringContext) -> dict:
    """[L] Two offset logistic regressions (foul_differential + recent_foul; foul_differential + lag_1..lag_10;
    offset: main without game_flow) on the scored season and the training seasons out of fold, 200 shared
    game-bootstrap refits; the history_lags group added to the main model vs the main model (raw, primary draw
    matrix)."""
    from whistle_research import foul_analysis

    train = training_rows(ctx)
    return {"scored": foul_analysis.history_models(ctx.season, ctx.features, _y(ctx), _p(ctx, "main_no_gameflow"),
                                                   k=_k(ctx)),
            "training_out_of_fold": {**foul_analysis.history_models(
                train["seasons"], train["frame"], train["targets"][PRIMARY_TARGET].to_numpy(dtype=float),
                _oof(ctx, "main_no_gameflow"), k=0), "label": OOF_LABEL},
            "history_added": {"baseline": "main (raw)", **foul_analysis.paired_comparison(
                ctx.season, _y(ctx), _p(ctx, "history_added"), _p(ctx, MAIN_RAW), _games(ctx), plan=_plan(ctx))},
            "coverage_note": coverage_note(ctx.season)}


def step_learning_curve(ctx: ScoringContext) -> dict:
    """[M] Skill of the 18 frozen subset models on the scored season (base rate: the pooled training rate) vs
    training possessions; power-law fit and extrapolation (descriptive)."""
    import pandas as pd
    from whistle_research import foul_analysis, foul_eval, foul_model

    _seasons_guard(ctx.season)
    y, base = _y(ctx), _base_rate(ctx)
    ll_base = foul_eval.base_rate_log_loss(y, base)
    points = []
    for name, model in tabular_models(ctx).items():
        if not name.startswith("lc:"):
            continue
        _, fraction, seed = name.split(":")
        points.append({"n": float(model.train["rows"]), "games": int(model.train["games"]), "fraction": float(fraction),
                       "seed": float(seed), "skill": foul_eval.mcfadden(foul_eval.mean_log_loss(y, _p(ctx, name)),
                                                                        ll_base), "season": ctx.season})
    expected = len(foul_model.LC_FRACTIONS) * len(foul_model.LC_SEEDS)
    if len(points) != expected:
        raise ScoringError(f"{len(points)} learning-curve models, {expected} declared")
    substitutions = {}
    for name, model in tabular_models(ctx).items():
        if name.startswith("lc:") and model.kind == "tree":
            frame = model_frame(ctx, model)
            substitutions[name] = foul_analysis.nan_as_zero_report(model.estimator, frame[list(model.design)],
                                                                   games=_games(ctx))
    return {"points": points, "fit": foul_analysis.learning_curve(ctx.season, pd.DataFrame(points), k=_k(ctx)),
            "n_unit": "training possessions", "missing_value_handling": substitutions,
            "coverage_note": coverage_note(ctx.season)}


def step_calibration(ctx: ScoringContext) -> dict:
    """[N] Reliability (10 equal-count bins), slope/intercept and the classification report at the out-of-fold
    threshold; overall, end game and other."""
    from whistle_research import foul_analysis

    return {**foul_analysis.calibration_report(ctx.season, _y(ctx), _p(ctx, "main"), _base_rate(ctx),
                                               ctx.features["period"], ctx.features["clock"],
                                               threshold=_threshold(ctx)),
            "coverage_note": coverage_note(ctx.season)}


def step_playoffs_alone(ctx: ScoringContext) -> dict:
    """[O] The 2025-26 playoffs alone (descriptive; not a bar test; bootstrap [SEED, 2, 1008] within those games)."""
    from whistle_research import foul_analysis, foul_eval

    mask = (ctx.features["game_type"].astype(str) == "playoffs").to_numpy()
    if mask.sum() == 0:
        raise ScoringError(f"{ctx.season} has no playoff rows")
    frame = ctx.features[mask].reset_index(drop=True)
    y, games = _y(ctx)[mask], _games(ctx)[mask]
    p_model = _p(ctx, "main")[mask]
    p_ref, withheld = _p_or_withheld(ctx, "reference")
    p_ref = None if p_ref is None else p_ref[mask]
    _seasons_guard(ctx.season)
    stream = foul_eval.subset_stream(_k(ctx), "playoffs")
    plan = foul_eval.GameBootstrap(games, stream)
    threshold = _threshold(ctx)
    return {"note": "descriptive; not a bar test", "coverage_note": PLAYOFF_GAP_2025_26,
            "games": int(len(set(games))), "rows": int(mask.sum()),
            "bar_rule_values": withheld or foul_eval.bar_test(y, p_model, p_ref, games, _base_rate(ctx), stream,
                                                              plan=plan),
            "paired_auc": withheld or foul_eval.paired_auc_bootstrap(y, p_model, p_ref, games, stream, plan=plan),
            "model": foul_eval.secondary_metrics(y, p_model, _base_rate(ctx), threshold=threshold),
            "reference": withheld or foul_eval.secondary_metrics(y, p_ref, _base_rate(ctx), threshold=threshold),
            "calibration": foul_analysis.calibration_report(ctx.season, y, p_model, _base_rate(ctx), frame["period"],
                                                            frame["clock"], threshold=threshold)}


# --- ledger ------------------------------------------------------------------------

def ledger_path() -> Path:
    return foul_freeze._repo_root() / LEDGER_RELPATH


def _parse_ledger(data: bytes | None, where: str) -> list[dict]:
    if data is None:
        return []
    try:
        ledger = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RunnerRefusal(f"the scoring ledger in {where} is not valid JSON: {exc}") from None
    entries = ledger.get("entries") if isinstance(ledger, Mapping) else None
    if not isinstance(ledger, Mapping) or ledger.get("ledger_version") != LEDGER_VERSION or not isinstance(entries, list) \
            or not all(isinstance(e, Mapping) and e.get("event") in EVENTS for e in entries):
        raise RunnerRefusal(f"the scoring ledger in {where} is malformed")
    return [dict(e) for e in entries]


def _committed(ref: str) -> bytes | None:
    """Ledger bytes at ``ref`` of this checkout (hardened git); None if the file is absent there. Refuses if git
    cannot tell."""
    if foul_freeze._git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is None:
        raise RunnerRefusal(f"git cannot resolve {ref}")
    if foul_freeze._git("cat-file", "-e", f"{ref}:{LEDGER_RELPATH}") is None:
        return None
    data = foul_freeze._git("cat-file", "blob", f"{ref}:{LEDGER_RELPATH}", binary=True)
    if data is None:
        raise RunnerRefusal(f"git cannot read the ledger at {ref}")
    return data


def _attempt_marker(season: str) -> Path:
    return foul_freeze._repo_root() / ATTEMPTS_RELDIR / (season + ".json")


def _ledger_history() -> dict:
    """{commit: entries} for every committed version of the ledger reachable from any local ref or reflog entry (a
    reset, stash or checkout cannot hide a scoring that was committed in this checkout). Refuses if git cannot tell,
    and in a shallow repository, whose history may lack the commits that recorded a scoring."""
    shallow = foul_freeze._git("rev-parse", "--is-shallow-repository")
    if shallow is None or shallow.strip() not in ("true", "false"):
        raise RunnerRefusal("git cannot tell whether this checkout is shallow")
    if shallow.strip() == "true":
        raise RunnerRefusal("this checkout is a shallow clone: its history may lack committed scoring records; score "
                            "from a full clone")
    listed = foul_freeze._git("log", "--all", "--reflog", "--format=%H", "--", LEDGER_RELPATH)
    if listed is None:
        raise RunnerRefusal("git cannot list the committed versions of the scoring ledger")
    history = {}
    for commit in dict.fromkeys(filter(None, listed.split())):
        if foul_freeze._git("cat-file", "-e", f"{commit}:{LEDGER_RELPATH}") is None:
            continue  # the commit deleted the file; its parent version is listed too
        data = foul_freeze._git("cat-file", "blob", f"{commit}:{LEDGER_RELPATH}", binary=True)
        if data is None:
            raise RunnerRefusal(f"git cannot read the ledger at {commit}")
        history[commit] = _parse_ledger(data, f"commit {commit[:12]}")
    return history


def freeze_pin_problems(entries, freeze: Mapping) -> list[str]:
    """Ledger entries that were not made under ``freeze`` ({manifest_sha256, tag_commit[, spec_sha256]}): one freeze
    scores both test seasons and the prospective season (spec section 12: no re-freeze)."""
    problems = []
    for entry in entries:
        for key in FREEZE_KEYS:
            if key in freeze and (key in entry or key != "spec_sha256") and entry.get(key) != freeze[key]:
                problems.append(f"{entry.get('event')} {entry.get('season')}: {key} {entry.get(key)!r} differs from "
                                f"the verified freeze ({freeze[key]!r})")
    return problems


def check_ledger(season: str, *, remote: bool, freeze: Mapping | None = None, prospective: bool = False) -> dict:
    """Refuse if ``season`` was ever scored (working tree, HEAD, any committed version reachable from a local ref or
    reflog, origin/main; for the prospective season also origin's ``PROSPECTIVE_RECORD_REF``) or the ledger is
    uncommitted; with ``freeze``, also refuse if any entry was made under another freeze. ``prospective``: the run is
    a clean checkout of the tag (HEAD = the tag commit, phase 3), whose committed ledger is the tag's (none), so the
    working-tree ledger must instead be origin/main's committed ledger byte for byte (HEAD's only while origin/main
    has none; checked when ``remote``): the 2026-27 entries are appended to the ledger that holds the test
    seasons, and that ledger is what the publish step (``publish_prospective``) appends to main."""
    path = ledger_path()
    local = path.read_bytes() if path.is_file() else None
    head = _committed("HEAD")
    if local != head and not prospective:
        raise RunnerRefusal("the scoring ledger has uncommitted changes; commit it before scoring")
    sources = {"working_tree": _parse_ledger(local, "the working tree"), "HEAD": _parse_ledger(head, "HEAD")}
    history = _ledger_history()
    for commit, entries in history.items():
        sources[f"commit {commit[:12]}"] = entries
    start = head
    remote_records = 0
    if remote:  # fresh hardened clones of origin, never this checkout's refs or configuration
        try:
            found, data = foul_freeze.remote_branch_blob(LEDGER_REMOTE_BRANCH, LEDGER_RELPATH)
        except foul_freeze.FreezeError as exc:
            raise RunnerRefusal(f"cannot read {foul_freeze.REMOTE}/{LEDGER_REMOTE_BRANCH} to check the ledger: "
                                f"{exc}") from None
        where = f"{foul_freeze.REMOTE}/{LEDGER_REMOTE_BRANCH}"
        sources[where] = _parse_ledger(data if found else None, where)
        if found:
            start = data
        if prospective:  # a pushed record ref of an earlier prospective run (its records are not on a branch)
            try:
                commit, record = foul_freeze.remote_ref_blob(PROSPECTIVE_RECORD_REF, LEDGER_RELPATH)
            except foul_freeze.FreezeError as exc:
                raise RunnerRefusal(f"cannot read {foul_freeze.REMOTE} {PROSPECTIVE_RECORD_REF} to check the "
                                    f"ledger: {exc}") from None
            if commit is not None:
                where = f"{foul_freeze.REMOTE} {PROSPECTIVE_RECORD_REF} ({commit[:12]})"
                sources[where] = _parse_ledger(record, where)
                remote_records = 1
    for where, entries in sources.items():
        if any(e.get("season") == season and e.get("event") != "decision_recorded" for e in entries):
            raise RunnerRefusal(f"{season} already has a scoring receipt in the ledger ({where}); "
                                "each test season is scored exactly once")
    if _attempt_marker(season).exists():
        raise RunnerRefusal(f"an attempt marker for {season} exists ({ATTEMPTS_RELDIR}); it was already scored")
    if remote and prospective and local != start:
        raise RunnerRefusal(f"the scoring ledger differs from {foul_freeze.REMOTE}/{LEDGER_REMOTE_BRANCH}'s committed "
                            f"ledger; the prospective run starts from it (copy it into the working tree: git show "
                            f"{foul_freeze.REMOTE}/{LEDGER_REMOTE_BRANCH}:{LEDGER_RELPATH})")
    if freeze is not None:
        problems = sorted({p for entries in sources.values() for p in freeze_pin_problems(entries, freeze)})
        if problems:
            raise RunnerRefusal(f"the ledger records scoring under another freeze: {problems[:5]}")
    return {"ledger_sha256": hashlib.sha256(local).hexdigest() if local is not None else None,
            "entries": len(sources["working_tree"]), "committed_versions_checked": len(history),
            **({"remote_record_ref_checked": remote_records} if remote and prospective else {})}


def _git_identity() -> list[str]:
    """``-c`` settings naming the commit identity: the checkout's own (local configuration) if set, else
    ``RUNNER_GIT_IDENTITY``; commit signing and hooks are off for these machine commits."""
    settings = ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    name, email = foul_freeze._git("config", "--get", "user.name"), foul_freeze._git("config", "--get", "user.email")
    if not (name and name.strip() and email and email.strip()):
        settings += ["-c", f"user.name={RUNNER_GIT_IDENTITY[0]}", "-c", f"user.email={RUNNER_GIT_IDENTITY[1]}"]
    return settings


def commit_paths(paths, message: str) -> str:
    """Commit exactly ``paths`` (repository-relative; nothing else staged is included) with the hardened git;
    returns the new commit id. Raises ``RunnerRefusal`` on any git failure."""
    paths = [str(p) for p in paths]
    if foul_freeze._git("add", "--", *paths) is None:
        raise RunnerRefusal(f"git add failed for {paths}")
    if foul_freeze._git(*_git_identity(), "commit", "--no-verify", "--quiet", "-m", message, "--only", "--",
                        *paths) is None:
        raise RunnerRefusal(f"git commit failed for {paths}")
    head = foul_freeze._git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head is None:
        raise RunnerRefusal("git cannot resolve the new commit")
    return head.strip()


def _tree_with(base: str | None, parts: list[str], blob: str) -> str:
    """Object id of tree ``base`` (None: empty) with the path ``parts`` set to the regular-file blob ``blob`` (git
    plumbing only: no index, HEAD or working-tree change)."""
    entries = {}
    if base is not None:
        listing = foul_freeze._git("ls-tree", "-z", base)
        if listing is None:
            raise RunnerRefusal(f"git cannot list tree {base}")
        for record in filter(None, listing.split("\0")):
            head, _, name = record.partition("\t")
            entries[name] = head
    name, rest = parts[0], parts[1:]
    if rest:
        current = entries.get(name, "").split()
        sub = current[2] if len(current) == 3 and current[1] == "tree" else None
        entries[name] = f"040000 tree {_tree_with(sub, rest, blob)}"
    else:
        entries[name] = f"100644 blob {blob}"
    out = foul_freeze._git("mktree", "-z", stdin="".join(f"{head}\t{n}\0" for n, head in entries.items()).encode())
    if out is None or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", out.decode().strip()):
        raise RunnerRefusal("git mktree failed")
    return out.decode().strip()


def _log_in_head_reflog(commit: str, message: str) -> None:
    """Enter ``commit`` in HEAD's reflog without changing what HEAD names: HEAD is pointed at ``commit`` and back at
    once (``--no-deref``; a symbolic HEAD is re-attached to its branch, which never moves), with
    ``core.logAllRefUpdates`` forced on. The index and the working tree are untouched. A record commit on a non-branch
    ref has no reflog of its own and one ``git update-ref -d`` would erase every local trace of it; HEAD's reflog
    survives that (review finding F2). Raises ``RunnerRefusal`` unless HEAD is restored and the reflog holds
    ``commit``."""
    log = ("-c", "core.logAllRefUpdates=true")
    symbolic = foul_freeze._git("symbolic-ref", "--quiet", "HEAD")
    head = foul_freeze._git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head is None:
        raise RunnerRefusal("git cannot resolve HEAD")
    head = head.strip()
    moved = foul_freeze._git(*log, "update-ref", "--no-deref", "-m", f"{message} [record]", "HEAD", commit, head)
    if symbolic is not None:
        back = foul_freeze._git(*log, "symbolic-ref", "-m", f"{message} [back to the checkout]", "HEAD",
                                symbolic.strip())
    else:
        back = foul_freeze._git(*log, "update-ref", "--no-deref", "-m", f"{message} [back to the checkout]", "HEAD",
                                head, *((commit,) if moved is not None else ()))
    now = foul_freeze._git("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    now_symbolic = foul_freeze._git("symbolic-ref", "--quiet", "HEAD")
    if back is None or now is None or now.strip() != head or (now_symbolic or "").strip() != (symbolic or "").strip():
        raise RunnerRefusal(f"git could not restore HEAD to {head} after logging the record {commit}")
    logged = foul_freeze._git("log", "--walk-reflogs", "--format=%H", "-n", "4", "HEAD")
    if moved is None or logged is None or commit not in logged.split():
        raise RunnerRefusal(f"git did not enter the record {commit} in HEAD's reflog")


def record_paths(paths, message: str, ref: str) -> str:
    """Commit exactly ``paths`` (repository-relative, their working-tree bytes) on the local ``ref`` (parent: the
    ref's tip, else HEAD) with git plumbing; what HEAD names, the index and the working tree are unchanged. Used for
    the prospective season, whose lock phase 3 requires HEAD to stay the tag commit; the commit is also entered in
    HEAD's reflog (``_log_in_head_reflog``), so ``_ledger_history`` (every local ref and reflog) sees the ledger
    versions committed here even after the ref is deleted. Returns the new commit id."""
    tip = foul_freeze._git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    parent = (tip or foul_freeze._git("rev-parse", "--verify", "--quiet", "HEAD^{commit}") or "").strip()
    tree = foul_freeze._git("rev-parse", "--verify", "--quiet", f"{parent}^{{tree}}") if parent else None
    if not parent or tree is None:
        raise RunnerRefusal(f"git cannot resolve the parent of {ref}")
    tree = tree.strip()
    for rel in [str(p) for p in paths]:
        data = (foul_freeze._repo_root() / rel).read_bytes()
        blob = foul_freeze._git("hash-object", "-w", "--stdin", stdin=data)
        if blob is None:
            raise RunnerRefusal(f"git hash-object failed for {rel}")
        tree = _tree_with(tree, rel.split("/"), blob.decode().strip())
    commit = foul_freeze._git(*_git_identity(), "commit-tree", tree, "-p", parent, "-m", message)
    if commit is None:
        raise RunnerRefusal(f"git commit-tree failed for {paths}")
    commit = commit.strip()
    if foul_freeze._git("update-ref", "-m", message, ref, commit, *((tip.strip(),) if tip else ("",))) is None:
        raise RunnerRefusal(f"git update-ref {ref} failed")
    _log_in_head_reflog(commit, message)
    return commit


def _record(season: str, paths, message: str) -> str:
    """The runner's commit of its single-scoring records: on HEAD (test seasons), on ``PROSPECTIVE_RECORD_REF``
    without moving HEAD (the prospective season, lock phase 3)."""
    if season == PROSPECTIVE_SEASON:
        return record_paths(paths, message, PROSPECTIVE_RECORD_REF)
    return commit_paths(paths, message)


def _committed_base(season: str) -> bytes | None:
    """The committed ledger an append for ``season`` must start from: HEAD's, or for the prospective season the
    tip of ``PROSPECTIVE_RECORD_REF`` when it exists."""
    if season == PROSPECTIVE_SEASON and foul_freeze._git("rev-parse", "--verify", "--quiet",
                                                         f"{PROSPECTIVE_RECORD_REF}^{{commit}}") is not None:
        return _committed(PROSPECTIVE_RECORD_REF)
    return _committed("HEAD")


def _marker_rel(season: str) -> str:
    """Repository-relative path of the runner's attempt marker of ``season``."""
    return foul_freeze.repo_relative(_attempt_marker(season))


def append_ledger(entry: Mapping) -> str:
    """Append one entry (prior entries are kept byte-for-byte as JSON values); returns the new ledger sha256."""
    if entry.get("event") not in EVENTS:
        raise ValueError(f"unknown ledger event {entry.get('event')!r}")
    path = ledger_path()
    entries = _parse_ledger(path.read_bytes() if path.is_file() else None, "the working tree")
    ledger = {"ledger_version": LEDGER_VERSION, "study": foul_freeze.STUDY, "entries": [*entries, _jsonable(entry)]}
    data = (json.dumps(ledger, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temp.open("xb") as stream:
        stream.write(data)
    os.replace(temp, path)
    return hashlib.sha256(data).hexdigest()


def ledger_entries() -> list[dict]:
    path = ledger_path()
    return _parse_ledger(path.read_bytes() if path.is_file() else None, "the working tree")


# --- final scoring -------------------------------------------------------------------

def _new_output(output) -> Path:
    output = Path(output)
    if output.exists():
        raise RunnerRefusal(f"{output} exists; every run writes a new directory")
    return output


def _repo_output(output) -> tuple[Path, str]:
    """A new output directory inside the repository (ledger paths stay portable)."""
    output = _new_output(output)
    try:
        return output, foul_freeze.repo_relative(output)
    except foul_freeze.FreezeError as exc:
        raise RunnerRefusal(str(exc)) from None


def _refuse_unless_canonical(freeze_manifest) -> Path:
    canonical = foul_freeze.manifest_path()
    if Path(freeze_manifest).resolve() != canonical.resolve():
        raise RunnerRefusal(f"the freeze manifest must be {foul_freeze.MANIFEST_RELPATH} in this repository")
    if Path(foul_lock.REPO_ROOT).resolve() != foul_freeze._repo_root():
        raise RunnerRefusal("foul_lock and foul_freeze disagree on the repository root")
    return canonical


def _verified_manifest(canonical: Path) -> tuple[dict, dict, bytes]:
    report = foul_freeze.verify_report(canonical, deep=True)
    if not report["ok"]:
        failed = {k: v["problems"] for k, v in report["checks"].items() if not v["ok"]}
        raise RunnerRefusal(f"foul_freeze verification failed: {json.dumps(failed, sort_keys=True)[:2000]}")
    data = canonical.read_bytes()
    if hashlib.sha256(data).hexdigest() != report["manifest_sha256"]:
        raise RunnerRefusal("the freeze manifest changed during verification")
    return json.loads(data.decode("utf-8")), report, data


def withheld_models(model_dir, key: str = "withheld") -> dict:
    """{name: reason} of the fit-all manifest's withheld fits (logistic or reference nonconvergence; spec 6, 10F);
    ``key="oof_withheld"``: withheld out-of-fold predictions."""
    try:
        manifest = json.loads((Path(model_dir) / TABULAR_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    withheld = manifest.get(key) or {}
    return {str(k): str(v) for k, v in withheld.items()} if isinstance(withheld, Mapping) else {}


def frozen_inputs_problems(model_dir, inputs: Mapping) -> list[str]:
    """Everything a one-shot scoring needs, checked before anything is read (fail closed; also at freeze time):
    every non-sequence registry model in the fit-all manifest (or, for the logistic and reference fits only, a
    recorded withheld entry), the five sequence networks, the threshold and out-of-fold files (with every out-of-fold
    variant column that was not withheld and the calibrated main column), and the sequence, crowd and metadata inputs
    (their binding to the committed Stage 1/Stage 2 hashes is ``stage2_binding_problems``)."""
    import pandas as pd
    from whistle_research import foul_model

    problems = []
    directory = Path(model_dir)
    try:
        manifest = json.loads((directory / TABULAR_MANIFEST).read_text(encoding="utf-8"))
        listed = set(manifest.get("models", {}))
    except (OSError, ValueError) as exc:
        return [f"the model manifest is unreadable: {exc}"]
    withheld = withheld_models(directory)
    oof_withheld = withheld_models(directory, "oof_withheld")
    wrongly = sorted(n for n in {**withheld, **oof_withheld} if n not in foul_model.VARIANTS
                     or foul_model.variant(n).kind not in WITHHOLDABLE_KINDS)
    if wrongly:
        problems.append(f"only logistic and reference fits may be withheld, not {wrongly}")
    missing = [n for n in foul_model.default_variant_names() if n not in listed and n not in withheld]
    if missing:
        problems.append(f"the fit-all manifest lacks registry models {missing}")
    for name in foul_model.SEQUENCE_VARIANTS:
        head = directory / SEQUENCE_DIR / name
        if not head.is_dir() or not any(head.iterdir()):
            problems.append(f"no frozen sequence network {SEQUENCE_DIR}/{name}")
    if not (directory / THRESHOLD_FILE).is_file():
        problems.append(f"{THRESHOLD_FILE} is missing")
    oof_path = directory / OOF_FILE
    if not oof_path.is_file():
        problems.append(f"{OOF_FILE} is missing")
    else:
        columns = set(pd.read_pickle(oof_path).columns)
        lacking = [n for n in (*foul_model.OOF_VARIANTS, "main@calibrated") if n not in columns
                   and n not in withheld and n not in oof_withheld]
        if lacking:
            problems.append(f"{OOF_FILE} lacks out-of-fold columns {lacking}")
    for name in REQUIRED_INPUTS:
        if name not in inputs:
            problems.append(f"the '{name}' input is not bound")
    return problems


WITHHOLDABLE_KINDS = ("logistic", "reference")


def metadata_binding_problems(path) -> list[str]:
    """Spec section 2 (owner crew rule): the 'metadata' input must be byte-identical to the bound Stage 1
    ``game_metadata.csv`` (its sha256 equals the Stage 1 receipt's output entry)."""
    if path is None:
        return []
    target = Path(path)
    if target.is_dir():
        target = target / METADATA_FILE
    try:
        receipt = json.loads((foul_freeze._repo_root() / STAGE1_RECEIPT_RELPATH).read_text(encoding="utf-8"))
        expected = receipt["outputs"][METADATA_FILE]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"the Stage 1 receipt does not bind {METADATA_FILE}: {exc!r}"]
    if not target.is_file() or foul_freeze.sha256_file(target) != expected:
        return [f"the 'metadata' input is not the bound Stage 1 {METADATA_FILE} ({STAGE1_RECEIPT_RELPATH})"]
    return []


def stage2_binding_problems(features_dir, inputs: Mapping) -> list[str]:
    """Spec section 3: the feature directory, the sequence store and the crowd table must be the bound Stage 2 runs
    (their receipts' sha256 equal the committed alignment report's); the metadata input must be the bound Stage 1
    ``game_metadata.csv`` (``metadata_binding_problems``)."""
    from whistle_research import foul_model

    problems = []
    try:
        foul_model.check_stage2_binding(features_dir)
        binding = foul_model.stage2_binding()
    except foul_model.ModelError as exc:
        return [str(exc)]
    for name, relpath, key in (("sequences", "receipt.json", "sequences_receipt_sha256"),
                               ("crowd", CROWD_REPORT, "crowd_report_sha256")):
        path = inputs.get(name)
        if path is None:
            continue
        target = Path(path) / relpath
        if not target.is_file() or foul_freeze.sha256_file(target) != binding.get(key):
            problems.append(f"the '{name}' input is not the bound Stage 2 run ({key})")
    return problems + metadata_binding_problems(inputs.get("metadata"))


def model_binding_problems(model_dir, *, split: str = MODEL_SPLIT_NAMES["final"],
                           train_seasons=FINAL_TRAIN_SEASONS) -> list[str]:
    """Every frozen model must come from ``foul_model fit-all --split real`` / ``foul_seqmodel final --split real``
    and be trained on exactly ``train_seasons``: the fit-all manifest's split, each registry model's sidecar
    (bytes checked against the manifest) and each network's sidecar (``model.json``). Read from JSON only (no pickle
    is loaded); the runner re-checks the loaded models at scoring time."""
    directory = Path(model_dir)
    expected = sorted(str(s) for s in train_seasons)
    try:
        manifest = json.loads((directory / TABULAR_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"the model manifest is unreadable: {exc}"]
    problems = []
    if manifest.get("split") != split:
        problems.append(f"the models were fitted under split {manifest.get('split')!r}, not {split!r}")
    for name, entry in sorted((manifest.get("models") or {}).items()):
        sidecar = directory / TABULAR_SUBDIR / str((entry or {}).get("sidecar"))
        try:
            ok = sidecar.is_file() and foul_freeze.sha256_file(sidecar) == entry.get("sidecar_sha256")
            seasons = sorted(json.loads(sidecar.read_text(encoding="utf-8")).get("train", {}).get("seasons") or []) \
                if ok else None
        except (OSError, ValueError, AttributeError):
            ok, seasons = False, None
        if not ok:
            problems.append(f"{name}: the sidecar is missing or differs from the model manifest")
        elif seasons != expected:
            problems.append(f"{name} was trained on {seasons}, not {expected}")
    for network in NETWORKS:
        sidecar = directory / SEQUENCE_DIR / network / "model.json"
        try:
            training = json.loads(sidecar.read_text(encoding="utf-8")).get("training") or {}
        except (OSError, ValueError, AttributeError):
            problems.append(f"{SEQUENCE_DIR}/{network}: model.json is missing or unreadable")
            continue
        if sorted(training.get("seasons") or []) != expected:
            problems.append(f"{SEQUENCE_DIR}/{network} was trained on {training.get('seasons')}, not {expected}")
    return problems


def freeze_binding_problems(model_dir, features_dir, inputs: Mapping) -> list[str]:
    """Checked when the freeze manifest is built and by ``foul_freeze.verify_report`` (before the irreversible tag
    and before every scoring): the Stage 1/Stage 2 input bindings and the frozen models' split and training seasons
    (review finding L-6)."""
    return (stage2_binding_problems(features_dir, {"features": features_dir, **dict(inputs)})
            + model_binding_problems(model_dir))


REQUIRED_INPUTS = ("sequences", "crowd", "metadata")


def _score_season(season: str, freeze_manifest, output, *, mode: str, prospective: Mapping | None = None) -> dict:
    """Score one season exactly once: refusals and the completeness preflight, then the attempt marker and the
    ``scoring_started`` ledger entry (committed) BEFORE any feature, lineup or target of the season is read, then the
    run under the lock state evaluated before the marker. ``prospective`` (mode ``prospective``) is
    ``prospective_inputs``: the verified prospective build and metadata of 2026-27."""
    from whistle_research import foul_analysis

    foul_guard.install()
    if (mode == "prospective") != (prospective is not None) or (mode == "prospective") != (
            season == PROSPECTIVE_SEASON):
        raise RunnerRefusal("only the prospective mode scores the prospective season, with its verified inputs")
    violations_before, access_before = len(foul_guard.violations()), len(foul_lock.access_log())
    retries_before = len(_RETRIES)
    started_at, clock = _now(), time.perf_counter()
    output, output_rel = _repo_output(output)
    records = [LEDGER_RELPATH, _marker_rel(season)]
    if mode == "prospective":
        # spec prospective_protocol()['runner']: the output may not make phase 3 lock again, and every file the run
        # writes into the checkout must be one of its single-scoring records.
        problems = foul_lock.prospective_output_problems(output)
        if problems:
            raise RunnerRefusal(f"the prospective output directory is not allowed: {problems}")
        if not all(foul_lock.phase3_record(rel) for rel in records):
            raise RunnerRefusal(f"the runner's records {records} are not phase-3 single-scoring records")
    canonical = _refuse_unless_canonical(freeze_manifest)
    check_ledger(season, remote=False, prospective=mode == "prospective")
    manifest, report, manifest_bytes = _verified_manifest(canonical)
    freeze = {"manifest_sha256": report["manifest_sha256"], "tag_commit": report["tag_commit"],
              "spec_sha256": manifest["spec"]["spec_sha256"]}
    ledger_state = check_ledger(season, remote=True, freeze=freeze, prospective=mode == "prospective")
    resolved = preflight(PREDICTOR_HOOKS, ANALYSIS_HOOKS, final=True)
    stale = foul_freeze.loaded_module_problems(manifest)
    if stale:
        raise RunnerRefusal(f"imported modules differ from the frozen bytes: {stale}")
    lock = foul_lock.lock_state()
    if mode == "prospective":
        if (lock.get("phase3") or {}).get("lifted") is not True:
            raise RunnerRefusal(f"outcome-lock phase 3 holds {season}: {(lock.get('phase3') or {}).get('reason')}")
    if lock["phase_in_force"] is not None or season in lock["locked_seasons"] or season not in foul_lock.study_seasons():
        raise RunnerRefusal(f"the outcome lock still holds {season} ({lock['locked_seasons']})")
    model_dir = foul_freeze.repo_path(manifest["models"]["dir"])
    features_dir = foul_freeze.repo_path(manifest["features"]["dir"])
    inputs = {"features": features_dir, **{k: foul_freeze.repo_path(v["path"]) for k, v in manifest["inputs"].items()}}
    missing = (frozen_inputs_problems(model_dir, manifest["inputs"])
               + freeze_binding_problems(model_dir, features_dir, {k: v for k, v in inputs.items() if k != "features"}))
    if missing:
        raise RunnerRefusal(f"frozen inputs are incomplete or unbound: {missing}")
    unclean = foul_freeze.clean_tag_checkout_problems(extra_allowed=(LEDGER_RELPATH, ATTEMPTS_RELDIR, output_rel,
                                                                     *((PROSPECTIVE_RELDIR,) if mode == "prospective"
                                                                       else ())))
    if unclean:
        raise RunnerRefusal(f"scoring runs from a clean checkout of the freeze tag: {unclean}")
    scored = None
    if prospective is not None:  # the scored season's tables: the verified prospective build, never features_v5
        inputs = {**inputs, "sequences": Path(prospective["sequences"]),
                  "prospective_features": Path(prospective["features"]),
                  "prospective_metadata": Path(prospective["metadata"])}
        scored = {"features": prospective["features"], "files": prospective["files"]}
    split = final_split(season)
    attempt = uuid.uuid4().hex
    common = {"season": season, "attempt_id": attempt, "runner_version": RUNNER_VERSION, "mode": mode, **freeze,
              "output": output_rel}
    output.mkdir(parents=True)
    entry = {"event": "scoring_started", **common, "at_utc": _now()}
    marker = _attempt_marker(season)
    marker.parent.mkdir(parents=True, exist_ok=True)
    with marker.open("x", encoding="utf-8") as stream:  # exclusive: a concurrent or repeated run fails here
        json.dump(_jsonable({**entry, "pid": os.getpid()}), stream, indent=2, sort_keys=True)
        stream.write("\n")
    started = {"ledger_sha256": append_ledger(entry), "at_utc": entry["at_utc"]}
    ctx, scope, commits = None, None, {}
    try:
        # Committed before any row is read: a reset of the working tree cannot hide the start (review finding L-8).
        # The prospective season commits on PROSPECTIVE_RECORD_REF: phase 3 needs HEAD to stay the tag commit.
        commits["scoring_started"] = _record(season, records, f"foul-runner: scoring_started {season} ({attempt})")
        with foul_analysis.lock_scope(lock) as scope:
            load_start = time.perf_counter()
            tables = load_run_inputs(mode, features_dir, season, split.train_seasons, manifest["features"]["files"],
                                     scored=scored)
            features, lineups = tables["season"]
            ctx = ScoringContext(mode=mode, season=season, split=split, model_dir=model_dir, inputs=inputs,
                                 features=features, lineups=lineups, freeze=manifest, lock_state=lock,
                                 cache={"training_tables": tables["training"]})
            ctx.cache["sequence_store"] = locked_read(mode, "sequences", lambda: _load_sequence_store(ctx))
            load_seconds = round(time.perf_counter() - load_start, 3)
            run = _execute(ctx, resolved, output)
    except BaseException as exc:  # the season stays scored, with the failure on record
        append_ledger({"event": "scoring_completed", **common, "at_utc": _now(), "status": "aborted",
                       "error": f"{type(exc).__name__}: {exc}", "output_files": _output_hashes(output),
                       "failed_steps": [], "integrity_problems": []})
        try:
            _record(season, [LEDGER_RELPATH], f"foul-runner: scoring_completed {season} aborted ({attempt})")
        except RunnerRefusal:
            pass  # the entry is in the working tree; check_ledger refuses until it is committed
        raise
    run["started"] = started
    problems = _integrity(ctx, violations_before, access_before, run["predictions"]["access_index"])
    try:
        now_modules = foul_freeze.module_hashes(tuple(manifest["modules"]))
    except foul_freeze.FreezeError as exc:
        problems.append(str(exc))
    else:
        if now_modules != manifest["modules"]:
            problems.append("a bound module changed during the run")
    stale = foul_freeze.loaded_module_problems(manifest)
    if stale:
        problems.append(f"imported modules differ from the frozen bytes: {stale}")
    failed = sorted(k for k, v in run["steps"].items() if v["status"] == "failed")
    status = "invalid" if problems else ("completed_with_failures" if failed else "completed")
    access = foul_lock.access_log()[access_before:]
    receipt = {
        "runner_version": RUNNER_VERSION, "mode": mode, "status": status, "season": season,
        "attempt_id": attempt, "split": split.as_dict(), "started_at_utc": started_at, "completed_at_utc": _now(),
        "coverage_note": coverage_note(season),
        "freeze": {"manifest": foul_freeze.MANIFEST_RELPATH, "manifest_sha256": report["manifest_sha256"],
                   "tag": foul_freeze.FREEZE_TAG, "tag_commit": report["tag_commit"],
                   "spec_sha256": freeze["spec_sha256"],
                   "verify_checks": {k: v["ok"] for k, v in report["checks"].items()}},
        "lock": {**{k: lock[k] for k in ("lock_version", "phase_in_force", "locked_seasons", "repo_head")},
                 **({"phase3": {k: (lock.get("phase3") or {}).get(k) for k in (
                     "lifted", "reason", "registry_sha256", "receipt_sha256", "origin_main", "tag_commit")}}
                    if mode == "prospective" else {}),
                 "evaluated_before_marker": lock.get("checked_at_utc"),
                 "locked_reads": len(access),
                 "lock_evaluations_after_marker": sum(1 for r in access if r.get("lock_evaluated")),
                 "summaries_served_by_run_scope": scope["checks"] if scope else 0,
                 "retries": _RETRIES[retries_before:]},
        "ledger_before": ledger_state, "commits": commits, "hooks": hook_table(),
        "secondary_analyses": secondary_analysis_list(),
        "inputs": {k: _display(v) for k, v in inputs.items()}, "model_dir": _display(model_dir),
        "withheld_models": withheld_models(model_dir),
        **run, "failed_steps": failed, "integrity_problems": problems,
        "timing_seconds": {**run["timing_seconds"], "load_inputs": load_seconds,
                           "total": round(time.perf_counter() - clock, 3)},
        "libraries": foul_freeze.library_versions(), "threads": _thread_record(),
        "output_files": _output_hashes(output),
    }
    if mode == "prospective":
        primary = run["steps"].get(PRIMARY_STEP, {})
        result = (json.loads((output / PRIMARY_STEP / "result.json").read_text(encoding="utf-8"))
                  if primary.get("status") in ("ok", "withheld") else {})
        if primary.get("status") == "ok" and not result.get("withheld"):
            try:
                receipt["prospective_state"] = prospective_state(result)
            except (KeyError, TypeError, ValueError) as exc:  # reported, never a crash before the ledger entry
                receipt["prospective_state"] = {"state": "withheld", "reason": f"the primary result has no bar "
                                                                               f"conditions: {exc!r}"}
        else:
            receipt["prospective_state"] = {"state": "withheld",
                                            "reason": result.get("reason") or "primary step failed"}
        receipt["registry"] = prospective["registry"]  # in receipt.json, whose sha256 the ledger records
        receipt["prospective_build"] = prospective["build"]
        receipt["records"] = {"ref": PROSPECTIVE_RECORD_REF, "publish": list(PROSPECTIVE_PUBLISH_STEPS)}
        receipt["output_files"] = _output_hashes(output)
    receipt_sha = _write_json(output / "receipt.json", receipt)
    append_ledger({"event": "scoring_completed", **common, "at_utc": _now(), "status": status,
                   "receipt_sha256": receipt_sha, "output_files": receipt["output_files"], "failed_steps": failed,
                   "integrity_problems": problems,
                   **({"prospective_state": receipt["prospective_state"]} if mode == "prospective" else {})})
    try:
        receipt["ledger_commit"] = _record(season, [LEDGER_RELPATH],
                                           f"foul-runner: scoring_completed {season} {status} ({attempt})")
    except RunnerRefusal as exc:  # nothing is lost: the entry is in the working tree; commit it by hand
        receipt["ledger_commit"] = f"not committed: {exc}"
    if mode == "prospective":
        receipt["ledger_ref"] = PROSPECTIVE_RECORD_REF
        receipt["publish"] = list(PROSPECTIVE_PUBLISH_STEPS)
    return receipt


def _load_sequence_store(ctx: ScoringContext):
    """The scored season's event store (one locked read), for ``foul_seqmodel.predict_frozen``."""
    from whistle_research import foul_seqmodel, foul_sequences

    sequences = ctx.inputs.get("sequences")
    if sequences is None:
        raise ScoringError("the 'sequences' input (Stage 2 sequence store) is required")
    return foul_sequences.SequenceStore.load(Path(sequences), [str(ctx.season)],
                                             f"{foul_seqmodel.SEQMODEL_VERSION}: event history of the scored season "
                                             f"{ctx.season}", verify=True)


def score(season: str, freeze_manifest, output) -> dict:
    """Score one declared test season exactly once with the frozen models; returns the receipt."""
    if season not in TEST_SEASONS:
        raise RunnerRefusal(f"{season} is not a declared test season {list(TEST_SEASONS)}")
    return _score_season(season, freeze_manifest, output, mode="final")


# --- prospective season (foul_spec.prospective_protocol) ------------------------------------------

PROSPECTIVE_SEASON = foul_spec.PROSPECTIVE_SEASON
PROSPECTIVE_RELDIR = foul_spec.PROSPECTIVE_DIR
# Local ref holding the prospective run's ledger and attempt-marker commits (lock phase 3 requires HEAD to stay the
# freeze tag's commit, so the runner never commits on HEAD for 2026-27); each commit is also entered in HEAD's reflog.
# A fresh clone does not fetch this ref, so both PROSPECTIVE_PUBLISH_STEPS are required right after the run:
# check_ledger reads origin's copy of the ref (and origin/main) before any later prospective scoring.
PROSPECTIVE_RECORD_REF = "refs/foul-runner/prospective"
PROSPECTIVE_PUBLISH_STEPS = (
    f"1. At once, from this checkout: git push origin {PROSPECTIVE_RECORD_REF} (check_ledger reads it on origin, so "
    "no other checkout can score 2026-27 again).",
    f"2. In a full clone on main at origin/main: git fetch origin {PROSPECTIVE_RECORD_REF}:{PROSPECTIVE_RECORD_REF}, "
    "then python -m whistle_research.foul_runner --publish-prospective (appends the 2026-27 ledger entries and the "
    "attempt marker as one commit, refusing unless main's ledger is the one the run started from), then git push "
    "origin HEAD:main.",
)
PROSPECTIVE_FEATURE_DIR = "features"
PROSPECTIVE_SEQUENCE_DIR = "sequences"
assert PROSPECTIVE_SEASON == foul_prospective.SEASON and PROSPECTIVE_RELDIR == foul_prospective.REGISTRY_DIR


def build_file_problems(build: Path, manifests: Mapping) -> list[str]:
    """Files that the build's ``foul_lock`` manifests (``{relative path: sha256}`` as ``verify_stage2`` returns them)
    list but that are not regular, non-symlink files (empty = every listed file exists). Only the manifests are
    read (hashes, seasons and row counts); no table file is opened: its bytes are checked against the manifest when
    ``foul_lock`` reads it. Checked before the attempt marker, so a partial copy of the build cannot consume the
    season (as ``foul_freeze.feature_block(content_digest=True)`` does for the frozen tables)."""
    problems = []
    for rel in sorted(manifests):
        path = build / rel
        if path.name != foul_lock.MANIFEST or path.is_symlink() or not path.is_file():
            problems.append(f"{rel} is not a regular manifest file")
            continue
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            problems.append(f"{rel} is not readable JSON: {exc}")
            continue
        files = manifest.get("files") if isinstance(manifest, Mapping) else None
        if not isinstance(files, Mapping) or not files:
            problems.append(f"{rel} lists no files")
            continue
        targets = path.parent.name == foul_lock.TARGET_SUBDIR  # {season: {file, ...}}; locked tables: {file: {...}}
        for name, entry in sorted(files.items()):
            listed = entry.get("file") if targets and isinstance(entry, Mapping) else name
            if not isinstance(listed, str) or not listed or "/" in listed or listed in (".", ".."):
                problems.append(f"{rel} lists a malformed file entry {name!r}")
                continue
            file = path.parent / listed
            if file.is_symlink() or not file.is_file():
                problems.append(f"{(Path(rel).parent / listed).as_posix()} (listed in {rel}) is missing or not a "
                                "regular file")
    return problems


def prospective_inputs(build_dir, metadata) -> dict:
    """The prospective season and its tables, found only through ``foul_spec.prospective_protocol()['runner']``.

    ``foul_prospective.read_registry(REPO_ROOT, require_stage1=True)`` (absent = no prospective season; anything
    unverified refuses), ``foul_lock.study_seasons()`` must list 2026-27, and ``foul_prospective.verify_stage2``
    must accept ``build_dir`` and record 2026-27. The scored season's features, lineups, targets and event store are
    read from that build (its manifests' sha256 as ``verify_stage2`` returns them); ``metadata`` (the prospective
    Stage 1 ``games.csv``, crews of 2026-27 for analysis J) must have the sha256 the registry records. Never
    ``foul_lock.SEASONS`` (which never lists 2026-27) and no registry reader of the runner's own.
    """
    root = foul_lock.REPO_ROOT
    try:
        registry = foul_prospective.read_registry(root, require_stage1=True)
    except foul_prospective.ProspectiveError as exc:
        raise RunnerRefusal(f"the prospective registry does not verify: {exc}") from None
    if registry is None:
        raise RunnerRefusal("no prospective registry: there is no prospective season to score")
    if PROSPECTIVE_SEASON not in foul_lock.study_seasons():
        raise RunnerRefusal(f"{PROSPECTIVE_SEASON} is not a study season of this checkout (foul_lock.study_seasons)")
    if build_dir is None or metadata is None:
        raise RunnerRefusal("the prospective run needs the verified prospective Stage 2 build and its Stage 1 metadata")
    try:
        checked = foul_prospective.verify_stage2(root, build_dir)
    except foul_prospective.ProspectiveError as exc:
        raise RunnerRefusal(f"the prospective Stage 2 build does not verify: {exc}") from None
    if PROSPECTIVE_SEASON not in (checked["record"].get("seasons") or []):
        raise RunnerRefusal(f"the verified prospective build holds no {PROSPECTIVE_SEASON} tables")
    incomplete = build_file_problems(Path(checked["build_dir"]), checked["manifests"])
    if incomplete:  # verify_stage2 hashes the manifests, not the files they list (review finding ENG-2)
        raise RunnerRefusal(f"the verified prospective build is incomplete: {incomplete[:5]}")
    prefix = PROSPECTIVE_FEATURE_DIR + "/"
    files = {rel[len(prefix):]: {"sha256": sha} for rel, sha in checked["manifests"].items() if rel.startswith(prefix)}
    lacking = [rel for rel in (foul_freeze.FEATURES_MANIFEST, foul_freeze.LINEUPS_MANIFEST) if rel not in files]
    if lacking:
        raise RunnerRefusal(f"the verified prospective build lacks the feature manifests {lacking}")
    metadata = Path(metadata)
    if not metadata.is_file() or foul_freeze.sha256_file(metadata) != registry["stage1"]["metadata_sha256"]:
        raise RunnerRefusal("the prospective metadata is not the Stage 1 metadata the verified registry records")
    build = Path(checked["build_dir"])
    return {"registry": {"dir": registry["dir"], "registry_sha256": registry["registry_sha256"],
                         "receipt_sha256": registry["receipt_sha256"]},
            "build": {"dir": _display(build), "build_sha256": checked["build_sha256"],
                      "seasons": list(checked["record"]["seasons"])},
            "features": build / PROSPECTIVE_FEATURE_DIR, "sequences": build / PROSPECTIVE_SEQUENCE_DIR,
            "files": files, "metadata": metadata}


def score_prospective(freeze_manifest, output, build_dir=None, metadata=None) -> dict:
    """Score 2026-27 once with the frozen models (k = 3); never part of the bar decision.

    Refuses before anything is written unless ``prospective_inputs`` finds the verified registry, the season and the
    verified prospective build, and then (``_score_season``) unless the output may hold a prospective run's output
    (``foul_lock.prospective_output_problems``), the ledger and attempt marker are phase-3 records
    (``foul_lock.phase3_record``), the freeze verifies, and ``foul_lock.lock_state()['phase3']['lifted']`` (which
    already requires the clean checkout of the verified tag with only the registry directory added).
    """
    prospective = prospective_inputs(build_dir, metadata)
    return _score_season(PROSPECTIVE_SEASON, freeze_manifest, output, mode="prospective", prospective=prospective)


def publish_prospective() -> dict:
    """Append the prospective run's single-scoring records to this checkout's branch (publish step 2 of
    ``PROSPECTIVE_PUBLISH_STEPS``; never pushes).

    Reads the local ``PROSPECTIVE_RECORD_REF`` (fetched from origin). Refuses unless HEAD is on a branch, the ledger
    has no uncommitted change, HEAD's committed ledger is a prefix of the ref's (the run started from it, as
    ``check_ledger`` requires), the ref adds only 2026-27 ``scoring_started``/``scoring_completed`` entries (one
    start, first) made under the freeze of HEAD's entries, and the ref holds the 2026-27 attempt marker. Then writes
    the ref's ledger and marker bytes and commits exactly those two files (hardened git). An append, never a copy
    over main's ledger: entries main holds are kept byte for byte (review findings F1, F3, ENG-1)."""
    foul_guard.install()
    ref = PROSPECTIVE_RECORD_REF
    if foul_freeze._git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is None:
        raise RunnerRefusal(f"this checkout has no {ref}; fetch it first: git fetch origin {ref}:{ref}")
    if foul_freeze._git("symbolic-ref", "--quiet", "HEAD") is None:
        raise RunnerRefusal("HEAD is detached; publish on the branch that is pushed to main")
    head = _committed("HEAD")
    if head != (ledger_path().read_bytes() if ledger_path().is_file() else None):
        raise RunnerRefusal("the scoring ledger has uncommitted changes; commit it first")
    marker_rel = _marker_rel(PROSPECTIVE_SEASON)
    if _attempt_marker(PROSPECTIVE_SEASON).exists():
        raise RunnerRefusal(f"{marker_rel} already exists in this checkout; the records are already published")
    record = _committed(ref)
    if record is None:
        raise RunnerRefusal(f"{ref} holds no scoring ledger")
    have, new = _parse_ledger(head, "HEAD"), _parse_ledger(record, ref)
    if new[:len(have)] != have:
        raise RunnerRefusal(f"HEAD's ledger is not the ledger the prospective run started from ({ref} does not "
                            "extend it); append the 2026-27 entries by hand")
    added = new[len(have):]
    events = [e.get("event") for e in added]
    if (not added or any(e.get("season") != PROSPECTIVE_SEASON for e in added) or events[0] != "scoring_started"
            or events.count("scoring_started") != 1 or events.count("scoring_completed") > 1
            or set(events) - {"scoring_started", "scoring_completed"}):
        raise RunnerRefusal(f"{ref} must add only one {PROSPECTIVE_SEASON} scoring (scoring_started first, at most one "
                            f"scoring_completed); it adds {[(e.get('event'), e.get('season')) for e in added]}")
    pinned = [e for e in have if e.get("event") == "scoring_started"]
    if pinned:
        problems = freeze_pin_problems(added, {k: pinned[0][k] for k in FREEZE_KEYS if k in pinned[0]})
        if problems:
            raise RunnerRefusal(f"the {PROSPECTIVE_SEASON} records were not made under the freeze of the test seasons: "
                                f"{problems[:5]}")
    if foul_freeze._git("cat-file", "-e", f"{ref}:{marker_rel}") is None:
        raise RunnerRefusal(f"{ref} holds no {marker_rel}")
    marker = foul_freeze._git("cat-file", "blob", f"{ref}:{marker_rel}", binary=True)
    if marker is None:
        raise RunnerRefusal(f"git cannot read {marker_rel} at {ref}")
    for rel, data in ((LEDGER_RELPATH, record), (marker_rel, marker)):
        target = foul_freeze._repo_root() / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    tip = foul_freeze._git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    commit = commit_paths([LEDGER_RELPATH, marker_rel],
                          f"foul-runner: publish the {PROSPECTIVE_SEASON} single-scoring records ({ref} {tip[:12]})")
    return {"season": PROSPECTIVE_SEASON, "record_ref": ref, "record_commit": tip, "commit": commit,
            "entries_added": [{k: e.get(k) for k in ("event", "season", "attempt_id", "status")} for e in added],
            "next": "git push origin HEAD:main"}


# --- decision ------------------------------------------------------------------------

def completed_primary(entries: list[dict], freeze: Mapping | None = None) -> dict:
    """{season: primary result} for each test season scored once and completed; hashes checked. With ``freeze``
    ({manifest_sha256, tag_commit}: the currently verified freeze), both seasons' entries must carry it."""
    results = {}
    for season in TEST_SEASONS:
        started = [e for e in entries if e.get("season") == season and e["event"] == "scoring_started"]
        done = [e for e in entries if e.get("season") == season and e["event"] == "scoring_completed"]
        if len(started) == 1 and not done:
            raise RunnerRefusal(f"{season} has a scoring_started entry but no scoring_completed entry: if its scoring "
                                f"process ended without one (hard kill), record that with --abandon {season}")
        if len(started) != 1 or len(done) != 1 or done[0].get("attempt_id") != started[0].get("attempt_id"):
            raise RunnerRefusal(f"{season} does not have exactly one completed scoring")
        if freeze is not None:
            pinned = freeze_pin_problems([*started, *done], freeze)
            if pinned:
                raise RunnerRefusal(f"{season} was not scored under the verified freeze: {pinned}")
        if done[0].get("status") == "invalid":
            raise RunnerRefusal(f"the {season} scoring is marked invalid")
        if done[0].get("status") == "aborted" or PRIMARY_STEP in (done[0].get("failed_steps") or []):
            results[season] = {"withheld": True, "reason": done[0].get("error") or f"the {PRIMARY_STEP} step failed"}
            continue
        rel = f"{PRIMARY_STEP}/result.json"
        expected = done[0].get("output_files", {}).get(rel)
        path = foul_freeze.repo_path(done[0]["output"]) / rel
        if expected is None or not path.is_file() or foul_freeze.sha256_file(path) != expected:
            raise RunnerRefusal(f"the {season} primary result is missing or differs from its ledger hash")
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("withheld"):  # the reference fit was withheld (nonconvergence): the comparison is withheld
            results[season] = {"withheld": True, "reason": result.get("reason") or "primary comparison withheld"}
            continue
        results[season] = result
    return results


def decide(freeze_manifest, output) -> dict:
    """Record the bar decision across both test seasons, once (both scored under the currently verified freeze)."""
    foul_guard.install()
    output, output_rel = _repo_output(output)
    canonical = _refuse_unless_canonical(freeze_manifest)
    entries = ledger_entries()
    if _committed("HEAD") != (ledger_path().read_bytes() if ledger_path().is_file() else None):
        raise RunnerRefusal("the scoring ledger has uncommitted changes; commit it first")
    if any(e["event"] == "decision_recorded" for e in entries):
        raise RunnerRefusal("a decision is already recorded")
    manifest, report, _ = _verified_manifest(canonical)
    freeze = {"manifest_sha256": report["manifest_sha256"], "tag_commit": report["tag_commit"],
              "spec_sha256": manifest["spec"]["spec_sha256"]}
    per_season = completed_primary(entries, freeze)
    func = _resolve(Hook("decision", DECISION_HOOK, ("8",)), final=True)
    stale = foul_freeze.loaded_module_problems(manifest)
    if stale:
        raise RunnerRefusal(f"imported modules differ from the frozen bytes: {stale}")
    output.mkdir(parents=True)
    result = func(per_season)
    if not isinstance(result, Mapping):
        raise ScoringError("the decision hook did not return a mapping")
    sha = _write_json(output / "decision.json", {"runner_version": RUNNER_VERSION, "decided_at_utc": _now(),
                                                  "manifest_sha256": report["manifest_sha256"],
                                                  "tag_commit": report["tag_commit"], "decision": result,
                                                  "threads": _thread_record()})
    append_ledger({"event": "decision_recorded", "season": None, "runner_version": RUNNER_VERSION, "at_utc": _now(),
                   "manifest_sha256": report["manifest_sha256"], "tag_commit": report["tag_commit"],
                   "output": output_rel, "decision_sha256": sha})
    try:
        commit_paths([LEDGER_RELPATH], "foul-runner: decision_recorded")
    except RunnerRefusal:
        pass  # the entry is in the working tree; commit it by hand
    return result


def _runner_process_alive(pid) -> bool:
    """True when process ``pid`` may still be a runner (alive and its command line names foul_runner, or unknown)."""
    import subprocess

    try:
        pid = int(pid)
        os.kill(pid, 0)
    except (TypeError, ValueError):
        return False
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    try:
        done = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True,
                              timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return True
    if done.returncode != 0:  # ps -p exits non-zero when there is no such process
        return False
    return "foul_runner" in done.stdout


def abandon(season: str) -> dict:
    """Record a scoring whose process ended without a ``scoring_completed`` entry (hard kill, power loss) as aborted.

    Refuses unless the committed ledger holds exactly one ``scoring_started`` and no ``scoring_completed`` entry for
    ``season``, its attempt marker exists with the same attempt id, and the process that wrote it is no longer running
    a runner. The appended ``scoring_completed`` entry (status ``aborted``) withholds the season's comparison; the
    season is never rescored (review finding R8)."""
    foul_guard.install()
    if season not in TEST_SEASONS and season != PROSPECTIVE_SEASON:
        raise RunnerRefusal(f"{season} is not a scored season")
    if _committed_base(season) != (ledger_path().read_bytes() if ledger_path().is_file() else None):
        raise RunnerRefusal("the scoring ledger has uncommitted changes; commit it first")
    entries = ledger_entries()
    started = [e for e in entries if e.get("season") == season and e["event"] == "scoring_started"]
    done = [e for e in entries if e.get("season") == season and e["event"] == "scoring_completed"]
    if len(started) != 1 or done:
        raise RunnerRefusal(f"{season} has no single unfinished scoring to abandon")
    marker = _attempt_marker(season)
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RunnerRefusal(f"the attempt marker of {season} is missing or unreadable") from None
    if record.get("attempt_id") != started[0].get("attempt_id"):
        raise RunnerRefusal("the attempt marker and the ledger name different attempts")
    if _runner_process_alive(record.get("pid")):
        raise RunnerRefusal(f"process {record.get('pid')} (the scoring run) may still be running; wait for it")
    common = {k: started[0].get(k) for k in ("season", "attempt_id", "runner_version", "mode", *FREEZE_KEYS, "output")}
    output = foul_freeze.repo_path(started[0]["output"]) if started[0].get("output") else None
    entry = {"event": "scoring_completed", **common, "at_utc": _now(), "status": "aborted", "abandoned": True,
             "error": "scoring started but never completed (the scoring process ended without a scoring_completed "
                      "entry; recorded with --abandon)",
             "output_files": _output_hashes(output) if output is not None and output.is_dir() else {},
             "failed_steps": [], "integrity_problems": []}
    sha = append_ledger(entry)
    commit = _record(season, [LEDGER_RELPATH], f"foul-runner: scoring_completed {season} aborted (abandoned)")
    return {"season": season, "status": "aborted", "ledger_sha256": sha, "commit": commit}


# --- development run -------------------------------------------------------------------

def _dev_snapshot(model_dir: Path, features_dir: Path, inputs: Mapping) -> dict:
    modules = {}
    for name in foul_freeze.bound_modules():
        path = foul_freeze.module_path(name)
        modules[name] = foul_freeze.sha256_file(path) if path.is_file() else None
    return {"modules": modules,
            "models": {"dir": _display(model_dir), "files": foul_freeze.hash_tree(model_dir)},
            "features": {"dir": _display(features_dir), "files": foul_freeze.feature_files(features_dir)},
            "inputs": {k: dict(zip(("kind", "files"), foul_freeze.input_files(v)), path=_display(v))
                       for k, v in sorted(inputs.items())},
            "libraries": foul_freeze.library_versions()}


def run_dev(model_dir, features_dir, output, *, inputs: Mapping | None = None,
            predictor_hooks=None, analysis_hooks=None) -> dict:
    """Full pipeline on the development split (score 2021-22) with dev-trained models; no verify, no ledger.

    For code-path testing only. Hooks may be overridden (tests); the defaults are the frozen tables.
    """
    foul_guard.install()
    violations_before, access_before = len(foul_guard.violations()), len(foul_lock.access_log())
    started_at, clock = _now(), time.perf_counter()
    output = _new_output(output)
    model_dir, features_dir = Path(model_dir), Path(features_dir)
    extra = {str(k): Path(v) for k, v in (inputs or {}).items()}
    if "features" in extra:
        raise RunnerRefusal("'features' is not an extra input name")
    resolved = preflight(PREDICTOR_HOOKS if predictor_hooks is None else predictor_hooks,
                         ANALYSIS_HOOKS if analysis_hooks is None else analysis_hooks, final=False)
    unbound = stage2_binding_problems(features_dir, extra)
    if unbound:
        raise RunnerRefusal(f"the development run needs the bound Stage 2 inputs: {unbound}")
    snapshot = _dev_snapshot(model_dir, features_dir, extra)
    output.mkdir(parents=True)
    load_start = time.perf_counter()
    tables = load_run_inputs("dev", features_dir, DEV_SPLIT.score_season, DEV_SPLIT.train_seasons,
                             snapshot["features"]["files"])
    features, lineups = tables["season"]
    load_seconds = round(time.perf_counter() - load_start, 3)
    ctx = ScoringContext(mode="dev", season=DEV_SPLIT.score_season, split=DEV_SPLIT, model_dir=model_dir,
                         inputs={"features": features_dir, **extra}, features=features, lineups=lineups,
                         freeze=snapshot, cache={"training_tables": tables["training"]})
    run = _execute(ctx, resolved, output)
    problems = _integrity(ctx, violations_before, access_before, run["predictions"]["access_index"])
    failed = sorted(k for k, v in run["steps"].items() if v["status"] == "failed")
    receipt = {
        "runner_version": RUNNER_VERSION, "mode": "dev",
        "note": "development code-path run on the dev split; not a scoring receipt and not a test result",
        "status": "invalid" if problems else ("completed_with_failures" if failed else "completed"),
        "season": DEV_SPLIT.score_season, "split": DEV_SPLIT.as_dict(), "started_at_utc": started_at,
        "completed_at_utc": _now(), "snapshot": snapshot, "hooks": {
            "predictors": [h.describe() for h, _ in resolved[0]], "analyses": [h.describe() for h, _ in resolved[1]]},
        **run, "failed_steps": failed, "integrity_problems": problems,
        "timing_seconds": {**run["timing_seconds"], "load_inputs": load_seconds,
                           "total": round(time.perf_counter() - clock, 3)},
        "lock": {"locked_reads": len(foul_lock.access_log()[access_before:]),
                 "lock_evaluations": sum(1 for r in foul_lock.access_log()[access_before:] if r.get("lock_evaluated"))},
        "threads": _thread_record(), "output_files": _output_hashes(output),
    }
    _write_json(output / "receipt.json", receipt)
    return receipt


def _thread_record() -> dict:
    from whistle_research import foul_model

    return foul_model.thread_record()


# --- CLI ---------------------------------------------------------------------------------

DYLD_VARIABLE = "DYLD_FALLBACK_LIBRARY_PATH"


def ensure_lightgbm_runtime(argv=None) -> bool:
    """Make LightGBM loadable for this CLI on macOS; True if ``lightgbm`` imports, False if not installed.

    Delegates to ``foul_model.ensure_lightgbm_runtime`` with this CLI's module, so the re-exec restarts
    ``python -m whistle_research.foul_runner`` with the same arguments (dyld reads
    ``DYLD_FALLBACK_LIBRARY_PATH`` only at process start; scikit-learn's bundled OpenMP is used). Nothing is
    downloaded or installed; any other failure is raised.
    """
    from whistle_research import foul_model

    return foul_model.ensure_lightgbm_runtime(argv, module="whistle_research.foul_runner")


def _parse_inputs(items, parser) -> dict:
    inputs = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or not name:
            parser.error(f"--input needs NAME=PATH, got {item!r}")
        inputs[name] = Path(value)
    return inputs


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dev", action="store_true", help="development code-path run on 2021-22 (no verify/ledger)")
    mode.add_argument("--decide", action="store_true", help="record the bar decision across both test seasons")
    mode.add_argument("--status", action="store_true", help="print the ledger and the freeze verification")
    mode.add_argument("--prospective", action="store_true",
                      help="score 2026-27 once from the verified prospective registry (clean freeze-tag checkout)")
    mode.add_argument("--abandon", metavar="SEASON",
                      help="record a scoring whose process ended without scoring_completed (hard kill) as aborted")
    mode.add_argument("--publish-prospective", action="store_true",
                      help=f"commit the 2026-27 records of {PROSPECTIVE_RECORD_REF} onto this branch (main) as an "
                           "append; then push")
    parser.add_argument("--season", help=f"test season to score, one of {list(TEST_SEASONS)}")
    parser.add_argument("--manifest", type=Path,
                        help=f"freeze manifest ({foul_freeze.MANIFEST_RELPATH})")
    parser.add_argument("--output", type=Path, help="new output directory")
    parser.add_argument("--models", type=Path, help="--dev: dev-trained model directory")
    parser.add_argument("--features", type=Path, help="--dev: Stage 2 feature directory")
    parser.add_argument("--input", action="append", default=[], metavar="NAME=PATH",
                        help="--dev: further input file or directory (sequences=, crowd=, metadata=)")
    parser.add_argument("--prospective-build", type=Path,
                        help="--prospective: the prospective Stage 2 build directory (foul_prospective.verify_stage2)")
    parser.add_argument("--prospective-metadata", type=Path,
                        help="--prospective: the prospective Stage 1 metadata games.csv (sha256 in the registry)")
    args = parser.parse_args(argv)
    if args.status:
        report = foul_freeze.verify_report()
        print(json.dumps({"ledger": ledger_entries(), "verify": report}, indent=2, sort_keys=True))
        return 0
    if args.abandon:
        try:
            print(json.dumps(abandon(args.abandon), indent=2, sort_keys=True))
        except RunnerRefusal as exc:
            print(json.dumps({"refused": str(exc)}, indent=2))
            return 3
        return 0
    if args.publish_prospective:
        try:
            print(json.dumps(publish_prospective(), indent=2, sort_keys=True))
        except RunnerRefusal as exc:
            print(json.dumps({"refused": str(exc)}, indent=2))
            return 3
        return 0
    if args.output is None:
        parser.error("--output is required")
    ensure_lightgbm_runtime(argv)
    try:
        if args.dev:
            if args.models is None or args.features is None:
                parser.error("--dev needs --models and --features")
            receipt = run_dev(args.models, args.features, args.output, inputs=_parse_inputs(args.input, parser))
        elif args.prospective:
            if args.manifest is None:
                parser.error("--prospective needs --manifest")
            receipt = score_prospective(args.manifest, args.output, args.prospective_build, args.prospective_metadata)
        elif args.decide:
            if args.manifest is None:
                parser.error("--decide needs --manifest")
            print(json.dumps(_jsonable(decide(args.manifest, args.output)), indent=2, sort_keys=True))
            return 0
        else:
            if args.season is None or args.manifest is None:
                parser.error("scoring needs --season and --manifest")
            receipt = score(args.season, args.manifest, args.output)
    except RunnerRefusal as exc:
        print(json.dumps({"refused": str(exc)}, indent=2))
        return 3
    # Status, step outcomes and timing only; results are in the output directory.
    print(json.dumps({"status": receipt["status"], "season": receipt["season"], "mode": receipt["mode"],
                      "failed_steps": receipt["failed_steps"], "integrity_problems": receipt["integrity_problems"],
                      "timing_seconds": receipt["timing_seconds"], "output": _display(args.output),
                      **({"ledger_commit": receipt["ledger_commit"]} if "ledger_commit" in receipt else {}),
                      **({"ledger_ref": receipt["ledger_ref"]} if "ledger_ref" in receipt else {}),
                      **({"publish": receipt["publish"]} if "publish" in receipt else {})},
                     indent=2))
    return 0 if receipt["status"] == "completed" else 4


if __name__ == "__main__":
    sys.exit(main())
