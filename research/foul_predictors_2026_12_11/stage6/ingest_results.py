#!/usr/bin/env python3
"""Stage 6 results ingest for the foul-predictor study (`foul-results-ingest-v1`).

One command turns the real Stage 5 output tree into ONE results bundle; the paper, the results artifact and the
explorer read only that bundle (and the explorer also the runner's ``predictions.pkl`` files, checked against the
hashes the bundle records). Every number in them is therefore inserted mechanically from hash-verified runner output.

    ingest_results.py ingest --ledger results/scoring_ledger.json --manifest freeze/freeze_manifest.json \\
        --season 2024-25=<runner dir> --season 2025-26=<runner dir> --decision <decision dir> \\
        --replay 2024-25=<replay dir> --replay 2025-26=<replay dir> --metadata game_metadata.csv --output <new dir>
    ingest_results.py verify <bundle dir> [--repo R] [--skip-anchor REASON]
    ingest_results.py render-paper [--bundle <bundle dir>] [--paper docs/paper/FOUL_PAPER.md] (--in-place | --output P | --check)

Inputs are the files the Stage 5 runner (``whistle_research.foul_runner``), ``foul_runner --decide`` and the
independent replay (``research/foul_predictors_2026_12_11/stage5/independent_replay.py``) write; paths are given on the
command line, never guessed. **Fail closed.** The ingest refuses (exit 2, nothing written) unless every check holds:

- the freeze manifest's sha256 is the ``manifest_sha256`` of every ledger entry, every runner receipt, the decision
  and both replay preconditions, and all of them name one tag commit and one ``spec_sha256`` (equal to the hash line of
  ``docs/FOUL_PREDICTOR_SPEC.md`` in this checkout, except for a ``--synthetic`` dry-run layout);
- the results ledger holds, for each declared test season, exactly one ``scoring_started`` and one
  ``scoring_completed`` entry with the same attempt id (status ``completed`` or ``completed_with_failures``;
  ``aborted`` withholds that season's comparison; ``invalid`` refuses), and exactly one ``decision_recorded``;
- each runner ``receipt.json`` hashes to the ledger's ``receipt_sha256``, names the same season, attempt, status,
  freeze and ``output_files``; the runner directory holds exactly those files (nothing missing, nothing added) and
  each hashes to its recorded value;
- ``decision.json`` hashes to the ledger's ``decision_sha256``, and its category equals the approved rule
  (``bar_contract.json``, ``foul_spec.decision_category``) recomputed from the two verified primary results;
- each replay receipt is a final-split ``foul-replay-v1`` receipt of exactly its season, written by the script whose
  sha256 the freeze manifest lists, under the same freeze; every runner result it compared with hashes to a value the
  ledger records; the 2025-26 receipt's prior receipt is the 2024-25 receipt; its own agreement verdict equals the
  declared criterion recomputed here (same decision, |delta McFadden| <= 0.002, interval endpoints within 0.0005, float
  slack 1e-12). A replay that could not run is declared with ``--replay-missing SEASON=REASON`` and shown as not run
  with its reason; the agreement is then *incomplete* (or *not run*), never *not reproduced*, which is reserved for a
  compared season or a computed decision that disagrees;
- ``--metadata`` (Stage 1 ``game_metadata.csv``, outcome-free: date and teams for the explorer's game list) hashes to
  the freeze manifest's ``inputs.metadata`` entry;
- (study bundles, not ``--synthetic``) the git anchor (``freeze_anchor.py``) in ``--repo`` (default: this checkout):
  the freeze tag is at the ledger's tag commit locally and on origin, the manifest given is byte for byte the manifest
  committed at the tag, and the ledger given is byte for byte the ledger committed at ``--ledger-ref`` (default
  ``refs/remotes/origin/main``), a commit reachable from ``refs/remotes/origin/main``. ``verify``, ``render-paper``
  (with ``--bundle``, and ``--check`` on the bundle the paper names), the results artifact and the explorer re-run
  these checks from the bundle's ``anchor`` record before using a study bundle. Only ``verify`` and
  ``render-paper --check`` accept ``--skip-anchor REASON`` (for a clone without the freeze tag); the reason is printed.
  ``expected_paper``, which the offline tests call, does not check the anchor.

The declared training and tuning seasons are ``foul_spec``'s constants, never the manifest's own values.

The bundle is a new directory holding ``results.json`` (schema ``foul-predictor-results-v1``, the results artifact's
schema, plus a ``bundle`` block with every verified input and its hash) and ``SHA256SUMS``. ``--synthetic`` is for dry
runs on synthetic layouts only: every season label is replaced by ``Test A``/``Test B``/``Training season N``, the
results are marked as a sample, no metadata is read, and ``render-paper`` refuses to write such a bundle into the paper.

``render-paper`` fills the blocks between ``<!-- BEGIN GENERATED: <name> -->`` and ``<!-- END GENERATED: <name> -->``
in the paper. Without ``--bundle`` it writes placeholders (no number), which is what the paper holds until the real
Stage 5 run exists. With ``--bundle`` the bundle must lie inside this repository (it is committed with the paper), and
every block names the bundle's path and ``results.json`` sha256. ``--check`` exits 1 when the paper's blocks differ from
what the renderer produces from the bundle the paper names (or from placeholders when it names none).

A failed or withheld runner step is never dropped silently: its reason is recorded per section and season
(``meta.withheld_seasons``, or ``meta.withheld_sections`` when the section has nothing else to show, and
``bundle.withheld`` for the paper), and every generated block prints the reasons under its tables.
"""

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
from whistle_research import foul_guard, foul_spec  # noqa: E402


def _stage6_module(name: str):
    """A sibling module of this directory (shared by the ingest, the artifact and the explorer), loaded once."""
    key = f"foul_stage6_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


ANCHOR = _stage6_module("freeze_anchor")
CONTRACT = json.loads((HERE / "bar_contract.json").read_text(encoding="utf-8"))
SPEC_DOC = REPO / "docs" / "FOUL_PREDICTOR_SPEC.md"
PAPER = REPO / "docs" / "paper" / "FOUL_PAPER.md"

INGEST_VERSION = "foul-results-ingest-v1"
BUNDLE_VERSION = "foul-results-bundle-v1"
RESULTS_SCHEMA = "foul-predictor-results-v1"
RESULTS_FILE = "results.json"
SUMS_FILE = "SHA256SUMS"
SPEC_ID = "foul-predictor-v1"
FREEZE_TAG = "foul-spec-v1-freeze"
LEDGER_VERSION = "foul-scoring-ledger-v1"
RUNNER_VERSION = "foul-runner-v1"
REPLAY_VERSION = "foul-replay-v1"
REPLAY_SCRIPT = "research/foul_predictors_2026_12_11/stage5/independent_replay.py"
RECEIPT = "receipt.json"
DECISION_FILE = "decision.json"
REPLAY_RECEIPT = "replay_receipt.json"
PREDICTIONS = "predictions.pkl"
PREDICTIONS_INFO = "predictions.json"
ACCEPTED_STATUS = ("completed", "completed_with_failures")
STEPS = ("primary", "secondary_metrics", *(f"analysis_{a}" for a in "ABCDEFGHIJKLMNO"))

WITHHELD = CONTRACT["withheld_state"]
DECISIONS = tuple(CONTRACT["decisions"])
BAR_SKILL = CONTRACT["threshold_mcfadden"]
BAR_LEVEL = CONTRACT["interval_level"]
BAR_RESAMPLES = CONTRACT["bootstrap_resamples"]
SUBSETS = tuple(CONTRACT["subsets"])
MAIN_GROUPS = tuple(CONTRACT["main_groups"])
CONTEXT_GROUPS = tuple(CONTRACT["context_groups"])
ADDED_GROUPS = tuple(g for g in MAIN_GROUPS if g not in CONTEXT_GROUPS)

# Replay agreement (spec 10P; foul_spec.REPLAY_*; the artifact and the replay script carry the same constants).
REPLAY_SKILL_TOL = 0.002
REPLAY_ENDPOINT_TOL = 0.0005
REPLAY_FLOAT_SLACK = 1e-12

# Analysis F: artifact model id -> runner model name; paired tests (artifact (model, versus) -> runner key).
FAMILY_IDS = {"main": "main@raw", "logistic_all_features": "logistic_all", "best_hgb": "hgb_best",
              "best_lightgbm": "lightgbm_best", "seq_only_gru": "seq_only_gru",
              "seq_only_transformer": "seq_only_transformer", "nn_features": "nn_features",
              "nn_fused_gru": "nn_fused_gru", "nn_fused_transformer": "nn_fused_transformer"}
PAIRED = {("nn_fused_gru", "nn_features"): "nn_fused_gru - nn_features",
          ("nn_fused_transformer", "nn_features"): "nn_fused_transformer - nn_features",
          ("nn_fused_gru", "main"): "nn_fused_gru - main@raw",
          ("nn_fused_transformer", "main"): "nn_fused_transformer - main@raw"}
DECLARED_PAIRS = (("clock", "offense_margin"), ("defense_in_penalty", "clock"), ("deficit_vs_time", "clock"),
                  ("foul_differential", "clock"), ("off_lineup_ft_pct_min", "endgame_window"))
SHAP_FEATURES_PER_SEASON = 10       # D: features shown per season (union over seasons; every value comes from D)
TYPE_LABELS = {"y_any": "Any defensive foul", "y_shooting": "Shooting foul", "y_nonshooting": "Non-shooting foul"}
PLAYER_READS = {"bigs": ("bigs", ("def_lineup_reb_share_max", "off_lineup_reb_share_max", "off_lineup_rim_share_max",
                                  "off_lineup_rim_share_mean"), True),
                "hack_a_player": ("hack_a_player", ("off_lineup_ft_pct_min",), False),
                "intentional_fouling_when_trailing": ("intentional_fouling_when_trailing", ("off_lineup_ft_pct_min",),
                                                      False),
                "star_usage": ("star_usage", ("off_star", "def_star", "off_lineup_usage_max"), True)}
L2M_TERMS = ("defense_home", "attendance", "defense_home:attendance")
HISTORY_MODELS = ("stage5_comparable", "lags")
G_GROUPS = (("Each season as a whole", ("overall",)), ("End game against the rest", ("endgame", "other")),
            ("By period", ("period_1", "period_2", "period_3", "period_4", "overtime")),
            ("Regular season against playoffs", ("regular_season", "playoffs")),
            ("By rule era", ("era_2020_21", "era_2021_22", "era_2022_23_to_shift", "era_post_shift")))
SEASON_LABEL = re.compile(r"(?<![\d-])(\d{4}-\d{2})(?![\d-])")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
BANNED = re.compile(r"awaiting validation|\bfilms?\b|manual audit|manual review|hand audit", re.I)


class IngestError(ValueError):
    """An input is missing, unverifiable or inconsistent; nothing is written."""


@dataclass(frozen=True)
class Declared:
    """The declared seasons (bar_contract.json and the freeze manifest). Tests inject fictitious far-future labels."""
    test: tuple
    training: tuple
    tuning: str
    coverage: dict = field(default_factory=dict)

    @property
    def playoffs_alone(self) -> str:
        return self.test[-1]


def default_declared() -> Declared:
    """The declared seasons: test seasons and coverage notes from bar_contract.json (mirrors foul_spec), training and
    tuning seasons from foul_spec. Never read from the manifest under test, which is checked against them."""
    return Declared(test=tuple(CONTRACT["test_seasons"]), training=tuple(foul_spec.TRAINING_SEASONS),
                    tuning=str(foul_spec.TUNING_EVAL_SEASON), coverage=dict(CONTRACT["coverage_notes"]))


# ----------------------------------------------------------------------------- bytes, hashes, JSON

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strict_json(data: bytes, where: str):
    """JSON without NaN/Infinity or duplicate keys."""
    def bad_constant(name):
        raise IngestError(f"{where}: non-finite number {name}")

    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise IngestError(f"{where}: duplicate JSON keys")
        return dict(items)
    try:
        return json.loads(data.decode("utf-8"), parse_constant=bad_constant, object_pairs_hook=pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IngestError(f"{where}: not strict JSON ({exc})") from exc


def canonical_json(obj) -> bytes:
    return (json.dumps(obj, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


class Inputs:
    """Reads input files, checks each against the hash a trusted record holds, and records it for the bundle."""

    def __init__(self):
        self.records: list[dict] = []

    def read(self, path: Path, *, role: str, rel: str, expected: str | None, source: str) -> bytes:
        path = Path(path)
        if not path.is_file() or path.is_symlink():
            raise IngestError(f"{role}: {rel} is missing or not a regular file")
        data = path.read_bytes()
        digest = sha256_bytes(data)
        if expected is not None and digest != expected:
            raise IngestError(f"{role}: {rel} has sha256 {digest}, but {source} records {expected}")
        self.records.append({"role": role, "path": rel, "sha256": digest, "bytes": len(data),
                             "expected_from": source if expected is not None else f"root of trust: {source}"})
        return data

    def hash_only(self, path: Path, *, role: str, rel: str, expected: str, source: str) -> None:
        """Hash a file the bundle does not parse (predictions.pkl), streaming."""
        path = Path(path)
        if not path.is_file() or path.is_symlink():
            raise IngestError(f"{role}: {rel} is missing or not a regular file")
        h, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1 << 20), b""):
                h.update(chunk)
                size += len(chunk)
        if h.hexdigest() != expected:
            raise IngestError(f"{role}: {rel} has sha256 {h.hexdigest()}, but {source} records {expected}")
        self.records.append({"role": role, "path": rel, "sha256": expected, "bytes": size, "expected_from": source})


def tree_files(root: Path) -> list[str]:
    out = []
    for current, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            out.append((Path(current) / name).relative_to(root).as_posix())
    return out


def spec_hash_line(path: Path = SPEC_DOC) -> str:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("spec_sha256")]
    if len(lines) != 1:
        raise IngestError(f"{path.name} must hold exactly one spec_sha256 line")
    value = lines[0].split(":", 1)[1].strip()
    if not HEX64.match(value):
        raise IngestError(f"{path.name}: the spec_sha256 line is not a sha256")
    return value


# ----------------------------------------------------------------------------- decision rule

def conditions(skill: float, interval) -> dict:
    return {"statistical": bool(interval[1] < 0), "practical": bool(skill >= BAR_SKILL)}


def decision_category(per_season: list[dict]) -> str:
    """PROPOSED_BAR.md / foul_spec.decision_category; any withheld season gives ``withheld`` (not a category)."""
    if any(s.get("withheld") for s in per_season):
        return WITHHELD
    stat = [s["statistical"] for s in per_season]
    if all(stat) and all(s["practical"] for s in per_season):
        return "useful"
    if all(stat):
        return "real_but_below_bar"
    if not any(stat):
        return "unsupported"
    return "inconclusive"


def within(diff: float, tol: float) -> bool:
    return abs(diff) <= tol + REPLAY_FLOAT_SLACK


# ----------------------------------------------------------------------------- verification

@dataclass
class Verified:
    manifest: dict
    manifest_sha256: str
    freeze: dict
    ledger_sha256: str
    scoring: dict            # season -> {started, completed}
    decision_entry: dict
    runs: dict               # season -> {"dir", "receipt", "receipt_sha256", "steps": {step: result or None}}
    decision: dict
    decision_sha256: str
    replays: dict            # season -> receipt dict or {"missing": reason}
    replay_sha256: dict
    metadata: list | None
    checks: list
    anchor: dict | None = None   # the git anchor (freeze_anchor.resolve); None only for --synthetic


def _need(obj, key, where):
    if not isinstance(obj, dict) or key not in obj:
        raise IngestError(f"{where}: missing '{key}'")
    return obj[key]


def verify_manifest(inputs: Inputs, path: Path, declared: Declared) -> tuple[dict, str]:
    data = inputs.read(path, role="freeze_manifest", rel=Path(path).name, expected=None,
                       source="the freeze manifest committed at the freeze tag (its sha256 is checked against every "
                              "ledger entry, receipt and the decision)")
    manifest = strict_json(data, "freeze manifest")
    if manifest.get("study") != SPEC_ID or manifest.get("freeze_tag") != FREEZE_TAG:
        raise IngestError(f"freeze manifest: study must be {SPEC_ID} and freeze_tag {FREEZE_TAG}")
    seasons = _need(manifest, "seasons", "freeze manifest")
    if list(seasons.get("test") or []) != list(declared.test):
        raise IngestError(f"freeze manifest: test seasons {seasons.get('test')} differ from the declared {list(declared.test)}")
    if list(seasons.get("training") or []) != list(declared.training) or seasons.get("tuning") != declared.tuning:
        raise IngestError("freeze manifest: training or tuning seasons differ from the declared ones")
    spec = _need(manifest, "spec", "freeze manifest")
    if not HEX64.match(str(spec.get("spec_sha256"))):
        raise IngestError("freeze manifest: spec.spec_sha256 is not a sha256")
    entry = (manifest.get("files") or {}).get(REPLAY_SCRIPT) or {}
    if not HEX64.match(str(entry.get("sha256"))):
        raise IngestError(f"freeze manifest: no sha256 for the replay script {REPLAY_SCRIPT}")
    return manifest, sha256_bytes(data)


def verify_ledger(inputs: Inputs, path: Path, declared: Declared, manifest_sha256: str, spec_sha256: str) -> tuple:
    data = inputs.read(path, role="results_ledger", rel=Path(path).name, expected=None,
                       source="the committed results ledger (single-scoring record, spec section 12)")
    ledger = strict_json(data, "results ledger")
    if ledger.get("ledger_version") != LEDGER_VERSION or not isinstance(ledger.get("entries"), list):
        raise IngestError(f"results ledger: not a {LEDGER_VERSION} ledger")
    entries = ledger["entries"]
    commits = {e.get("tag_commit") for e in entries}
    if len(commits) != 1 or not HEX40.match(str(next(iter(commits)))):
        raise IngestError(f"results ledger: entries name {len(commits)} tag commits; one freeze is required")
    tag_commit = next(iter(commits))
    for e in entries:
        if e.get("manifest_sha256") != manifest_sha256:
            raise IngestError(f"results ledger: an entry ({e.get('event')}, {e.get('season')}) was made under another "
                              "freeze manifest")
        if "spec_sha256" in e and e["spec_sha256"] != spec_sha256:
            raise IngestError("results ledger: an entry names another spec_sha256")
        if e.get("runner_version") != RUNNER_VERSION:
            raise IngestError(f"results ledger: an entry was written by {e.get('runner_version')}, not {RUNNER_VERSION}")
    scoring = {}
    for season in declared.test:
        started = [e for e in entries if e.get("season") == season and e.get("event") == "scoring_started"]
        done = [e for e in entries if e.get("season") == season and e.get("event") == "scoring_completed"]
        if len(started) != 1 or len(done) != 1 or started[0].get("attempt_id") != done[0].get("attempt_id"):
            raise IngestError(f"results ledger: {season} does not have exactly one started and one completed scoring "
                              "with the same attempt id")
        if done[0].get("mode") != "final" or started[0].get("mode") != "final":
            raise IngestError(f"results ledger: {season} was not scored in final mode")
        status = done[0].get("status")
        if status == "invalid":
            raise IngestError(f"results ledger: the {season} scoring is marked invalid")
        if status not in (*ACCEPTED_STATUS, "aborted"):
            raise IngestError(f"results ledger: unknown status {status!r} for {season}")
        scoring[season] = {"started": started[0], "completed": done[0]}
    decided = [e for e in entries if e.get("event") == "decision_recorded"]
    if len(decided) != 1 or not HEX64.match(str(decided[0].get("decision_sha256"))):
        raise IngestError("results ledger: exactly one decision_recorded entry is required")
    return sha256_bytes(data), tag_commit, scoring, decided[0]


def verify_run(inputs: Inputs, season: str, root: Path, completed: dict, freeze: dict) -> dict:
    """One runner output directory against its ledger entry: receipt hash, identity, and every output file."""
    role = f"runner:{season}"
    root = Path(root)
    if not root.is_dir():
        raise IngestError(f"{role}: runner directory {root.name} does not exist")
    expected_files = completed.get("output_files")
    if not isinstance(expected_files, dict) or not expected_files:
        raise IngestError(f"{role}: the ledger records no output files")
    receipt_sha = completed.get("receipt_sha256")
    if not HEX64.match(str(receipt_sha)):
        raise IngestError(f"{role}: the ledger records no receipt sha256 (status {completed.get('status')})")
    receipt = strict_json(inputs.read(root / RECEIPT, role=role, rel=RECEIPT, expected=receipt_sha,
                                      source=f"results ledger scoring_completed[{season}].receipt_sha256"), f"{role} receipt")
    for key, want in (("season", season), ("attempt_id", completed.get("attempt_id")), ("status", completed.get("status")),
                      ("mode", "final"), ("runner_version", RUNNER_VERSION)):
        if receipt.get(key) != want:
            raise IngestError(f"{role}: receipt {key} is {receipt.get(key)!r}, the ledger says {want!r}")
    rf = receipt.get("freeze") or {}
    for key in ("manifest_sha256", "tag_commit", "spec_sha256"):
        if rf.get(key) != freeze[key]:
            raise IngestError(f"{role}: receipt freeze.{key} differs from the verified freeze")
    if rf.get("tag") != FREEZE_TAG:
        raise IngestError(f"{role}: receipt freeze tag is {rf.get('tag')!r}")
    if receipt.get("output_files") != expected_files:
        raise IngestError(f"{role}: receipt output_files differ from the ledger's")
    if receipt.get("integrity_problems"):
        raise IngestError(f"{role}: the receipt records integrity problems {receipt['integrity_problems']}")
    present = [f for f in tree_files(root) if f != RECEIPT]
    extra = sorted(set(present) - set(expected_files))
    missing = sorted(set(expected_files) - set(present))
    if extra or missing:
        raise IngestError(f"{role}: files differ from the ledger record (missing {missing}, unrecorded {extra})")
    steps, step_status = {}, receipt.get("steps") or {}
    for rel, digest in sorted(expected_files.items()):
        source = f"results ledger scoring_completed[{season}].output_files"
        if rel == PREDICTIONS:
            inputs.hash_only(root / rel, role=role, rel=rel, expected=digest, source=source)
            continue
        data = inputs.read(root / rel, role=role, rel=rel, expected=digest, source=source)
        step = rel.split("/", 1)[0]
        if rel.endswith("/result.json") and step in STEPS:
            steps[step] = strict_json(data, f"{role} {rel}")
        elif rel == PREDICTIONS_INFO:
            info = strict_json(data, f"{role} {rel}")
            if info.get("sha256") != expected_files.get(PREDICTIONS):
                raise IngestError(f"{role}: predictions.json records another predictions.pkl sha256")
            steps["_predictions"] = info
        elif rel.endswith("/error.txt"):
            steps.setdefault("_errors", {})[step] = data.decode("utf-8", "replace").strip().splitlines()[-1:]
    for step in STEPS:
        status = (step_status.get(step) or {}).get("status")
        if status in ("ok", "withheld") and step not in steps:
            raise IngestError(f"{role}: step {step} is {status} but has no result.json")
        if status not in ("ok", "withheld", "failed", "not_applicable"):
            raise IngestError(f"{role}: step {step} has status {status!r}")
    return {"receipt": receipt, "receipt_sha256": receipt_sha, "results": steps,
            "status": {s: (step_status.get(s) or {}).get("status") for s in STEPS},
            "errors": {s: (step_status.get(s) or {}).get("error") for s in STEPS if (step_status.get(s) or {}).get("error")}}


def verify_decision(inputs: Inputs, root: Path, entry: dict, freeze: dict) -> tuple[dict, str]:
    root = Path(root)
    if not root.is_dir():
        raise IngestError("decision: the decision directory does not exist")
    present = tree_files(root)
    if present != [DECISION_FILE]:
        raise IngestError(f"decision: the directory must hold only {DECISION_FILE}, found {present}")
    data = inputs.read(root / DECISION_FILE, role="decision", rel=DECISION_FILE, expected=entry["decision_sha256"],
                       source="results ledger decision_recorded.decision_sha256")
    record = strict_json(data, "decision.json")
    for key in ("manifest_sha256", "tag_commit"):
        if record.get(key) != freeze[key]:
            raise IngestError(f"decision: {key} differs from the verified freeze")
    if record.get("runner_version") != RUNNER_VERSION:
        raise IngestError("decision: written by another runner version")
    return record, sha256_bytes(data)


def verify_replay(inputs: Inputs, season: str, root: Path, freeze: dict, manifest: dict, ledger_hashes: dict,
                  prior_sha256: str | None) -> tuple[dict, str]:
    role = f"replay:{season}"
    root = Path(root)
    if not root.is_dir():
        raise IngestError(f"{role}: replay directory does not exist")
    data = inputs.read(root / REPLAY_RECEIPT, role=role, rel=REPLAY_RECEIPT, expected=None,
                       source="the independent replay's one-time receipt (checked against the freeze manifest, the "
                              "ledger and the prior replay receipt)")
    receipt = strict_json(data, f"{role} receipt")
    if receipt.get("version") != REPLAY_VERSION or (receipt.get("split") or {}).get("name") != "final":
        raise IngestError(f"{role}: not a final-split {REPLAY_VERSION} receipt")
    if list(receipt.get("seasons_scored") or []) != [season]:
        raise IngestError(f"{role}: the receipt replays {receipt.get('seasons_scored')}, not [{season}]")
    script = manifest["files"][REPLAY_SCRIPT]["sha256"]
    if (receipt.get("module_sha256") or {}).get("replay.py") != script:
        raise IngestError(f"{role}: the replay script's sha256 differs from the freeze manifest's entry")
    pre = receipt.get("final_preconditions") or {}
    if pre.get("manifest_sha256") != freeze["manifest_sha256"] or pre.get("tag_commit") != freeze["tag_commit"] \
            or pre.get("script_sha256") != script:
        raise IngestError(f"{role}: the replay ran under another freeze or script")
    compared = (receipt.get("inputs") or {}).get("runner_results") or []
    if not compared:
        raise IngestError(f"{role}: the replay compared with no runner result")
    for item in compared:
        if item.get("sha256") not in ledger_hashes:
            raise IngestError(f"{role}: a runner result it compared with ({Path(str(item.get('path'))).name}) has a "
                              "sha256 the ledger does not record")
    prior = (receipt.get("inputs") or {}).get("prior_receipt")
    if prior_sha256 is None and prior is not None:
        raise IngestError(f"{role}: the first test season's replay names a prior receipt")
    if prior_sha256 is not None and (prior or {}).get("sha256") != prior_sha256:
        raise IngestError(f"{role}: the prior receipt is not the verified earlier replay receipt")
    features = receipt.get("features") or {}
    if (root / "replay_features.pkl").exists():
        inputs.hash_only(root / "replay_features.pkl", role=role, rel="replay_features.pkl",
                         expected=features.get("file_sha256"), source=f"{role} receipt features.file_sha256")
    extra = sorted(set(tree_files(root)) - {REPLAY_RECEIPT, "replay_features.pkl"})
    if extra:
        raise IngestError(f"{role}: unrecorded files {extra}")
    return receipt, sha256_bytes(data)


def read_metadata(inputs: Inputs, path: Path, manifest: dict, declared: Declared) -> list:
    entry = (((manifest.get("inputs") or {}).get("metadata") or {}).get("files") or {}).get("game_metadata.csv") or {}
    if not HEX64.match(str(entry.get("sha256"))):
        raise IngestError("freeze manifest: no sha256 for inputs.metadata game_metadata.csv")
    data = inputs.read(path, role="metadata", rel="game_metadata.csv", expected=entry["sha256"],
                       source="freeze manifest inputs.metadata.files[game_metadata.csv]")
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    need = {"game_id", "season", "game_type", "date", "home_tricode", "away_tricode"}
    if not need <= set(reader.fieldnames or ()):
        raise IngestError(f"metadata: columns {sorted(need)} are required")
    return [{"game_id": r["game_id"], "season": r["season"], "game_type": r["game_type"], "date": r["date"],
             "home": r["home_tricode"], "away": r["away_tricode"]}
            for r in reader if r["season"] in declared.test]


def verify_inputs(*, ledger: Path, manifest: Path, seasons: dict, decision: Path, replays: dict,
                  replay_missing: dict | None = None, metadata: Path | None = None, declared: Declared | None = None,
                  synthetic: bool = False, spec_doc: Path = SPEC_DOC, repo: Path | None = REPO,
                  ledger_ref: str = ANCHOR.MAIN_REF) -> tuple[Verified, Inputs]:
    inputs = Inputs()
    replay_missing = dict(replay_missing or {})
    declared = declared or default_declared()
    if set(seasons) != set(declared.test):
        raise IngestError(f"runner directories are required for exactly {list(declared.test)}, got {sorted(seasons)}")
    if set(replays) & set(replay_missing) or set(replays) | set(replay_missing) != set(declared.test):
        raise IngestError(f"each test season needs exactly one --replay or --replay-missing ({list(declared.test)})")
    for season, reason in replay_missing.items():
        if not str(reason).strip():
            raise IngestError(f"--replay-missing {season} needs a reason")
    if synthetic and metadata is not None:
        raise IngestError("--synthetic reads no metadata: real dates and teams never sit beside synthetic numbers")
    checks = []
    man, manifest_sha = verify_manifest(inputs, manifest, declared)
    spec_sha = man["spec"]["spec_sha256"]
    if not synthetic:
        line = spec_hash_line(spec_doc)
        if spec_sha != line:
            raise IngestError(f"the freeze manifest's spec_sha256 {spec_sha[:12]}… is not this checkout's spec hash "
                              f"line {line[:12]}…")
        checks.append("the freeze manifest's spec_sha256 equals the hash line of docs/FOUL_PREDICTOR_SPEC.md")
    ledger_sha, tag_commit, scoring, decided = verify_ledger(inputs, ledger, declared, manifest_sha, spec_sha)
    freeze = {"manifest_sha256": manifest_sha, "tag_commit": tag_commit, "spec_sha256": spec_sha, "tag": FREEZE_TAG}
    checks.append("every ledger entry carries the freeze manifest's sha256 and one tag commit")
    checks.append("exactly one started and one completed scoring per test season (same attempt) and one decision")
    runs, ledger_hashes = {}, {decided["decision_sha256"]}
    for season in declared.test:
        completed = scoring[season]["completed"]
        if completed.get("status") == "aborted":
            runs[season] = {"aborted": completed.get("error") or "the scoring was aborted", "results": {}, "status": {},
                            "receipt": None, "receipt_sha256": None, "errors": {}}
            continue
        runs[season] = verify_run(inputs, season, seasons[season], completed, freeze)
        ledger_hashes.update(completed["output_files"].values())
    checks.append("each runner receipt hashes to the ledger's receipt_sha256 and matches its season, attempt, status, "
                  "freeze and output files; each runner directory holds exactly the recorded files, each with its "
                  "recorded sha256")
    decision_record, decision_sha = verify_decision(inputs, decision, decided, freeze)
    checks.append("decision.json hashes to the ledger's decision_sha256 under the same freeze")
    replay_receipts, replay_shas, prior = {}, {}, None
    for season in declared.test:
        if season in replay_missing:
            replay_receipts[season] = {"missing": str(replay_missing[season])}
            prior = None
            continue
        receipt, sha = verify_replay(inputs, season, replays[season], freeze, man, ledger_hashes, prior)
        replay_receipts[season], replay_shas[season], prior = receipt, sha, sha
    if replays:
        checks.append("each replay receipt is a final-split receipt of its season by the frozen replay script under "
                      "the same freeze; every runner result it compared with has a ledger-recorded sha256; the later "
                      "receipt's prior receipt is the earlier one")
    meta = read_metadata(inputs, metadata, man, declared) if metadata is not None else None
    if meta is not None:
        checks.append("game_metadata.csv hashes to the freeze manifest's inputs.metadata entry")
    anchor = None
    if not synthetic:  # last, so a content problem is reported as such; nothing is written either way
        try:
            anchor = ANCHOR.resolve(repo, manifest_sha256=manifest_sha, ledger_sha256=ledger_sha,
                                    expected_tag_commit=tag_commit, ledger_ref=ledger_ref)
        except ANCHOR.AnchorError as exc:
            raise IngestError(f"git anchor: {exc}") from exc
        checks.append(f"the freeze tag {FREEZE_TAG} is at the ledger's tag commit locally and on origin; the freeze "
                      "manifest is byte for byte the one committed at the tag; the results ledger is byte for byte "
                      f"the one committed at {ledger_ref} ({anchor['ledger_commit'][:12]}), reachable from "
                      f"{ANCHOR.MAIN_REF}")
    return Verified(manifest=man, manifest_sha256=manifest_sha, freeze=freeze, ledger_sha256=ledger_sha,
                    scoring=scoring, decision_entry=decided, runs=runs, decision=decision_record,
                    decision_sha256=decision_sha, replays=replay_receipts, replay_sha256=replay_shas, metadata=meta,
                    checks=checks, anchor=anchor), inputs


# ----------------------------------------------------------------------------- mapping helpers

def _f(x):
    """A finite float or None."""
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _ci(x):
    if not isinstance(x, (list, tuple)) or len(x) != 2:
        return None
    lo, hi = _f(x[0]), _f(x[1])
    return None if lo is None or hi is None else [lo, hi]


def _ci_open(x):
    """An interval whose upper end may be unbounded (None)."""
    if not isinstance(x, (list, tuple)) or len(x) != 2 or _f(x[0]) is None:
        return None
    return [_f(x[0]), _f(x[1])]


def _int(x):
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def _withheld(obj) -> str | None:
    """The reason of a runner result given as ``{"withheld": True, "reason": ...}`` (or ``{"withheld": "<reason>"}``)."""
    if not isinstance(obj, dict) or not obj.get("withheld"):
        return None
    flag = obj["withheld"]
    return str(obj.get("reason") or (flag if isinstance(flag, str) else "withheld"))


STEP_LABELS = {"primary": "the primary step", "secondary_metrics": "the secondary-metrics step",
               **{f"analysis_{a}": f"analysis {a}" for a in "ABCDEFGHIJKLMNO"}}
# Sections whose per-season reasons reach the artifact through their own ``withheld`` maps (shap, interactions, pdp).
SEASON_MAP_SECTIONS = ("attribution",)


def _usable(result):
    """A runner result that is present and not a withheld record, else None."""
    return result if isinstance(result, dict) and result and not _withheld(result) else None


def _sample_rows(block: dict):
    """The rows a sampled analysis actually used: min(declared sample, the season's rows)."""
    sample, rows = _int(block.get("sample")), _int(block.get("rows"))
    return min(sample, rows) if sample is not None and rows is not None else sample


def _common(sizes: dict):
    """One sample size when every season used the same, else None (the per-season sizes are reported)."""
    values = set(sizes.values())
    return next(iter(values)) if len(values) == 1 else None


class Builder:
    """Maps verified runner results onto the results schema (``foul-predictor-results-v1``).

    A step that failed, was withheld, or belongs to an aborted scoring is never dropped silently: ``note`` records its
    reason per artifact section and season, and ``withheld_meta`` turns those records into ``meta.withheld_sections``
    (the section has nothing else to show), ``meta.withheld_seasons`` (per season, shown with the other season's
    values) and ``bundle.withheld`` (every reason, for the paper)."""

    def __init__(self, v: Verified, declared: Declared, feature_groups: dict | None = None):
        self.v, self.d = v, declared
        self.groups = feature_groups or {}
        self.withheld_sections: dict = {}     # section -> reason for the whole section
        self.notes: dict = {}                 # section -> season -> [reasons]
        self.got: set = set()                 # sections with at least one usable step result
        self.unavailable: list = []

    # --- access
    def step(self, season: str, step: str):
        run = self.v.runs[season]
        if run.get("aborted"):
            return None
        return run["results"].get(step)

    def note(self, section: str, season: str, reason: str):
        reasons = self.notes.setdefault(section, {}).setdefault(season, [])
        if reason not in reasons:
            reasons.append(reason)

    def reason(self, section: str, season: str) -> str | None:
        return "; ".join(self.notes.get(section, {}).get(season, [])) or None

    def step_or_note(self, section: str, season: str, step: str):
        """The step's usable result, or None with its reason recorded (failed, withheld, aborted)."""
        run = self.v.runs[season]
        label = STEP_LABELS[step]
        if run.get("aborted"):
            self.note(section, season, f"the {season} scoring was aborted ({run['aborted']})")
            return None
        status = run["status"].get(step)
        if status == "not_applicable":
            return None
        result = run["results"].get(step)
        if result is None:
            error = str(run["errors"].get(step) or "").strip() or "no error recorded"
            self.note(section, season, f"{label} {status or 'produced no result'}: {error}")
            return None
        why = _withheld(result)
        if why is not None:
            self.note(section, season, f"{label} withheld: {why}")
            return None
        self.got.add(section)
        return result

    def withhold(self, section: str, reason: str):
        self.withheld_sections.setdefault(section, reason)

    def withheld_meta(self) -> tuple[dict, dict, dict]:
        """(meta.withheld_sections, meta.withheld_seasons, bundle.withheld)."""
        whole, seasons, every = {}, {}, {}
        for section in sorted(set(self.withheld_sections) | set(self.notes)):
            per = {s: "; ".join(r) for s, r in self.notes.get(section, {}).items()}
            explicit = self.withheld_sections.get(section)
            if per:
                every[section] = per
            if section != "bar" and (explicit or section not in self.got):
                whole[section] = "; ".join(([explicit] if explicit else []) + [f"{s}: {t}" for s, t in per.items()])
            elif per and section not in SEASON_MAP_SECTIONS:
                seasons[section] = per
        return whole, seasons, {"sections": whole, "seasons": every}

    def group_of(self, feature: str) -> str | None:
        for group, columns in self.groups.items():
            if feature in columns:
                return group
        return None

    # --- sections
    def bar(self) -> dict:
        rows, base = [], None
        for season in self.d.test:
            primary = self.step(season, "primary")
            run = self.v.runs[season]
            if run.get("aborted") or primary is None or _withheld(primary):
                reason = (run.get("aborted") or _withheld(primary)
                          or f"the primary step {run['status'].get('primary')}: {run['errors'].get('primary')}")
                rows.append({"season": season, "withheld": reason})
                continue
            b = primary["bar"]
            base = _f(b.get("base_rate")) if base is None else base
            sec = self.step_or_note("bar", season, "secondary_metrics") or {}
            model, ref = sec.get("model") or {}, _usable(sec.get("reference")) or {}
            pa, dl = _usable(sec.get("paired_auc")) or {}, _usable(sec.get("delong_sensitivity")) or {}
            rows.append({"season": season, "games": _int(b.get("games")), "possessions": _int(b.get("rows")),
                         "mcfadden": _f(b.get("skill")), "mcfadden_reference": _f(b.get("reference_skill")),
                         "delta_logloss": _f(b.get("delta_mean_log_loss")),
                         "delta_logloss_ci95": _ci(b.get("delta_interval_95")),
                         "auc": _f(model.get("roc_auc")), "auc_reference": _f(ref.get("roc_auc")),
                         "delta_auc": _f(pa.get("estimate")), "delta_auc_ci95": _ci(pa.get("interval_95")),
                         "delong_p": _f(dl.get("p_value")), "pr_auc": _f(model.get("pr_auc")),
                         "brier_skill": _f(model.get("brier_skill")),
                         "calibration_slope": _f((model.get("calibration") or {}).get("slope")),
                         "calibration_intercept": _f((model.get("calibration") or {}).get("intercept"))})
        flags = [{"withheld": True} if r.get("withheld") else conditions(r["mcfadden"], r["delta_logloss_ci95"])
                 for r in rows]
        computed = decision_category(flags)
        recorded = (self.v.decision.get("decision") or {}).get("category")
        if recorded != computed:
            raise IngestError(f"decision.json says {recorded!r}, the approved rule on the verified primary results "
                              f"gives {computed!r}")
        return {"threshold_mcfadden": BAR_SKILL, "interval_level": BAR_LEVEL, "bootstrap_resamples": BAR_RESAMPLES,
                "base_rate_training": base, "decision": computed, "seasons": rows}

    def model(self) -> dict:
        mm = self.v.manifest.get("main_model") or {}
        cal = mm.get("calibration_decision") or {}
        family = {"lightgbm": "LightGBM", "hgb": "HistGradientBoosting"}.get(mm.get("family"), mm.get("family"))
        return {"family": family, "config": dict(mm.get("params") or {}), "best_iteration": _int(mm.get("n_iter")),
                "tuning_season": self.d.tuning, "tuning_logloss": None,
                "tuning_calibration_slope": _f(cal.get("b")), "platt_applied": bool(cal.get("platt"))}

    def models(self) -> dict:
        rows = {mid: [] for mid in ("reference", *FAMILY_IDS)}
        paired = {key: [] for key in PAIRED}
        for season in self.d.test:
            F = self.step_or_note("models", season, "analysis_F")
            primary = _usable(self.step(season, "primary")) or {}
            sec = _usable(self.step(season, "secondary_metrics")) or {}
            if F is None:  # the season's reason is in withheld_seasons["models"]; no row stands in for it
                continue
            if not primary:
                rows["reference"].append({"season": season, "withheld": _withheld(self.step(season, "primary"))
                                          or "no primary result"})
            else:
                rows["reference"].append({"season": season, "mcfadden": _f(primary["bar"].get("reference_skill")),
                                          "auc": _f((_usable(sec.get("reference")) or {}).get("roc_auc"))})
            for mid, name in FAMILY_IDS.items():
                m, vs = (F.get("models") or {}).get(name), (F.get("vs_reference") or {}).get(name)
                why = _withheld(m) if isinstance(m, dict) else f"analysis F reported no result for {name}"
                if why:
                    rows[mid].append({"season": season, "withheld": why})
                    continue
                entry = {"season": season, "mcfadden": _f(m.get("mcfadden")), "auc": _f(m.get("roc_auc"))}
                if isinstance(vs, dict) and not _withheld(vs):
                    entry.update(delta_logloss=_f(vs.get("estimate")), delta_logloss_ci95=_ci(vs.get("interval_95")))
                rows[mid].append(entry)
            for key, name in PAIRED.items():
                p = (F.get("pairs") or {}).get(name)
                if not isinstance(p, dict) or _withheld(p):
                    paired[key].append({"season": season,
                                        "withheld": _withheld(p) or f"analysis F reported no result for {name}"})
                else:
                    paired[key].append({"season": season, "delta_logloss": _f(p.get("estimate")),
                                        "ci95": _ci(p.get("interval_95"))})
        return {"rows": [{"id": mid, "per_season": per} for mid, per in rows.items()],
                "paired": [{"model": a, "versus": b, "per_season": paired[(a, b)]} for a, b in PAIRED]}

    def _g_row(self, r: dict, season: str, source: str) -> dict | None:
        if not r.get("available"):
            self.unavailable.append(f"G: subset {r.get('subset')} of {season} ({source}) not available")
            return None
        return {"subset": "overall" if r["subset"] in ("all",) or str(r["subset"]).startswith("season:") else r["subset"],
                "season": season, "source": source, "mcfadden_train_base": _f(r.get("mcfadden_model")),
                "mcfadden_subset_base": _f(r.get("mcfadden_model_subset_rate")),
                "mcfadden_reference": _f(r.get("mcfadden_reference")), "auc": _f(r.get("auc_model")),
                "delta_logloss": _f(r.get("delta_log_loss")), "delta_logloss_ci95": _ci(r.get("delta_interval_95")),
                "possessions": _int(r.get("rows"))}

    def where(self) -> dict:
        rows = []
        first = None
        for season in self.d.test:
            G = self.step_or_note("where", season, "analysis_G")
            if G is None:
                continue
            first = first or G
            for r in (G.get("scored") or {}).get("table") or []:
                row = self._g_row(r, season, "test season")
                if row and row["mcfadden_train_base"] is not None:
                    rows.append(row)
        if first is not None:  # training out-of-fold rows are the same in every run: taken from the first season's
            for r in (first.get("training_out_of_fold") or {}).get("table") or []:
                sub = str(r.get("subset"))
                if sub.startswith("season:"):
                    row = self._g_row(r, sub.split(":", 1)[1], "out-of-fold, training")
                elif sub.startswith("era_"):
                    row = self._g_row(r, "Training seasons", "out-of-fold, training")
                else:
                    continue
                if row and row["mcfadden_train_base"] is not None:
                    rows.append(row)
        groups = []
        for title, subsets in G_GROUPS:
            mine = [r for r in rows if r["subset"] in subsets]
            if mine:
                groups.append({"title": title, "rows": mine})
        if not groups and first is not None:
            self.withhold("where", "analysis G produced no subset rows")
        return {"groups": groups}

    def ablation(self) -> dict:
        out = {g: [] for g in MAIN_GROUPS}
        for season in self.d.test:
            A = self.step_or_note("groups", season, "analysis_A")
            for r in (A or {}).get("table") or []:
                if r.get("group") in out:
                    out[r["group"]].append({"season": season, "delta_logloss": _f(r.get("mean_delta_log_loss")),
                                            "ci95": _ci(r.get("interval_95")), "ci995": _ci(r.get("interval_99_5")),
                                            "p_holm": _f(r.get("p_holm"))})
        return {"rows": [{"group": g, "per_season": per} for g, per in out.items()]}

    def add_one(self) -> dict:
        out = {g: [] for g in ADDED_GROUPS}
        for season in self.d.test:
            B = self.step_or_note("groups", season, "analysis_B")
            for r in (B or {}).get("table") or []:
                if r.get("group") in out:
                    out[r["group"]].append({"season": season, "delta_logloss": _f(r.get("mean_delta_log_loss")),
                                            "ci95": _ci(r.get("interval_95"))})
        return {"context_groups": list(CONTEXT_GROUPS), "rows": [{"group": g, "per_season": per}
                                                                  for g, per in out.items()]}

    def permutation(self) -> dict:
        out, repeats = {g: [] for g in MAIN_GROUPS}, None
        for season in self.d.test:
            C = self.step_or_note("groups", season, "analysis_C")
            if C is None:
                continue
            repeats = repeats or _int(C.get("repeats"))
            for r in C.get("table") or []:
                if r.get("group") in out:
                    out[r["group"]].append({"season": season, "mean": _f(r.get("mean_increase")),
                                            "sd": _f(r.get("sd_increase"))})
        return {"repeats": repeats, "rows": [{"group": g, "per_season": per} for g, per in out.items()]}

    def shap(self) -> tuple[dict, dict]:
        values, withheld, sizes = {}, {}, {}
        pair_values, int_withheld, isizes, order = {}, {}, {}, []
        for season in self.d.test:
            D = self.step_or_note("attribution", season, "analysis_D")
            if D is None:   # a failed or withheld step: both D outputs are withheld for the season, with its reason
                why = self.reason("attribution", season) or f"analysis D produced no result for {season}"
                withheld[season] = int_withheld[season] = why
                continue
            imp = D.get("importance") or {}
            if _withheld(imp):
                withheld[season] = _withheld(imp)
            else:
                sizes[season] = _sample_rows(imp)
                table = sorted(imp.get("table") or [], key=lambda r: (-(_f(r.get("mean_abs_shap")) or 0), r["feature"]))
                values[season] = {r["feature"]: _f(r.get("mean_abs_shap")) for r in table}
                for r in table[:SHAP_FEATURES_PER_SEASON]:
                    if r["feature"] not in order:
                        order.append(r["feature"])
            inter = D.get("interactions") or {}
            if _withheld(inter):
                int_withheld[season] = _withheld(inter)
                continue
            isizes[season] = _sample_rows(inter)
            for r in [*(x for x in inter.get("named") or [] if x.get("available", True)), *(inter.get("top_pairs") or [])]:
                pair = (r["feature_a"], r["feature_b"])
                key = next((k for k in pair_values if frozenset(k) == frozenset(pair)), pair)  # one row per pair
                pair_values.setdefault(key, {})[season] = _f(r.get("mean_abs_interaction"))
        features = [{"feature": f, "group": self.group_of(f),
                     "per_season": [{"season": s, "mean_abs": values[s].get(f)} for s in self.d.test if s in values]}
                    for f in order]
        declared = {frozenset(p) for p in DECLARED_PAIRS}
        pairs = [{"pair": list(p), "declared": frozenset(p) in declared,
                  "per_season": [{"season": s, "mean_abs": v} for s, v in per.items()]}
                 for p, per in pair_values.items()]
        shap = {"sample_size": _common(sizes), "sample_rows": sizes, "features": features,
                **({WITHHELD: withheld} if withheld else {})}
        interactions = {"sample_size": _common(isizes), "sample_rows": isizes, "pairs": pairs,
                        **({WITHHELD: int_withheld} if int_withheld else {})}
        return shap, interactions

    @staticmethod
    def _curve(feature: dict, season: str, cats: list | None) -> dict:
        grid = feature.get("grid") or []
        xs = [cats.index(g["value"]) if cats is not None else _f(g.get("value")) for g in grid]
        curve = {"season": season, "x": xs, "pd": [_f(g.get("pd")) for g in grid],
                 "ice_centred_p10": [_f(g.get("centred_ice_q10")) for g in grid],
                 "ice_centred_p50": [_f(g.get("centred_ice_q50")) for g in grid],
                 "ice_centred_p90": [_f(g.get("centred_ice_q90")) for g in grid]}
        missing = feature.get("missing_value")
        if isinstance(missing, dict) and _f(missing.get("pd")) is not None:
            curve["pd_missing"] = _f(missing["pd"])
        return curve

    def pdp(self, shap_withheld: dict) -> dict:
        features, withheld, sizes = {}, dict(shap_withheld), {}
        for season in self.d.test:
            E = self.step_or_note("attribution", season, "analysis_E")
            if season in withheld:
                if E is None:   # E's own reason joins the SHAP reason
                    withheld[season] = self.reason("attribution", season) or withheld[season]
                continue
            if E is None:
                withheld[season] = self.reason("attribution", season) or f"analysis E produced no result for {season}"
                continue
            sizes[season] = _sample_rows(E)
            for f in E.get("features") or []:
                if not f.get("available") or not f.get("grid"):
                    self.unavailable.append(f"E: {f.get('feature')} of {season} not available")
                    continue
                entry = features.setdefault(f["feature"], {"feature": f["feature"], "x_label": f["feature"],
                                                            "curves": []})
                cats = None
                if f.get("categorical"):
                    cats = entry.setdefault("categories", [str(g["value"]) for g in f["grid"]])
                    if [str(g["value"]) for g in f["grid"]] != cats:
                        raise IngestError(f"E: {f['feature']} has different categories across seasons")
                entry["curves"].append(self._curve(f, season, cats))
        return {"sample_size": _common(sizes), "sample_rows": sizes, "features": list(features.values()),
                **({WITHHELD: withheld} if withheld else {})}

    def foul_types(self) -> dict:
        out = {t: [] for t in ("y_shooting", "y_nonshooting")}
        for season in self.d.test:
            H = self.step_or_note("types", season, "analysis_H")
            for r in (H or {}).get("table") or []:
                if r.get("target") not in out:
                    continue
                entry = {"season": season, "mcfadden": _f(r.get("mcfadden")), "auc": _f(r.get("roc_auc")),
                         "base_rate": _f(r.get("base_rate"))}
                top = r.get("top_features")
                if _withheld(top) or (isinstance(r.get("shap"), dict) and _withheld(r["shap"])):
                    entry["top_features_withheld"] = _withheld(top) or _withheld(r["shap"])
                else:
                    entry["top_features"] = [t["feature"] for t in (top or [])][:10]
                out[r["target"]].append(entry)
        return {"rows": [{"target": t, "label": TYPE_LABELS[t], "per_season": per} for t, per in out.items()]}

    def players(self, shap_withheld: dict) -> dict:
        """I. A SHAP read's mean |SHAP| uses D's sample, so a season whose D values are withheld reports none."""
        first = None
        groups = {"def": {"role": "defense", "label": "Defenders", "top": [], "bottom": [], "replication": []},
                  "off": {"role": "offense", "label": "Offensive players", "top": [], "bottom": [], "replication": []}}
        reads = {(name, f): {"read": name, "feature": f, "per_season": []}
                 for name, (_, features, _) in PLAYER_READS.items() for f in features}
        for season in self.d.test:
            res = self.step_or_note("players", season, "analysis_I")
            if res is None:
                continue
            first = first or res
            for r in (res.get("replication") or {}).get("table") or []:
                if r.get("side") in groups:
                    groups[r["side"]]["replication"].append({"season": season, "pearson": _f(r.get("pearson")),
                                                             "spearman": _f(r.get("spearman")),
                                                             "n_players": _int(r.get("players"))})
            for name, (key, features, shap_read) in PLAYER_READS.items():
                block = res.get(key) or {}
                pdp = block.get("pdp") if "pdp" in block else block
                shap = block.get("shap") if shap_read else None
                shap_rows = {r.get("feature", features[i] if i < len(features) else None): r
                             for i, r in enumerate((shap or {}).get("table") or [])}
                for f in features:
                    feat = next((x for x in (pdp or {}).get("features") or [] if x.get("feature") == f), None)
                    entry = {"season": season}
                    if feat is None or not feat.get("available") or not feat.get("grid"):
                        entry["empty"] = "no non-missing value of the feature in the read's rows"
                    else:
                        cats = [str(g["value"]) for g in feat["grid"]] if feat.get("categorical") else None
                        entry.update({k: v for k, v in self._curve(feat, season, cats).items() if k != "season"})
                    if shap_read and isinstance(shap, dict) and not _withheld(shap) and f in shap_rows \
                            and season not in shap_withheld:
                        entry["mean_abs_shap"] = _f(shap_rows[f].get("mean_abs_shap"))
                    reads[(name, f)]["per_season"].append(entry)
        if first is None:
            return {"groups": list(groups.values()), "reads": list(reads.values())}
        trained = first.get("training_out_of_fold") or {}
        for side, g in groups.items():
            ranked = (trained.get("ranked") or {}).get(side) or {}
            for which in ("top", "bottom"):
                g[which] = [{"name": f"Player {r.get('person_id')}", "effect": _f(r.get("effect")),
                             "ci95": _ci([r.get("lower_95"), r.get("upper_95")]), "possessions": _int(r.get("possessions"))}
                            for r in ranked.get(which) or []]
        return {"min_possessions": _int(trained.get("minimum_possessions")),
                "bootstrap_refits": _int((trained.get("bootstrap") or {}).get("resamples")),
                "lambda": _f((trained.get("penalty") or {}).get("lambda")),
                "groups": list(groups.values()), "reads": list(reads.values())}

    @staticmethod
    def _variance_row(fit: dict, sample: str, source: str) -> dict:
        """One J(i) fit; the runner's boundary flags and share are carried (a share is not identified when either
        variance component sits at its lower bound: with s_g there it is near 1 by construction)."""
        comp = fit.get("components") or {}
        official, game = comp.get("official") or {}, comp.get("game") or {}
        interval = _ci_open(official.get("sd_interval_95"))
        return {"sample": sample, "source": source, "s_official": _f(official.get("sd")), "s_official_ci95": interval,
                "s_game": _f(game.get("sd")), "games": _int(fit.get("games")), "officials": _int(fit.get("officials")),
                "games_unknown_crew": _int(fit.get("excluded_games_unknown_crew")),
                "s_official_vb": _f((fit.get("vb_cross_check") or {}).get("official_sd")),
                "official_at_lower_bound": bool(official.get("at_lower_bound")),
                "game_at_lower_bound": bool(game.get("at_lower_bound")),
                "share": _f(fit.get("official_share_of_between_game_variance")),
                "share_note": str(fit["share_note"]) if fit.get("share_note") else None}

    def referees(self) -> dict:
        variance, pbp, first = [], [], None
        for season in self.d.test:
            J = self.step_or_note("referees", season, "analysis_J")
            if J is None:
                continue
            if first is None:
                first = J
                train = J.get("training_out_of_fold") or {}
                if train.get("available"):
                    variance.append(self._variance_row(train, "Training seasons", "out-of-fold offsets"))
                else:
                    self.note("referees", season, "J(i) on the training seasons not available: "
                                                  f"{train.get('reason') or 'no fit reported'}")
            test = J.get("test") or {}
            if test.get("available"):
                variance.append(self._variance_row(test, season, "test season"))
            else:
                self.note("referees", season, f"J(i) on {season} not available: {test.get('reason') or 'no fit reported'}")
            s = J.get("pbp_crew_sensitivity") or {}
            pbp.append({"season": season, "withheld": _withheld(s)} if _withheld(s) else
                       {"season": season, "delta_logloss": _f(s.get("estimate")), "ci95": _ci(s.get("interval_95"))})
        train = (first or {}).get("training_out_of_fold") or {}

        def officials(rows):
            return [{"name": f"Official {r.get('official_id')}", "conditional_mode": _f(r.get("effect_mode")),
                     "conditional_sd": _f(r.get("effect_sd")), "games": _int(r.get("games"))} for r in rows or []]
        return {"variance": variance, "officials_fit": "training seasons pooled (out-of-fold offsets)",
                "officials_top": officials(train.get("top")), "officials_bottom": officials(train.get("bottom")),
                "pbp_sensitivity": pbp}

    @staticmethod
    def _terms(table, names, *, lo="lower_95", hi="upper_95", se=None) -> list:
        out = []
        for r in table or []:
            if r.get("term") in names:
                t = {"term": r["term"], "estimate": _f(r.get("coef")), "ci95": _ci([r.get(lo), r.get(hi)])}
                if se:
                    t["se_cluster"] = _f(r.get(se))
                out.append(t)
        return out

    def crowd(self) -> dict:
        got = {s: self.step_or_note("crowd", s, "analysis_K") for s in self.d.test}
        first_season = next((s for s in self.d.test if got[s] is not None), None)
        first = got.get(first_season) if first_season else None
        fits = [self._l2m(first.get("l2m_training") or {}, None) if first is not None else
                {"season": None, "missing": "analysis K produced no result in any test season"}]
        home, contrast = [], None
        for season in self.d.test:
            K = got[season]
            if K is None:  # the fit set stays in its declared place, reported as missing with the step's reason
                fits.append({"season": season, "missing": self.reason("crowd", season)
                             or f"analysis K produced no result for {season}"})
                continue
            fits.append(self._l2m(K.get("l2m_scored") or {}, season))
            by = K.get("home_effect_by_season") or {}
            empty = by.get("empty_arena_season")
            for r in by.get("per_season") or []:
                if r.get("season") in [h["season"] for h in home]:
                    continue
                if season != first_season and r.get("season") != season:
                    continue
                dh = r.get("defense_home") or {}
                home.append({"season": r.get("season"),
                             "note": "closed or limited attendance for much of the season" if r.get("season") == empty
                             else None, "estimate": _f(dh.get("coef")), "ci95": _ci([dh.get("lower_95"),
                                                                                     dh.get("upper_95")])})
            if contrast is None:
                term = next((t for t in (by.get("pooled") or {}).get("terms") or []
                             if str(t.get("term")).startswith("defense_home_x_season")), None)
                if term:
                    contrast = {"estimate": _f(term.get("coef")), "ci95": _ci([term.get("lower_95"),
                                                                              term.get("upper_95")])}
        return {"selection_note": "Attendance comes only from Last Two Minute reports, which exist for close finishes. "
                                  "This subset is selected on a close score late in the game and does not represent "
                                  "all possessions.",
                "l2m_fits": fits, "home_by_season": home, "season_contrast": contrast or {"estimate": None, "ci95": None}}

    def _l2m(self, fit: dict, season) -> dict:
        if not fit.get("available"):
            return {"season": season, "missing": str(fit.get("reason") or "no L2M attendance; not fitted")}
        dropped = [{"term": d["term"], "reason": str(d.get("reason"))} for d in fit.get("dropped_terms") or []
                   if d.get("term") in L2M_TERMS]
        return {"season": season, "games": _int(fit.get("games")), "possessions": _int(fit.get("rows")),
                "rows_dropped_missing_context": _int(fit.get("rows_excluded_missing_covariate")),
                "terms": self._terms(fit.get("table"), L2M_TERMS), **({"dropped_terms": dropped} if dropped else {})}

    def history(self) -> dict:
        models = {m: [] for m in HISTORY_MODELS}
        added, first, resamples = [], None, None
        names = {"stage5_comparable": ("foul_differential", "recent_foul"),
                 "lags": ("foul_differential", *(f"lag_{j}" for j in range(1, 11)))}
        for season in self.d.test:
            L = self.step_or_note("history", season, "analysis_L")
            if L is None:
                continue
            fits = [(season, L.get("scored") or {})]
            if first is None:
                first = L
                fits.insert(0, ("Training seasons", L.get("training_out_of_fold") or {}))
            for label, block in fits:
                for m in HISTORY_MODELS:
                    fit = (block.get("models") or {}).get(m) or {}
                    resamples = resamples or _int((fit.get("bootstrap") or {}).get("resamples"))
                    dropped = [{"term": d["term"], "reason": str(d.get("reason"))} for d in fit.get("dropped_terms") or []
                               if d.get("term") in names[m]]
                    models[m].append({"season": label, "rows": _int(block.get("rows")),
                                      "rows_excluded": _int(block.get("rows_excluded_missing_lag_or_covariate")),
                                      "terms": self._terms(fit.get("table"), names[m], lo="bootstrap_lower_95",
                                                           hi="bootstrap_upper_95", se="se"),
                                      **({"dropped_terms": dropped} if dropped else {})})
            h = L.get("history_added") or {}
            added.append({"season": season, "withheld": _withheld(h)} if _withheld(h) else
                         {"season": season, "delta_logloss": _f(h.get("estimate")), "ci95": _ci(h.get("interval_95"))})
        return {"models": [{"model": m, "fits": fits} for m, fits in models.items()], "group_added": added,
                "bootstrap_refits": resamples}

    def learning_curve(self) -> dict:
        points, fits, extrapolation, fractions, seeds = [], [], [], set(), set()
        for season in self.d.test:
            M = self.step_or_note("learning", season, "analysis_M")
            if M is None:
                continue
            by_fraction = {}
            for p in M.get("points") or []:
                by_fraction.setdefault(_f(p.get("fraction")), []).append(p)
            for fraction, ps in sorted(by_fraction.items()):
                fractions.add(fraction)
                seeds.add(len(ps))
                skills = [_f(p.get("skill")) for p in ps]
                points.append({"eval_set": season, "n_possessions": sum(_f(p["n"]) for p in ps) / len(ps),
                               "n_games": round(sum(_int(p["games"]) for p in ps) / len(ps)),
                               "skill_mean": sum(skills) / len(skills), "skill_min": min(skills),
                               "skill_max": max(skills)})
            fit = (M.get("fit") or {}).get("fit") or {}
            boot = (M.get("fit") or {}).get("bootstrap") or {}
            if fit:
                fits.append({"eval_set": season, "a": _f(fit.get("a")), "b": _f(fit.get("b")), "c": _f(fit.get("c")),
                             "n_scale": _f(fit.get("n_scale"))})
                for mult, key in ((2.0, "2x"), (5.0, "5x")):
                    extrapolation.append({"eval_set": season, "multiple": mult,
                                          "skill": _f((fit.get("extrapolation") or {}).get(key)),
                                          "ci95": _ci((boot.get("intervals_95") or {}).get(f"extrapolation_{key}")),
                                          "failed_fits": _int(boot.get("failed"))})
        if len(seeds) > 1:   # reported, never averaged into one count
            self.unavailable.append(f"M: the number of seeds per fraction varies ({sorted(seeds)})")
        return {"fractions": sorted(fractions), "seeds": next(iter(seeds)) if len(seeds) == 1 else None,
                "points": points, "fit": fits,
                "extrapolation": extrapolation,
                "extrapolation_note": "Extrapolated skill at 2× and 5× the full training size is descriptive: it "
                                      "extends the fitted curve beyond the data, and its interval reflects "
                                      "training-subset variability only."}

    def calibration(self) -> dict:
        reliability, rows, threshold = [], [], None
        for season in self.d.test:
            N = self.step_or_note("calibration", season, "analysis_N")
            if N is None:
                continue
            threshold = threshold if threshold is not None else _f(N.get("threshold"))
            bins = ((N.get("all") or {}).get("reliability") or {}).get("equal_count") or []
            reliability.append({"season": season, "bins": [{"mean_pred": _f(b.get("mean_predicted")),
                                                            "observed": _f(b.get("observed_rate")),
                                                            "n": _int(b.get("count"))} for b in bins]})
            for subset, key in (("overall", "all"), ("endgame", "endgame"), ("other", "other")):
                block = N.get(key) or {}
                c = block.get("classification") or {}
                if not block.get("available", True) or not c:
                    self.unavailable.append(f"N: {subset} of {season} not available")
                    continue
                rows.append({"season": season, "subset": subset, "precision": _f(c.get("precision")),
                             "recall": _f(c.get("recall")), "f1": _f(c.get("f1")), "tn": _int(c.get("tn")),
                             "fp": _int(c.get("fp")), "fn": _int(c.get("fn")), "tp": _int(c.get("tp"))})
        return {"bins": 10, "reliability": reliability,
                "classification": {"threshold": threshold,
                                   "threshold_source": "maximizing out-of-fold F1 on the training seasons (5 folds of "
                                                       "whole games; training data only)", "rows": rows}}

    def playoffs(self) -> dict:
        season = self.d.playoffs_alone
        res = self.step_or_note("playoffs", season, "analysis_O")
        if res is None:
            return {}
        bar = res.get("bar_rule_values") or {}
        model, ref = res.get("model") or {}, res.get("reference") or {}
        return {"label": f"{season} playoffs alone, descriptive", "games": _int(res.get("games")),
                "possessions": _int(res.get("rows")), "mcfadden": _f(bar.get("skill") if bar else model.get("mcfadden")),
                "mcfadden_reference": _f(bar.get("reference_skill")), "auc": _f(model.get("roc_auc")),
                "auc_reference": _f(ref.get("roc_auc")), "pr_auc": _f(model.get("pr_auc")),
                "brier_skill": _f(model.get("brier_skill")), "delta_logloss": _f(bar.get("delta_mean_log_loss")),
                "ci95": _ci(bar.get("delta_interval_95"))}

    def replay(self, bar: dict) -> tuple[dict, dict]:
        """The replay section plus the recomputed agreement (fail closed when the receipt's own verdict differs).

        Agreement (spec 10P): *reproduced* when every season was replayed within the criterion and the replay's
        decision equals the runner's; *not reproduced* only when a compared season or a computed decision disagrees;
        *not run* when no season was replayed; *incomplete* when nothing compared disagrees but a season was not
        replayed or no decision was computed (the decision needs both seasons' replays)."""
        main = {r["season"]: r for r in bar["seasons"]}
        seasons, detail = [], {}
        replay_decision = None
        for season in self.d.test:
            receipt = self.v.replays[season]
            if "missing" in receipt:
                seasons.append({"season": season, "withheld": f"replay not run: {receipt['missing']}"})
                detail[season] = {"status": "not run", "reason": receipt["missing"]}
                continue
            summary = (receipt.get("summary") or {}).get(season) or {}
            skill, interval = _f(summary.get("mcfadden")), _ci(summary.get("ci95"))
            if skill is None or interval is None:
                raise IngestError(f"replay:{season}: the receipt has no McFadden skill or interval for {season}")
            seasons.append({"season": season, "mcfadden_replay": skill, "ci_replay": interval})
            m = main[season]
            if m.get("withheld"):
                ok, diffs = False, None
            else:
                diffs = {"mcfadden": skill - m["mcfadden"], "ci_lo": interval[0] - m["delta_logloss_ci95"][0],
                         "ci_hi": interval[1] - m["delta_logloss_ci95"][1]}
                ok = within(diffs["mcfadden"], REPLAY_SKILL_TOL) and within(diffs["ci_lo"], REPLAY_ENDPOINT_TOL) \
                    and within(diffs["ci_hi"], REPLAY_ENDPOINT_TOL)
            own = ((receipt.get("comparison") or {}).get("seasons") or {}).get(season) or {}
            if own.get("ok") is not None and bool(own["ok"]) != ok:
                raise IngestError(f"replay:{season}: the receipt's own agreement verdict ({own['ok']}) differs from the "
                                  f"declared criterion recomputed from the verified numbers ({ok})")
            detail[season] = {"status": "reproduced" if ok else "not reproduced", "differences": diffs,
                              "receipt_agree": (receipt.get("comparison") or {}).get("agree")}
            if receipt.get("decision") is not None:
                replay_decision = receipt["decision"]
        computed = replay_decision is not None
        same = (replay_decision == bar["decision"]) if computed else None
        for season in self.d.test:
            own = ((self.v.replays[season].get("comparison") or {}).get("decision") or {})
            if own.get("compared") and (not computed or bool(own.get("same")) != same):
                raise IngestError(f"replay:{season}: the receipt's decision comparison ({own.get('same')}) differs from "
                                  f"the verified runner decision ({bar['decision']}) against the replay's "
                                  f"({replay_decision})")
        not_run = [s for s, d in detail.items() if d["status"] == "not run"]
        failed = [s for s, d in detail.items() if d["status"] == "not reproduced"]
        if failed or same is False:
            verdict = "not reproduced"
        elif len(not_run) == len(detail) and not computed:
            verdict = "not run"
        elif not_run or not computed:
            verdict = "incomplete"
        else:
            verdict = "reproduced"
        return ({"script": REPLAY_SCRIPT, "script_sha256": self.v.manifest["files"][REPLAY_SCRIPT]["sha256"],
                 "decision_replay": replay_decision if computed else WITHHELD, "decision_computed": computed,
                 "seasons": seasons},
                {"seasons": detail,
                 "decision": {"replay": replay_decision, "runner": bar["decision"], "computed": computed, "same": same},
                 "agreement": verdict, "not_run": not_run,
                 "criterion": {"mcfadden": REPLAY_SKILL_TOL, "interval_endpoint": REPLAY_ENDPOINT_TOL,
                               "float_slack": REPLAY_FLOAT_SLACK}})

    def provenance(self) -> dict:
        man = self.v.manifest
        modules = {name: entry.get("sha256") for name, entry in sorted((man.get("modules") or {}).items())
                   if name.startswith("foul_") or name in ("plan_stage5", "possessions", "reconcile")}
        receipts = []
        for season in self.d.test:
            run = self.v.runs[season]
            receipts.append({"season": season, "receipt_sha256": run.get("receipt_sha256"),
                             "status": self.v.scoring[season]["completed"].get("status"),
                             "scored_at_utc": (run.get("receipt") or {}).get("completed_at_utc")
                             or self.v.scoring[season]["completed"].get("at_utc")})
        cohort = (((man.get("inputs") or {}).get("metadata") or {}).get("files") or {}).get("game_metadata.csv") or {}
        return {"spec_id": SPEC_ID, "spec_version": foul_spec.SPEC_VERSION,
                "spec_sha256": self.v.freeze["spec_sha256"], "freeze_tag": FREEZE_TAG,
                "freeze_commit": self.v.freeze["tag_commit"], "manifest_sha256": self.v.manifest_sha256,
                "feature_table_digest": (man.get("features") or {}).get("features_content_sha256"),
                "cohort_ledger_sha256": cohort.get("sha256"), "modules": modules,
                "environment": dict(man.get("libraries") or {}), "receipts": receipts}

    @staticmethod
    def _secondary(block: dict) -> dict:
        model, ref = block.get("model") or {}, _usable(block.get("reference")) or {}
        pa = _usable(block.get("paired_auc")) or {}
        return {"auc": _f(model.get("roc_auc")), "auc_reference": _f(ref.get("roc_auc")),
                "delta_auc": _f(pa.get("estimate")), "delta_auc_ci95": _ci(pa.get("interval_95")),
                "pr_auc": _f(model.get("pr_auc")), "pr_auc_reference": _f(ref.get("pr_auc")),
                "prevalence": _f(model.get("prevalence")), "brier_skill": _f(model.get("brier_skill")),
                "calibration_slope": _f((model.get("calibration") or {}).get("slope")),
                "calibration_intercept": _f((model.get("calibration") or {}).get("intercept"))}

    def paper_details(self) -> dict:
        """Numbers only the paper uses (log losses, conditions, prevalence, subset values), from the verified results."""
        out = {}
        for season in self.d.test:
            primary = _usable(self.step(season, "primary"))
            sec = _usable(self.step(season, "secondary_metrics")) or {}
            if not primary:
                out[season] = {"withheld": _withheld(self.step(season, "primary")) or "no primary result"}
                continue
            b = primary["bar"]
            subsets = {}
            for name in ("endgame", "other"):
                block = sec.get(name) or {}
                if not block.get("available"):
                    if sec:
                        self.unavailable.append(f"secondary metrics: {name} subset of {season} not available "
                                                f"({_int(block.get('rows'))} rows)")
                    continue
                bv = _usable(block.get("bar_rule_values")) or {}
                subsets[name] = {"possessions": _int((block.get("model") or {}).get("rows")),
                                 "mcfadden": _f(bv.get("skill")), "mcfadden_reference": _f(bv.get("reference_skill")),
                                 "delta_logloss": _f(bv.get("delta_mean_log_loss")),
                                 "delta_logloss_ci95": _ci(bv.get("delta_interval_95")), **self._secondary(block)}
            out[season] = {"ll_model": _f(b.get("ll_model")), "ll_reference": _f(b.get("ll_reference")),
                           "ll_base": _f(b.get("ll_base")), "base_rate": _f(b.get("base_rate")),
                           "delta_interval_99_5": _ci(b.get("delta_interval_99_5")), "p_value": _f(b.get("p_value")),
                           "statistical": bool(b.get("statistical")), "practical": bool(b.get("practical")),
                           "prevalence": _f((sec.get("model") or {}).get("prevalence")),
                           "reference_pr_auc": _f((_usable(sec.get("reference")) or {}).get("pr_auc")),
                           "reference_brier_skill": _f((_usable(sec.get("reference")) or {}).get("brier_skill")),
                           "subsets": subsets}
        return out


def build_results(v: Verified, inputs: Inputs, declared: Declared, *, synthetic: bool = False,
                  feature_groups: dict | None = None) -> dict:
    if feature_groups is None:
        feature_groups = load_feature_groups()
    b = Builder(v, declared, feature_groups)
    bar = b.bar()
    shap, interactions = b.shap()
    replay, replay_detail = b.replay(bar)
    results = {
        "schema": RESULTS_SCHEMA,
        "meta": {"sample": synthetic, "spec_id": SPEC_ID,
                 "notice": ("SAMPLE — NOT RESULTS. Synthetic Stage 5 dry-run outputs, ingested to test the pipeline; "
                            "every number is synthetic.") if synthetic else
                           ("Retrospective held-out evaluation of the frozen foul-predictor-v1 models on the declared "
                            "test seasons; every number was inserted from hash-verified Stage 5 output by "
                            f"{INGEST_VERSION}.")},
        "seasons": {"test": list(declared.test), "other_name": "Training seasons (out-of-fold)",
                    "coverage_notes": {s: n for s, n in declared.coverage.items() if s in declared.test}},
        "bar": bar, "model": b.model(), "models": b.models(), "where": b.where(), "ablation": b.ablation(),
        "add_one": b.add_one(), "permutation": b.permutation(), "shap": shap, "interactions": interactions,
        "pdp": b.pdp(shap.get(WITHHELD, {})), "foul_types": b.foul_types(), "players": b.players(shap.get(WITHHELD, {})),
        "referees": b.referees(), "crowd": b.crowd(), "history": b.history(), "learning_curve": b.learning_curve(),
        "calibration": b.calibration(), "playoffs_descriptive": b.playoffs(), "replay": replay,
        "provenance": b.provenance(),
    }
    if not results["playoffs_descriptive"]:
        del results["playoffs_descriptive"]
    primary_details = b.paper_details()
    whole, by_season, every = b.withheld_meta()
    if whole:
        results["meta"]["withheld_sections"] = whole
    if by_season:
        results["meta"]["withheld_seasons"] = by_season
    predictions = {}
    for season in declared.test:
        run = v.runs[season]
        info = (run.get("results") or {}).get("_predictions")
        if info:
            has_reference = "p_reference" in (info.get("columns") or {})
            row = next(r for r in bar["seasons"] if r["season"] == season)
            predictions[season] = {"file": PREDICTIONS, "sha256": info.get("sha256"),
                                   "content_sha256": info.get("content_sha256"), "rows": _int(info.get("rows")),
                                   "games": _int(info.get("games")), "model_column": "p_main",
                                   "reference_column": "p_reference" if has_reference else None,
                                   **({} if has_reference else {"reference_withheld": row.get("withheld") or
                                       "the runner wrote no p_reference column (the frozen reference fit was withheld)"})}
    results["bundle"] = {
        "version": BUNDLE_VERSION, "ingest": INGEST_VERSION, "kind": "synthetic-dry-run" if synthetic else "study",
        "ingest_script_sha256": sha256_bytes(Path(__file__).read_bytes()),
        "declared": {"test": list(declared.test), "training": list(declared.training), "tuning": declared.tuning},
        "freeze": dict(v.freeze), "ledger_sha256": v.ledger_sha256, "decision_sha256": v.decision_sha256,
        **({"anchor": dict(v.anchor)} if v.anchor is not None else {}),
        "decision": {"category": bar["decision"], "label": (v.decision.get("decision") or {}).get("label"),
                     "recomputed": bar["decision"], "decided_at_utc": v.decision.get("decided_at_utc")},
        "scoring": {s: {"attempt_id": v.scoring[s]["completed"].get("attempt_id"),
                        "status": v.scoring[s]["completed"].get("status"),
                        "failed_steps": v.scoring[s]["completed"].get("failed_steps") or [],
                        "steps": v.runs[s].get("status") or {},
                        "errors": v.runs[s].get("errors") or {},
                        "started_at_utc": v.scoring[s]["started"].get("at_utc"),
                        "completed_at_utc": v.scoring[s]["completed"].get("at_utc")} for s in declared.test},
        "primary": primary_details, "replay": replay_detail, "predictions": predictions, "withheld": every,
        "games": ([{k: g[k] for k in ("game_id", "season", "date", "home", "away", "game_type")} for g in v.metadata]
                  if v.metadata is not None else None),
        "unavailable": b.unavailable, "checks": list(v.checks), "inputs": inputs.records,
    }
    if synthetic:
        results = relabel(results, declared)
    scan = [s for _, s in walk_strings(results) if BANNED.search(s)]
    if scan:
        raise IngestError(f"banned wording in the results: {scan[0][:80]!r}")
    return results


def load_feature_groups() -> dict:
    """``foul_features.FEATURE_GROUPS`` (feature -> group for D's table), from this checkout's source."""
    src = str(REPO / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from whistle_research import foul_features
    return {g: tuple(cols) for g, cols in foul_features.FEATURE_GROUPS.items()}


def walk_strings(obj, path="$"):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, val in obj.items():
            yield f"{path}.{k}", str(k)
            yield from walk_strings(val, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            yield from walk_strings(val, f"{path}[{i}]")


def relabel(obj, declared: Declared):
    """Synthetic dry runs: replace every season label, so no synthetic number sits beside a real season label."""
    mapping = {declared.test[0]: "Test A", declared.test[1]: "Test B",
               **{s: f"Training season {i + 1}" for i, s in enumerate(declared.training)}}

    def sub(text: str) -> str:
        def one(m):
            if m.group(1) not in mapping:
                raise IngestError(f"--synthetic: no relabelling for season label {m.group(1)}")
            return mapping[m.group(1)]
        return SEASON_LABEL.sub(one, text)

    def walk(o):
        if isinstance(o, str):
            return sub(o)
        if isinstance(o, dict):
            return {sub(k): walk(val) for k, val in o.items()}
        if isinstance(o, list):
            return [walk(val) for val in o]
        return o
    out = walk(obj)
    if any(SEASON_LABEL.search(s) for _, s in walk_strings(out)):
        raise IngestError("--synthetic: a season label survived relabelling")
    return out


# ----------------------------------------------------------------------------- bundle I/O

def write_bundle(results: dict, output: Path) -> Path:
    output = Path(output)
    if output.exists():
        raise IngestError(f"{output} already exists; a bundle is never overwritten")
    data = canonical_json(results)
    output.mkdir(parents=True)
    with (output / RESULTS_FILE).open("xb") as stream:
        stream.write(data)
    with (output / SUMS_FILE).open("x", encoding="utf-8") as stream:
        stream.write(f"{sha256_bytes(data)}  {RESULTS_FILE}\n")
    return output


def verify_bundle(directory: Path) -> tuple[bytes, dict]:
    """``SHA256SUMS`` must list exactly ``results.json`` with its sha256; returns (bytes, results)."""
    directory = Path(directory)
    sums = directory / SUMS_FILE
    if not sums.is_file():
        raise IngestError(f"bundle: {SUMS_FILE} is missing")
    lines = [line for line in sums.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) != 1 or not re.fullmatch(r"[0-9a-f]{64}  " + re.escape(RESULTS_FILE), lines[0]):
        raise IngestError(f"bundle: {SUMS_FILE} must list exactly {RESULTS_FILE}")
    if sorted(p.name for p in directory.iterdir()) != sorted([RESULTS_FILE, SUMS_FILE]):
        raise IngestError(f"bundle: the directory must hold only {RESULTS_FILE} and {SUMS_FILE}")
    data = (directory / RESULTS_FILE).read_bytes()
    if sha256_bytes(data) != lines[0][:64]:
        raise IngestError(f"bundle: {RESULTS_FILE} does not match {SUMS_FILE}")
    results = strict_json(data, RESULTS_FILE)
    if results.get("schema") != RESULTS_SCHEMA or (results.get("bundle") or {}).get("version") != BUNDLE_VERSION:
        raise IngestError(f"bundle: not a {RESULTS_SCHEMA} / {BUNDLE_VERSION} bundle")
    return data, results


# ----------------------------------------------------------------------------- paper tables

BLOCK = re.compile(r"<!-- BEGIN GENERATED: ([a-z0-9_]+) \(ingest_results\.py render-paper\) -->\n(.*?)"
                   r"<!-- END GENERATED: \1 -->", re.S)
PLACEHOLDER = "[PLACEHOLDER]"
MINUS = "−"


def fx(x, d=4) -> str:
    if x is None:
        return "—"
    s = f"{x:.{d}f}"
    if float(s) == 0:
        s = s.lstrip("+-")
    return s.replace("-", MINUS)


def fcontrast(x, d=5, *, sign=False) -> str:
    """Keep the direction of a difference or interval endpoint even when it would round to zero."""
    if x is None or x == 0:
        return fx(x, d)
    prefix = "+" if sign and x > 0 else ""
    for digits in range(d, 16):
        s = fx(x, digits)
        if float(s.replace(MINUS, "-")) != 0:
            return prefix + s
    return prefix + repr(x).replace("-", MINUS)


def fci(c, d=5) -> str:
    return "—" if not c else f"[{fcontrast(c[0], d)}, {fcontrast(c[1], d)}]"


def fint(n) -> str:
    return "—" if n is None else f"{int(n):,}"


def fp(x) -> str:
    """A p-value: four decimals, and "< 0.0001" below that (never a rounded zero)."""
    if x is None:
        return "—"
    return "< 0.0001" if x < 0.0001 else f"{x:.4f}"


def yesno(flag) -> str:
    return "—" if flag is None else ("yes" if flag else "no")


def md_table(head, rows) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


CATEGORY_TEXT = {"useful": "useful", "real_but_below_bar": "real but below the bar", "unsupported": "unsupported",
                 "inconclusive": "inconclusive", WITHHELD: "withheld"}


def fedge(x, d, edge, *, below) -> str:
    """A bar quantity printed with enough decimals that it reads on the same side of its threshold as its value:
    ``below`` is the statistical condition (upper interval end < edge), otherwise the practical one (skill >= edge)."""
    if x is None:
        return "—"
    side = x < edge if below else x >= edge
    for digits in range(d, 13):
        s = fx(x, digits)
        shown = float(s.replace(MINUS, "-"))
        if (shown < edge if below else shown >= edge) == side:
            return s
    return repr(x).replace("-", MINUS)


def fci_bar(c, d=5) -> str:
    """The bar's 95% interval; its upper end is printed on the right side of 0."""
    return fci(c, d)


# Paper block -> the section key of meta.withheld_* / bundle.withheld (the results artifact's section ids).
BLOCK_SECTIONS = {"secondary_metrics": "bar", "calibration": "calibration", "groups": "groups", "shap": "attribution",
                  "families": "models", "where": "where", "foul_types": "types", "players": "players",
                  "referees": "referees", "crowd": "crowd", "history": "history", "learning_curve": "learning",
                  "playoffs": "playoffs"}
# Blocks that carry the full coverage note; the others carry its first sentence and a pointer.
FULL_COVERAGE_BLOCKS = ("primary_result", "playoffs")
SOURCE = re.compile(r"from results bundle `([^`]+)` \(`results\.json` sha256 `([0-9a-f]{64})`")


def coverage_first_sentence(note: str) -> str:
    return note.split(". ", 1)[0].rstrip(".") + "."


def paper_blocks(results: dict | None, declared: Declared | None = None, source: dict | None = None) -> dict:
    """Markdown for every generated block; placeholders (no number) when ``results`` is None. ``source`` names the
    bundle ({"path", "sha256"}) the blocks were rendered from; ``render-paper --check`` re-renders from it."""
    declared = declared or default_declared()
    test = list(results["seasons"]["test"]) if results else list(declared.test)
    P = PLACEHOLDER
    R = results or {}
    B = R.get("bundle") or {}
    held = B.get("withheld") or {}
    held_sections, held_seasons = held.get("sections") or {}, held.get("seasons") or {}
    coverage = (dict(R["seasons"].get("coverage_notes") or {}) if results else
                {s: n for s, n in declared.coverage.items() if s in declared.test})
    if results is None:
        note = (f"{P} Generated from the verified Stage 5 results bundle by "
                "`research/foul_predictors_2026_12_11/stage6/ingest_results.py render-paper`. No test-season result "
                "exists yet: the freeze and the one-time Stage 5 scoring have not happened.")
    else:
        where_from = (f"from results bundle `{source['path']}` (`results.json` sha256 `{source['sha256']}`; "
                      if source else "from a results bundle (")
        note = (f"Generated by `ingest_results.py render-paper` {where_from}bundle {B['version']}, "
                f"{len(B['inputs'])} hash-verified inputs).")
    blocks = {}

    def per(rows, season):
        return next((r for r in rows if r.get("season") == season), {})

    def missing(section, season):
        reason = (held_seasons.get(section) or {}).get(season)
        return f"withheld: {reason}" if reason else "withheld" if section in held_sections else "—"

    def held_notes(section):
        """Every recorded reason for the block's section, so nothing is dropped silently."""
        if not results:
            return []
        if section in held_sections:
            return [f"**Withheld.** {held_sections[section]}"]
        return [f"**Withheld or failed, {s}.** {r[:1].upper()}{r[1:]}" for s, r in (held_seasons.get(section) or {}).items()]

    def coverage_notes(block):
        full = block in FULL_COVERAGE_BLOCKS
        return [f"**{s} coverage.** {n if full else coverage_first_sentence(n) + ' Full note: Table 12 and Section 3.1.'}"
                for s, n in coverage.items() if s in test]

    def assemble(block, parts, section=None):
        blocks[block] = "\n\n".join([note, *parts, *coverage_notes(block), *(held_notes(section) if section else [])])

    # Primary result (6.3)
    head12 = ["Season", "Games", "Possessions", "McFadden (main)", "McFadden (reference)", "Δ log loss [95%]",
              "Log loss (main)", "Statistical", "Practical"]
    if results:
        rows = []
        for r in R["bar"]["seasons"]:
            d = B["primary"].get(r["season"], {})
            if r.get("withheld"):
                rows.append([r["season"], *["—"] * 7, f"withheld: {r['withheld']}"])
                continue
            c = conditions(r["mcfadden"], r["delta_logloss_ci95"])
            rows.append([r["season"], fint(r["games"]), fint(r["possessions"]),
                         fedge(r["mcfadden"], 4, BAR_SKILL, below=False), fx(r["mcfadden_reference"]),
                         f"{fcontrast(r['delta_logloss'], 5)} {fci_bar(r['delta_logloss_ci95'])}",
                         fx(d.get("ll_model"), 5), yesno(c["statistical"]), yesno(c["practical"])])
        decision = (f"**Decision category (approved bar, both test seasons): "
                    f"{CATEGORY_TEXT[R['bar']['decision']]}.** Training base rate "
                    f"{fx(R['bar']['base_rate_training'], 4)}.")
    else:
        rows = [[s, P, P, P, P, P, P, P, P] for s in test]
        decision = f"**Decision category (approved bar, both test seasons): {P}.**"
    assemble("primary_result", ["**Table 12. Primary result by test season.** McFadden skill against the pooled "
                                "training base rate; Δ = mean[log loss(main) − log loss(reference)] with its 95% "
                                "whole-game bootstrap interval. A value next to a bar threshold is printed with enough "
                                "decimals to show its side.", md_table(head12, rows), decision])

    # Secondary metrics (6.4)
    head = ["Season", "ROC AUC (main / ref.)", "ΔAUC [95%]", "DeLong p", "PR AUC (main / ref.)",
            "PR AUC baseline (prevalence)", "Brier skill", "Calibration slope", "Calibration intercept"]
    sub_head = ["Season", "Subset", "Possessions", "McFadden (main)", "McFadden (reference)", "Δ log loss [95%]"]
    sub_head2 = ["Season", "Subset", "ROC AUC (main / ref.)", "ΔAUC [95%]", "PR AUC (main)",
                 "PR AUC baseline (prevalence)", "Brier skill", "Calibration slope", "Calibration intercept"]
    if results:
        rows, sub_rows, sub_rows2 = [], [], []
        for r in R["bar"]["seasons"]:
            s = r["season"]
            d = B["primary"].get(s, {})
            if r.get("withheld"):
                rows.append([s, f"withheld: {r['withheld']}", *["—"] * 7])
                sub_rows.append([s, "—", f"withheld: {r['withheld']}", *["—"] * 3])
                sub_rows2.append([s, "—", f"withheld: {r['withheld']}", *["—"] * 6])
                continue
            if (held_seasons.get("bar") or {}).get(s):
                rows.append([s, missing("bar", s), *["—"] * 7])
            else:
                rows.append([s, f"{fx(r['auc'], 3)} / {fx(r['auc_reference'], 3)}",
                             f"{fcontrast(r['delta_auc'], 4)} {fci(r['delta_auc_ci95'], 4)}", fp(r["delong_p"]),
                             f"{fx(r['pr_auc'], 3)} / {fx(d.get('reference_pr_auc'), 3)}", fx(d.get("prevalence"), 3),
                             fx(r["brier_skill"], 4), fx(r["calibration_slope"], 3), fx(r["calibration_intercept"], 3)])
            subsets = d.get("subsets") or {}
            for name in ("endgame", "other"):
                sub = subsets.get(name)
                if sub is None:
                    gone = missing("bar", s) if (held_seasons.get("bar") or {}).get(s) else "not available"
                    sub_rows.append([s, name, gone, *["—"] * 3])
                    sub_rows2.append([s, name, gone, *["—"] * 6])
                    continue
                sub_rows.append([s, name, fint(sub["possessions"]), fx(sub["mcfadden"]), fx(sub["mcfadden_reference"]),
                                 f"{fcontrast(sub['delta_logloss'], 5)} {fci(sub['delta_logloss_ci95'])}"])
                sub_rows2.append([s, name, f"{fx(sub.get('auc'), 3)} / {fx(sub.get('auc_reference'), 3)}",
                                  f"{fcontrast(sub.get('delta_auc'), 4)} {fci(sub.get('delta_auc_ci95'), 4)}",
                                  fx(sub.get("pr_auc"), 3), fx(sub.get("prevalence"), 3), fx(sub.get("brier_skill"), 4),
                                  fx(sub.get("calibration_slope"), 3), fx(sub.get("calibration_intercept"), 3)])
    else:
        rows = [[s, *[P] * 8] for s in test]
        sub_rows = [[s, name, *[P] * 4] for s in test for name in ("endgame", "other")]
        sub_rows2 = [[s, name, *[P] * 7] for s in test for name in ("endgame", "other")]
    assemble("secondary_metrics", [
        "**Table 13. Secondary metrics (reported, not pass/fail).** ΔAUC uses the primary draw matrix; DeLong is "
        "a sensitivity check only. PR AUC is read against its baseline, the season's prevalence (the share of "
        "possessions with a recorded defensive foul).", md_table(head, rows),
        "**Table 13b. End game (last 3 minutes of the fourth quarter and of every overtime) and the rest of the game: "
        "bar-rule values.** Skill against the pooled training base rate; subset intervals use their own streams.",
        md_table(sub_head, sub_rows),
        "**Table 13c. End game and the rest of the game: secondary metrics.** As Table 13, within each subset "
        "(the DeLong sensitivity check is computed for whole seasons only).", md_table(sub_head2, sub_rows2)], "bar")

    # Calibration and classification (N)
    if results:
        cal = R["calibration"]
        rows = [[r["season"], r["subset"], fx(r["precision"], 3), fx(r["recall"], 3), fx(r["f1"], 3),
                 f"{fint(r['tn'])} / {fint(r['fp'])} / {fint(r['fn'])} / {fint(r['tp'])}"]
                for r in cal["classification"]["rows"]]
        rows += [[s, "—", missing("calibration", s), "—", "—", "—"] for s in test
                 if not any(r["season"] == s for r in cal["classification"]["rows"])]
        thr = f"Threshold t = {fx(cal['classification']['threshold'], 4)} ({cal['classification']['threshold_source']})."
    else:
        rows = [[s, sub, P, P, P, P] for s in test for sub in ("overall", "endgame", "other")]
        thr = f"Threshold t = {P} (maximizing out-of-fold F1 on the training seasons)."
    assemble("calibration", ["**Table 14. Classification report at the training-only threshold (analysis N).**", thr,
                             md_table(["Season", "Subset", "Precision", "Recall", "F1", "TN / FP / FN / TP"], rows)],
             "calibration")

    # A, B and C
    if results:
        rows = []
        for r in R["ablation"]["rows"]:
            cells = [f"`{r['group']}`"]
            for s in test:
                p = per(r["per_season"], s)
                cells.append(f"{fcontrast(p.get('delta_logloss'), 5, sign=True)} {fci(p.get('ci95'))} "
                             f"{fci(p.get('ci995'))} p_Holm {fp(p.get('p_holm'))}" if p else missing("groups", s))
            rows.append(cells)
        rows_b = [[f"`{r['group']}`", *[(f"{fcontrast(p.get('delta_logloss'), 5, sign=True)} {fci(p.get('ci95'))}"
                                         if (p := per(r["per_season"], s)) else missing("groups", s)) for s in test]]
                  for r in R["add_one"]["rows"]]
        rows_c = [[f"`{r['group']}`", *[(f"{fx(p.get('mean'), 5)} (SD {fx(p.get('sd'), 5)})"
                                         if (p := per(r["per_season"], s)) else missing("groups", s)) for s in test]]
                  for r in R["permutation"]["rows"]]
        repeats = R["permutation"].get("repeats")
    else:
        rows = [[f"`{g}`", *[P] * len(test)] for g in MAIN_GROUPS]
        rows_b = [[f"`{g}`", *[P] * len(test)] for g in ADDED_GROUPS]
        rows_c = [[f"`{g}`", *[P] * len(test)] for g in MAIN_GROUPS]
        repeats = foul_spec.PERMUTATION_REPEATS
    assemble("groups", [
        "**Table 15. Drop-group refit ablation (A).** mean[log loss(without group) − log loss(full)] (positive: the "
        "group adds held-out information), 95% and 99.5% intervals, Holm-adjusted p within each season.",
        md_table(["Group", *test], rows),
        "**Table 16. Context plus one group (B).** mean[log loss(context + group) − log loss(context)] (negative: the "
        "group adds information on its own), 95% intervals.", md_table(["Group", *test], rows_b),
        "**Table 16b. Grouped permutation importance (C, descriptive).** Mean log-loss increase over "
        + (f"{fint(repeats)} repeats." if repeats is not None else "the declared repeats (no C result)."),
        md_table(["Group", *test], rows_c)], "groups")

    # D (SHAP) and interactions
    def sample_text(block, declared_rows):
        if not results:
            return f"a sample of min({declared_rows:,}, season rows) possessions"
        sizes = (block or {}).get("sample_rows") or {}
        common = (block or {}).get("sample_size")
        if common is not None:
            return f"a sample of {fint(common)} possessions per season"
        return "per-season samples: " + ", ".join(f"{s} {fint(n)}" for s, n in sizes.items()) if sizes else \
            "no sample (withheld)"
    shap_out = (R.get("shap") or {}).get(WITHHELD) or {}
    int_out = (R.get("interactions") or {}).get(WITHHELD) or {}
    pdp_out = (R.get("pdp") or {}).get(WITHHELD) or {}
    if results:
        rows = [[f"`{f['feature']}`", f"`{f.get('group') or '—'}`",
                 *[("withheld" if s in shap_out else fx(per(f["per_season"], s).get("mean_abs"), 4)) for s in test]]
                for f in R["shap"]["features"]]
        prow = [[" × ".join(f"`{x}`" for x in p["pair"]), "declared" if p["declared"] else "top 5",
                 *[("withheld" if s in int_out else fx(per(p["per_season"], s).get("mean_abs"), 5)) for s in test]]
                for p in R["interactions"]["pairs"]]
        rows = rows or [["—", "—", *[("withheld" if s in shap_out else "—") for s in test]]]
        prow = prow or [["—", "—", *[("withheld" if s in int_out else "—") for s in test]]]
        # Step-level reasons of D and E reach the shap, interactions and pdp maps (Builder.shap and Builder.pdp).
        attribution_notes = ([] if "attribution" in held_sections else
                             [f"**SHAP values withheld, {s}.** {r}" for s, r in shap_out.items()]
                             + [f"**SHAP interaction values withheld, {s}.** {r}" for s, r in int_out.items()]
                             + [f"**Partial dependence (E) withheld, {s}.** {r}" for s, r in pdp_out.items()])
    else:
        rows = [[P, P, *[P] * len(test)]]
        prow = [[" × ".join(f"`{x}`" for x in pr), "declared", *[P] * len(test)] for pr in DECLARED_PAIRS]
        attribution_notes = []
    shap_sample = sample_text(R.get("shap"), foul_spec.SHAP_SAMPLE_ROWS)
    int_sample = sample_text(R.get("interactions"), foul_spec.SHAP_INTERACTION_ROWS)
    assemble("shap", [
        f"**Table 17a. Mean |SHAP| on the raw log-odds (D)**, the top features of each test season ({shap_sample}).",
        md_table(["Feature", "Group", *test], rows),
        f"**Table 17b. SHAP interactions (D)**: mean |Φ_jk + Φ_kj| on {int_sample}, the five named pairs and the top 5 "
        "other pairs per season.", md_table(["Pair", "Kind", *test], prow), *attribution_notes],
        "attribution" if "attribution" in held_sections else None)

    # F
    names = {"reference": "Reference (context logistic)", "main": "Main model (raw)",
             "logistic_all_features": "Logistic, all features", "best_hgb": "Best HGB", "best_lightgbm": "Best LightGBM",
             "seq_only_gru": "GRU, sequence only", "seq_only_transformer": "Transformer, sequence only",
             "nn_features": "Network, features only", "nn_fused_gru": "Fused GRU", "nn_fused_transformer":
             "Fused Transformer"}
    if results:
        rows = []
        for r in R["models"]["rows"]:
            cells = [names.get(r["id"], r["id"])]
            for s in test:
                p = per(r["per_season"], s)
                if not p or p.get("withheld"):
                    cells.append(f"withheld: {p['withheld']}" if p else missing("models", s))
                    continue
                dl = (f"; Δ {fcontrast(p.get('delta_logloss'), 5, sign=True)} {fci(p.get('delta_logloss_ci95'))}"
                      if p.get("delta_logloss") is not None else "")
                cells.append(f"{fx(p.get('mcfadden'))} (AUC {fx(p.get('auc'), 3)}){dl}")
            rows.append(cells)
        prows = []
        for p in R["models"]["paired"]:
            cells = [f"{names[p['model']]} − {names[p['versus']]}"]
            for s in test:
                q = per(p["per_season"], s)
                cells.append(missing("models", s) if not q else f"withheld: {q['withheld']}" if q.get("withheld")
                             else f"{fcontrast(q.get('delta_logloss'), 5, sign=True)} {fci(q.get('ci95'))}")
            prows.append(cells)
    else:
        rows = [[n, *[P] * len(test)] for n in names.values()]
        prows = [[f"{names[a]} − {names[b]}", *[P] * len(test)] for a, b in PAIRED]
    assemble("families", [
        "**Table 18. Model families on identical rows (F).** McFadden skill (ROC AUC) and Δ = mean[log loss(model) − "
        "log loss(reference)] (negative: the model predicts better) with 95% intervals; raw probabilities. "
        "Descriptive: the decision comes only from the main model.",
        md_table(["Model", *test], rows),
        "**Table 18b. Declared paired comparisons (F).** mean[log loss(first) − log loss(second)] (negative: the "
        "first-named model predicts better), 95% intervals.", md_table(["Comparison", *test], prows)], "models")

    # G
    if results:
        rows = []
        for g in R["where"]["groups"]:
            for r in g["rows"]:
                rows.append([g["title"], f"`{r['subset']}`", r["season"], r["source"], fx(r["mcfadden_train_base"]),
                             fx(r.get("mcfadden_subset_base")), fx(r.get("mcfadden_reference")), fx(r.get("auc"), 3),
                             f"{fcontrast(r.get('delta_logloss'), 5, sign=True)} {fci(r.get('delta_logloss_ci95'))}",
                             fint(r.get("possessions"))])
        seen = {r["season"] for g in R["where"]["groups"] for r in g["rows"]}
        rows += [["—", "—", s, "test season", missing("where", s), *["—"] * 5] for s in test if s not in seen]
    else:
        rows = [[P, P, s, "test season", *[P] * 6] for s in test]
    assemble("where", [
        "**Table 19. Where predictability lives (G).** Main-model skill against the pooled training base rate and "
        "against the training base rate of the same subset, the reference's skill, AUC and Δ = mean[log loss(main) − "
        "log loss(reference)] (negative: the main model predicts better). Training rows are out-of-fold.",
        md_table(["Group", "Subset", "Season", "Source", "McFadden (training base)", "McFadden (training subset base)",
                  "Reference", "AUC", "Δ vs reference [95%]", "Possessions"], rows)], "where")

    # H
    if results:
        rows = []
        for r in R["foul_types"]["rows"]:
            for s in test:
                p = per(r["per_season"], s)
                if not p:
                    rows.append([r["label"], s, missing("types", s), "—", "—", "—"])
                    continue
                top = (", ".join(f"`{t}`" for t in p.get("top_features") or []) if "top_features" in p
                       else f"withheld: {p.get('top_features_withheld')}")
                rows.append([r["label"], s, fx(p.get("mcfadden")), fx(p.get("auc"), 3), fx(p.get("base_rate"), 4), top])
    else:
        rows = [[TYPE_LABELS[t], s, P, P, P, P] for t in ("y_shooting", "y_nonshooting") for s in test]
    assemble("foul_types", ["**Table 20. Foul types (H).** Skill against each target's pooled training base rate; top 10 "
                            "features by mean |SHAP|.",
                            md_table(["Target", "Season", "McFadden", "ROC AUC", "Training base rate", "Top features"],
                                     rows)], "types")

    # I
    if results:
        pl = R["players"]
        rows = []
        for g in pl["groups"]:
            for which in ("top", "bottom"):
                for r in g[which][:5]:
                    rows.append([g["label"], which, r["name"], fx(r["effect"], 4), fci(r["ci95"], 4),
                                 fint(r["possessions"])])
        rep = [[g["label"], r["season"], fx(r["pearson"], 3), fx(r["spearman"], 3), fint(r["n_players"])]
               for g in pl["groups"] for r in g["replication"]]
        rep += [[g["label"], s, missing("players", s), "—", "—"] for g in pl["groups"] for s in test
                if not any(r["season"] == s for r in g["replication"])]
        lam = f"Training λ = {fx(pl.get('lambda'), 0)}; players with ≥ {fint(pl.get('min_possessions'))} training " \
              f"on-court possessions; {fint(pl.get('bootstrap_refits'))} game-bootstrap refits. Top and bottom 5 of " \
              "the 20 per side reported in the results artifact."
    else:
        rows = [[side, which, P, P, P, P] for side in ("Defenders", "Offensive players") for which in ("top", "bottom")]
        rep = [[side, s, P, P, P] for side in ("Defenders", "Offensive players") for s in test]
        lam = f"Training λ = {P}."
    assemble("players", ["**Table 21. Player on-court effects (I(i)), training seasons out of fold.** Logit-scale "
                         "effects with 95% bootstrap intervals.", lam,
                         md_table(["Side", "Rank", "Player", "Effect", "95% interval", "Possessions"], rows),
                         "**Table 21b. Test-season replication (I(i)).**",
                         md_table(["Side", "Season", "Pearson", "Spearman", "Players"], rep)], "players")

    # J
    share_notes = []
    if results:
        J = R["referees"]
        rows = []
        for r in J["variance"]:
            so, sg = r.get("s_official"), r.get("s_game")
            share = r.get("share")
            if share is None and so is not None and sg is not None and (so or sg):
                share = 3 * so ** 2 / (3 * so ** 2 + sg ** 2)
            bound = [name for name, flag in (("s_o", r.get("official_at_lower_bound")),
                                             ("s_g", r.get("game_at_lower_bound"))) if flag]
            share_txt = f"not identified ({' and '.join(bound)} at the lower bound)" if bound else fx(share, 3)
            if r.get("share_note") and r["share_note"] not in share_notes:
                share_notes.append(r["share_note"])
            hi = r["s_official_ci95"][1] if r.get("s_official_ci95") else None
            ci_txt = "—" if not r.get("s_official_ci95") else \
                f"[{fcontrast(r['s_official_ci95'][0], 4)}, {fcontrast(hi, 4) if hi is not None else 'unbounded'}]"
            rows.append([r["sample"], r["source"], fx(so, 4) + (" (bound)" if r.get("official_at_lower_bound") else ""),
                         ci_txt, fx(sg, 4) + (" (bound)" if r.get("game_at_lower_bound") else ""), share_txt,
                         fint(r.get("games")), fint(r.get("officials")), fint(r.get("games_unknown_crew"))])
        rows += [[s, "test season", missing("referees", s), *["—"] * 6] for s in test
                 if not any(r["sample"] == s for r in J["variance"])]
        pbp = [[p["season"], f"withheld: {p['withheld']}" if p.get("withheld") else
                f"{fcontrast(p.get('delta_logloss'), 5, sign=True)} {fci(p.get('ci95'))}"] for p in J["pbp_sensitivity"]]
        pbp += [[s, missing("referees", s)] for s in test if not any(p["season"] == s for p in J["pbp_sensitivity"])]
    else:
        rows = [["Training seasons", "out-of-fold offsets", *[P] * 7], *[[s, "test season", *[P] * 7] for s in test]]
        pbp = [[s, P] for s in test]
    assemble("referees", [
        "**Table 22. Officials' variance component (J(i)).** Laplace maximum likelihood; s_o with its 95% "
        "profile-likelihood interval, s_g, and the officials' share of between-game variance 3s_o²/(3s_o² + s_g²) "
        "(point estimate). \"(bound)\" marks a standard deviation at its lower bound (1e-4); the share is then not "
        "identified and is not printed.",
        md_table(["Fit set", "Offsets", "s_o", "s_o 95%", "s_g", "Officials' share", "Games", "Officials",
                  "Unknown-crew games"], rows),
        *[f"Runner's note on the share: \"{n}\"." for n in share_notes],
        "**Table 22b. Play-by-play crews everywhere (J(iv)).** mean[log loss(main refit with play-by-play crews) − "
        "log loss(main)] (negative: the play-by-play crews predict better), 95% interval, primary draw matrix.",
        md_table(["Season", "Δ log loss [95%]"], pbp)], "referees")

    # K
    if results:
        K = R["crowd"]
        rows = []
        for f in K["l2m_fits"]:
            label = f["season"] or "Training seasons (pooled)"
            if f.get("missing"):
                rows.append([label, "—", "—", f"missing: {f['missing']}"])
                continue
            for t in f["terms"]:
                rows.append([label, fint(f.get("games")), f"`{t['term']}`", f"{fx(t['estimate'], 4)} {fci(t['ci95'], 4)}"])
        home = [[h["season"], h.get("note") or "", f"{fx(h['estimate'], 4)} {fci(h['ci95'], 4)}"]
                for h in K["home_by_season"]]
        home += [[s, missing("crowd", s), "—"] for s in test if not any(h["season"] == s for h in K["home_by_season"])]
        sc = K.get("season_contrast") or {}
        contrast = f"Contrast `defense_home` × 1{{first training season}}: {fx(sc.get('estimate'), 4)} {fci(sc.get('ci95'), 4)}."
    else:
        rows = [["Training seasons (pooled)", P, f"`{t}`", P] for t in L2M_TERMS] + \
               [[test[0], P, f"`{t}`", P] for t in L2M_TERMS] + [[test[-1], "—", "—", "missing: no L2M attendance"]]
        home = [[P, "", P]]
        contrast = f"Contrast `defense_home` × 1{{2020-21}}: {P}."
    assemble("crowd", ["**Table 23. Crowd, L2M attendance subset (K).** Logit coefficients, cluster-robust 95% "
                       "intervals; a selected subset of close finishes.",
                       md_table(["Fit set", "Games", "Term", "Estimate [95%]"], rows),
                       "**Table 23b. Home (defense) effect by season, all games (K).**",
                       md_table(["Season", "Note", "defense_home [95%]"], home), contrast], "crowd")

    # L
    if results:
        rows = []
        for m in R["history"]["models"]:
            for f in m["fits"]:
                for t in f["terms"]:
                    rows.append([m["model"], f["season"], fint(f.get("rows")), f"`{t['term']}`",
                                 f"{fx(t['estimate'], 4)} {fci(t['ci95'], 4)}", fx(t.get("se_cluster"), 4)])
            rows += [[m["model"], s, missing("history", s), "—", "—", "—"] for s in test
                     if not any(f["season"] == s for f in m["fits"])]
        added = [[a["season"], f"withheld: {a['withheld']}" if a.get("withheld") else
                  f"{fcontrast(a.get('delta_logloss'), 5, sign=True)} {fci(a.get('ci95'))}"] for a in R["history"]["group_added"]]
        added += [[s, missing("history", s)] for s in test if not any(a["season"] == s for a in R["history"]["group_added"])]
        refits = R["history"].get("bootstrap_refits")
    else:
        rows = [[m, s, P, P, P, P] for m in HISTORY_MODELS for s in ("Training seasons", *test)]
        added = [[s, P] for s in test]
        refits = foul_spec.HISTORY_BOOTSTRAP
    refits_text = f"{fint(refits)} game-cluster bootstrap refits" if refits is not None else \
        "game-cluster bootstrap refits"
    assemble("history", [f"**Table 24. Evening out and history (L).** Offset logistic regressions; 95% intervals from "
                         f"{refits_text} and game-clustered SEs.",
                         md_table(["Model", "Fit set", "Rows", "Term", "Estimate [95%]", "Clustered SE"], rows),
                         "**Table 24b. `history_lags` added to the main model (L).** mean[log loss(main + "
                         "`history_lags`) − log loss(main)] (negative: the history group predicts better), 95% "
                         "interval, primary draw matrix.", md_table(["Season", "Δ log loss [95%]"], added)], "history")

    # M
    if results:
        lc = R["learning_curve"]
        rows = [[p["eval_set"], fint(round(p["n_possessions"])), fx(p["skill_mean"]),
                 f"[{fx(p['skill_min'])}, {fx(p['skill_max'])}]"] for p in lc["points"]]
        rows += [[s, missing("learning", s), "—", "—"] for s in test if not any(p["eval_set"] == s for p in lc["points"])]
        ext = [[e["eval_set"], f"{e['multiple']:g}×", fx(e["skill"]), fci(e["ci95"], 4), fint(e.get("failed_fits"))]
               for e in lc["extrapolation"]]
        ext += [[s, "—", missing("learning", s), "—", "—"] for s in test
                if not any(e["eval_set"] == s for e in lc["extrapolation"])]
        seeds = lc.get("seeds")
    else:
        rows = [[s, P, P, P] for s in test]
        ext = [[s, f"{m}×", P, P, P] for s in test for m in (2, 5)]
        seeds = foul_spec.LC_SEEDS
    seeds_text = f"{fint(seeds)} seeds" if seeds is not None else "the fitted seeds (their number varies)"
    assemble("learning_curve", [f"**Table 25. Learning curve (M, descriptive).** Mean skill over {seeds_text} per "
                                "fraction of training games (range over seeds).",
                                md_table(["Evaluated on", "Training possessions", "Mean skill", "Seed range"], rows),
                                "**Table 25b. Extrapolated skill (descriptive).**",
                                md_table(["Evaluated on", "Size", "Skill", "95% (seed resampling)", "Failed fits"], ext)],
             "learning")

    # O
    if results and R.get("playoffs_descriptive"):
        po = R["playoffs_descriptive"]
        rows = [[po["label"], fint(po["games"]), fint(po["possessions"]), fx(po["mcfadden"]),
                 fx(po["mcfadden_reference"]), f"{fcontrast(po['delta_logloss'], 5, sign=True)} {fci(po['ci95'])}",
                 fx(po["auc"], 3), fx(po["pr_auc"], 3)]]
    else:
        rows = [[f"{test[-1]} playoffs alone", *([P] * 7 if not results else
                                                   [missing("playoffs", test[-1]), *["—"] * 6])]]
    assemble("playoffs", [f"**Table 26. The {test[-1]} playoffs alone (O, descriptive; not a bar test).**",
                          md_table(["Set", "Games", "Possessions", "McFadden (main)", "McFadden (reference)",
                                    "Δ log loss [95%]", "ROC AUC", "PR AUC"], rows)], "playoffs")

    # P
    replay_notes = []
    if results:
        rp = R["replay"]
        detail = B["replay"]
        rows = []
        for r in rp["seasons"]:
            main = per(R["bar"]["seasons"], r["season"])
            st = detail["seasons"][r["season"]]["status"]
            if r.get("withheld"):
                rows.append([r["season"], fx(main.get("mcfadden")), r["withheld"], "—", "—", st])
                continue
            rows.append([r["season"], fx(main.get("mcfadden")), fx(r["mcfadden_replay"]),
                         fci(main.get("delta_logloss_ci95")), fci(r["ci_replay"]), st])
        computed = detail["decision"].get("computed", True)
        replayed = (CATEGORY_TEXT.get(rp["decision_replay"], rp["decision_replay"]) if computed else
                    "not computed (the replay's decision needs both seasons' replays)")
        verdict = (f"Decision: runner {CATEGORY_TEXT[R['bar']['decision']]}, replay {replayed}. **Agreement: "
                   f"{detail['agreement']}.**")
        not_run = detail.get("not_run") or [s for s, d in detail["seasons"].items() if d["status"] == "not run"]
        if not_run:
            replay_notes.append("**Replay not run** for " + ", ".join(
                f"{s} ({detail['seasons'][s]['reason']})" for s in not_run) + ": the declared one replay per test "
                "season (spec §10P) is not met for "
                + ("that season" if len(not_run) == 1 else "those seasons")
                + ". A season that was not replayed is neither agreement nor disagreement.")
    else:
        rows = [[s, P, P, P, P, P] for s in test]
        verdict = f"Decision: runner {P}, replay {P}. **Agreement: {P}.**"
    assemble("replay", ["**Table 27. Independent replay (P).** Declared criterion: same decision, |Δ McFadden| ≤ "
                        "0.002 per season, interval endpoints within 0.0005. Agreement is *reproduced* (every season "
                        "within the criterion and the same decision), *not reproduced* (a compared season or the "
                        "decision differs), *incomplete* (nothing compared differs, but a season was not replayed or "
                        "no replay decision was computed) or *not run*.",
                        md_table(["Season", "McFadden (runner)", "McFadden (replay)", "Interval (runner)",
                                  "Interval (replay)", "Status"], rows), verdict, *replay_notes])

    # Provenance
    if results:
        pv = R["provenance"]
        anchor = B.get("anchor") or {}
        rows = [["Specification", f"study `{pv['spec_id']}`, version `{pv.get('spec_version') or '—'}`, spec_sha256 "
                                  f"`{pv['spec_sha256']}`"],
                ["Freeze", f"tag `{pv['freeze_tag']}` at `{pv['freeze_commit']}`; manifest sha256 `{pv['manifest_sha256']}`"],
                ["Feature-table digest", f"`{pv['feature_table_digest']}`"],
                *[[f"Receipt {r['season']}", (f"`{r['receipt_sha256']}` ({r['scored_at_utc']})" if r["receipt_sha256"]
                                              else f"none: scoring {r.get('status')} ({r['scored_at_utc']})")]
                  for r in pv["receipts"]],
                ["Results ledger", f"sha256 `{B['ledger_sha256']}`"
                 + (f", committed at `{anchor['ledger_commit']}`" if anchor.get("ledger_commit") else "")],
                ["Decision record", f"sha256 `{B['decision_sha256']}`"]]
    else:
        rows = [["Specification", f"study `{SPEC_ID}`, version {P}, spec_sha256 {P}"], ["Freeze", f"tag `{FREEZE_TAG}` {P}"],
                ["Feature-table digest", P], *[[f"Receipt {s}", P] for s in test], ["Results ledger", P],
                ["Decision record", P]]
    blocks["provenance"] = "\n\n".join([note, "**Table 28. Provenance of the results.**",
                                        md_table(["Item", "Value"], rows)])
    return {name: text.rstrip() + "\n" for name, text in blocks.items()}


def render_paper(text: str, blocks: dict) -> str:
    found = BLOCK.findall(text)
    names = [n for n, _ in found]
    if len(names) != len(set(names)):
        raise IngestError("the paper has a generated block twice")
    if set(names) != set(blocks):
        raise IngestError(f"the paper's generated blocks {sorted(names)} differ from the renderer's {sorted(blocks)}")
    return BLOCK.sub(lambda m: (f"<!-- BEGIN GENERATED: {m.group(1)} (ingest_results.py render-paper) -->\n"
                                f"{blocks[m.group(1)]}<!-- END GENERATED: {m.group(1)} -->"), text)


def paper_source(text: str) -> dict | None:
    """The bundle the paper's generated blocks name ({"path", "sha256"}), or None when they hold placeholders."""
    found = {m for _, body in BLOCK.findall(text) for m in SOURCE.findall(body)}
    if len(found) > 1:
        raise IngestError("the paper's generated blocks name more than one results bundle")
    if not found:
        return None
    path, sha = found.pop()
    return {"path": path, "sha256": sha}


def named_bundle(text: str, root: Path = REPO) -> tuple:
    """(source, results) of the bundle the paper names, or (None, None) while its blocks hold placeholders. The bundle
    must exist under ``root``, verify, have the named ``results.json`` sha256 and not be a sample."""
    source = paper_source(text)
    if source is None:
        return None, None
    directory = (Path(root) / source["path"]).resolve()
    if Path(source["path"]).is_absolute() or not directory.is_relative_to(Path(root).resolve()):
        raise IngestError(f"the paper names a bundle outside the repository: {source['path']}")
    data, results = verify_bundle(directory)
    if sha256_bytes(data) != source["sha256"]:
        raise IngestError(f"the bundle {source['path']} has another results.json sha256 than the paper names")
    if results["meta"]["sample"]:
        raise IngestError("the paper names a sample (synthetic) bundle")
    return source, results


def expected_paper(text: str, root: Path = REPO) -> str:
    """The paper as ``render-paper`` would write it from its own committed state: placeholders when no block names a
    bundle, otherwise every block rendered from the bundle the paper names (``named_bundle``). This function does not
    check the git anchor (the offline tests call it); the ``render-paper --check`` command does, unless
    ``--skip-anchor`` gives a reason."""
    source, results = named_bundle(text, root)
    return render_paper(text, paper_blocks(results, source=source))


def check_anchor(results, repo, skip_reason) -> str:
    """The git anchor of a study bundle, re-checked by ``verify`` and ``render-paper --check``; an explicit, printed
    ``--skip-anchor`` reason (for example a CI clone without the freeze tag) is the only opt-out."""
    if not results or (results.get("bundle") or {}).get("kind") != "study":
        return "git anchor: not applicable (no study bundle)"
    if skip_reason is not None:
        if not skip_reason.strip():
            raise IngestError("--skip-anchor needs a reason")
        return f"git anchor: NOT CHECKED (--skip-anchor: {skip_reason.strip()})"
    try:
        ANCHOR.check_study_bundle(results, repo)
    except ANCHOR.AnchorError as exc:
        raise IngestError(f"git anchor: {exc}") from exc
    return "git anchor: ok"


def bundle_source(directory: Path, data: bytes, *, in_repo: bool) -> dict:
    """How the paper names a bundle: its repository-relative path (required for --in-place, so the bundle is committed
    with the paper) and its results.json sha256."""
    directory = Path(directory).resolve()
    try:
        rel = directory.relative_to(REPO.resolve()).as_posix()
    except ValueError:
        if in_repo:
            raise IngestError("render-paper --in-place needs the bundle inside this repository (it is committed with "
                              "the paper, which names its path)") from None
        rel = directory.name
    return {"path": rel, "sha256": sha256_bytes(data)}


# ----------------------------------------------------------------------------- CLI

def _pairs(items, flag) -> dict:
    out = {}
    for item in items or []:
        season, sep, value = item.partition("=")
        if not sep or not season or not value:
            raise IngestError(f"{flag} takes SEASON=VALUE, got {item!r}")
        if season in out:
            raise IngestError(f"{flag} names {season} twice")
        out[season] = value
    return out


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("ingest", help="verify the Stage 5 outputs and write one results bundle")
    p.add_argument("--ledger", required=True, type=Path)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--season", action="append", required=True, help="SEASON=<runner output directory>")
    p.add_argument("--decision", required=True, type=Path, help="the foul_runner --decide output directory")
    p.add_argument("--replay", action="append", default=[], help="SEASON=<replay output directory>")
    p.add_argument("--replay-missing", action="append", default=[], help="SEASON=<reason the replay did not run>")
    p.add_argument("--metadata", type=Path, help="Stage 1 game_metadata.csv (explorer game list)")
    p.add_argument("--synthetic", action="store_true", help="synthetic dry-run layout: relabel seasons, mark sample")
    p.add_argument("--output", required=True, type=Path, help="new bundle directory")
    p.add_argument("--repo", type=Path, default=REPO, help="git checkout holding the freeze tag and origin/main")
    p.add_argument("--ledger-ref", default=ANCHOR.MAIN_REF,
                   help="commit whose committed results ledger must equal --ledger (default: origin/main)")
    v = sub.add_parser("verify", help="check a bundle's SHA256SUMS, schema and (study bundle) git anchor")
    v.add_argument("bundle", type=Path)
    v.add_argument("--repo", type=Path, default=REPO, help="git checkout for the study bundle's git anchor")
    v.add_argument("--skip-anchor", metavar="REASON", help="do not check the git anchor (printed with the reason)")
    r = sub.add_parser("render-paper", help="fill the paper's generated blocks")
    r.add_argument("--bundle", type=Path, help="results bundle (omit for placeholders, or with --check for the bundle "
                                               "the paper names)")
    r.add_argument("--paper", type=Path, default=PAPER)
    r.add_argument("--repo", type=Path, default=REPO, help="git checkout for the study bundle's git anchor")
    mode = r.add_mutually_exclusive_group(required=True)
    mode.add_argument("--in-place", action="store_true")
    mode.add_argument("--output", type=Path)
    mode.add_argument("--check", action="store_true", help="exit 1 if the paper's blocks are not current")
    r.add_argument("--skip-anchor", metavar="REASON", help="with --check and no --bundle: do not check the named "
                                                           "bundle's git anchor (printed with the reason)")
    args = parser.parse_args(argv)
    try:
        if args.command == "ingest":
            verified, inputs = verify_inputs(
                ledger=args.ledger, manifest=args.manifest, seasons={k: Path(x) for k, x in
                                                                     _pairs(args.season, "--season").items()},
                decision=args.decision, replays={k: Path(x) for k, x in _pairs(args.replay, "--replay").items()},
                replay_missing=_pairs(args.replay_missing, "--replay-missing"), metadata=args.metadata,
                synthetic=args.synthetic, repo=args.repo, ledger_ref=args.ledger_ref)
            declared = default_declared()
            results = build_results(verified, inputs, declared, synthetic=args.synthetic)
            out = write_bundle(results, args.output)
            print(f"wrote {out}: decision {results['bar']['decision']}, {len(inputs.records)} verified inputs, "
                  f"replay {results['bundle']['replay']['agreement']}")
            return 0
        if args.command == "verify":
            _, results = verify_bundle(args.bundle)
            anchor = check_anchor(results, args.repo, args.skip_anchor)
            print(f"ok: {RESULTS_FILE} matches {SUMS_FILE}; decision {results['bar']['decision']}; "
                  f"{'sample' if results['meta']['sample'] else 'study'} bundle; {anchor}")
            return 0
        if args.skip_anchor is not None and not (args.check and args.bundle is None):
            raise IngestError("--skip-anchor applies only to render-paper --check without --bundle")
        text = args.paper.read_text(encoding="utf-8")
        if args.check and args.bundle is None:   # the paper's own state: placeholders, or the bundle it names
            source, results = named_bundle(text)
            print(check_anchor(results, args.repo, args.skip_anchor))
            rendered = render_paper(text, paper_blocks(results, source=source))
        else:
            results, source = None, None
            if args.bundle is not None:
                data, results = verify_bundle(args.bundle)
                if results["meta"]["sample"] and (args.in_place or args.check or (
                        args.output and Path(args.output).resolve() == PAPER.resolve())):
                    raise IngestError("a sample (synthetic) bundle is never written into the paper; use --output with "
                                      "a scratch path")
                try:
                    ANCHOR.check_study_bundle(results, args.repo)
                except ANCHOR.AnchorError as exc:
                    raise IngestError(f"git anchor: {exc}") from exc
                source = bundle_source(args.bundle, data, in_repo=args.in_place or args.check)
            rendered = render_paper(text, paper_blocks(results, source=source))
        if args.check:
            if rendered != text:
                print(f"{args.paper} generated blocks are not current; run render-paper", file=sys.stderr)
                return 1
            print(f"ok: {args.paper} generated blocks are current")
            return 0
        target = args.paper if args.in_place else args.output
        if not args.in_place and Path(target).exists():
            raise IngestError(f"{target} exists; render to a new path or use --in-place")
        Path(target).write_text(rendered, encoding="utf-8")
        print(f"wrote {target} ({'results' if results else 'placeholders'})")
        return 0
    except IngestError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
