"""Export the foul-probability explorer payload (`foul-predictor-explorer-v2`).

Two sources, one validation and lock path:

* ``--synthetic``: a seeded synthetic generator. It reads no file and no NBA outcome; its season label is ``Sample``
  (never a real season), its games carry no date, the page labels it "Development sample — not results" and it
  never carries a bar decision.
* ``--results-bundle B --predictions SEASON=P ...``: the verified Stage 5 results bundle written by
  ``research/foul_predictors_2026_12_11/stage6/ingest_results.py`` (``SHA256SUMS`` must cover exactly ``results.json``)
  and, for the per-possession probabilities, each test season's runner ``predictions.pkl`` (``p_main``, ``p_reference``),
  whose sha256 must equal the one the bundle records. Every number comes from these files; the runner's predictions
  carry no period, clock or recorded outcome, so those timeline fields are missing ("Not available"). A season whose
  scoring left no predictions (an aborted run) is exported without games; its bar row carries the withheld reason. A
  season without ``p_reference`` (a withheld reference fit) shows no reference line. A study bundle must carry its git
  anchor, which is re-checked in ``--repo`` (``research/foul_predictors_2026_12_11/stage6/freeze_anchor.py``). A sample
  bundle (a synthetic dry run) exports as a synthetic sample: its first test-season slot only, labelled ``Sample``, no
  bar.
* ``--summary S --possessions P``: study outputs. ``S`` is a JSON object with ``study``, optional ``bar``, ``models``,
  ``importance``, ``calibration`` and ``games`` (the game index) in exactly the output schema; unknown keys are
  refused at every level. ``P`` is a CSV with ``game_id, season, possession_number, period, clock, p_model,
  p_reference, foul``.

``foul_guard`` is installed before any input is read (when importable). Before anything is written, every season
label found anywhere in the inputs (any key or string matching YYYY-YY) must be in ``--allow-season`` (default
2021-22) and must pass the outcome lock: ``whistle_research.foul_lock.summarize_guard`` when that module is importable
from this checkout, otherwise protected seasons (2022-23 to 2025-26) are always refused. A bar is accepted only for a
retrospective held-out evaluation over exactly 2024-25 and 2025-26, or a prospective evaluation of 2026-27
(``research/foul_predictors_2026_12_11/stage6/bar_contract.json``); a season whose comparison is withheld carries its
reason and no comparison numbers, and makes the decision ``withheld``. The output directory must not exist; files are
opened exclusively and JSON is written with ``allow_nan=False``. See docs/EXPLORER_PREDICTOR.md.
"""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import importlib
import importlib.util
import io
import json
import math
from pathlib import Path
import platform
import random
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
PAGE_DIR = ROOT / "predictor"
PAGE_FILES = ("index.html", "app.js", "styles.css")
SCHEMA = "foul-predictor-explorer-v2"
GAME_SCHEMA = "foul-predictor-game-v1"
GENERATOR = "synthetic-foul-predictor-sample-v2"
CONTRACT_PATH = ROOT / "research" / "foul_predictors_2026_12_11" / "stage6" / "bar_contract.json"
CONTRACT = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
SAMPLE_SEASON = "Sample"
SPEC_ID = "foul-predictor-v1"
DEFAULT_ALLOW = ("2021-22",)
PROTECTED_FALLBACK = ("2022-23", "2023-24", "2024-25", "2025-26")
STATUSES = {"synthetic": ("development-sample",),
            "study": ("development-seasons", "retrospective-held-out-evaluation", "prospective-evaluation")}
BAR_STATUSES = ("retrospective-held-out-evaluation", "prospective-evaluation")
KEYS = {
    "summary": ("study", "bar", "models", "importance", "calibration", "games"),
    "study": ("spec_id", "spec_sha256", "freeze_tag", "status"),
    "bar": ("threshold_mcfadden", "seasons", "decision"),
    "bar_row": tuple(CONTRACT["bar_row_fields"]),
    "model": ("name", "season", "skill", "auc", "pr_auc", "brier_skill", "rows"),
    "importance": ("group", "season", "delta", "lo95", "hi95", "lo995", "hi995"),
    "calibration": ("season", "bin", "mean_pred", "observed", "n"),
    "game": ("game_id", "season", "date", "home", "away", "possessions"),
}
POSSESSION_COLUMNS = ("game_id", "season", "possession_number", "period", "clock", "p_model", "p_reference", "foul")
GROUPS = tuple(CONTRACT["main_groups"])   # foul_spec.MAIN_GROUPS (bar_contract.json)
WITHHELD = CONTRACT["withheld_state"]
SEASON = re.compile(r"\d{4}-\d{2}")
SEASON_LABEL = re.compile(r"(?<![\d-])\d{4}-\d{2}(?![\d-])")  # a season label anywhere in a string (not a date)
GAME_ID = re.compile(r"\d{10}")
SHA = re.compile(r"[0-9a-f]{64}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
BUNDLE_VERSION = "foul-results-bundle-v1"     # ingest_results.py
BUNDLE_RESULTS = "results.json"
BUNDLE_SUMS = "SHA256SUMS"
BUNDLE_GENERATOR = "synthetic Stage 5 dry-run results bundle"
_AUTO = object()


class ExportRefused(RuntimeError):
    """The export would break the data contract or the outcome lock; nothing was written."""


# --- validation (mirrors predictor/app.js validate) ---------------------------------------------------------------

def _fail(detail):
    raise ExportRefused(f"invalid predictor data: {detail}")


def _missing(value):
    return value is None


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _number(value, where, low=-math.inf, high=math.inf):
    if not _missing(value) and (not _finite(value) or value < low or value > high):
        _fail(where)


def _count(value, where, required=False):
    if _missing(value):
        if required:
            _fail(where)
    elif not isinstance(value, int) or isinstance(value, bool) or value < 0:
        _fail(where)


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        _fail(where)


def _interval(lo, hi, where, low=-math.inf):
    _number(lo, where, low)
    _number(hi, where, low)
    if _missing(lo) != _missing(hi) or (not _missing(lo) and lo > hi):
        _fail(where)


def _season(value, seasons, where):
    if not isinstance(value, str) or value not in seasons:
        _fail(where)


def _walk(value, path="summary"):
    """(path, key) for every key and (path, string) for every string value, depth first."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield f"{path}.{key}", str(key)
            yield from _walk(child, f"{path}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from _walk(child, f"{path}[{i}]")
    elif isinstance(value, str):
        yield path, value


def _keys(value, allowed, where):
    extra = sorted(set(value) - set(allowed))
    if extra:
        _fail(f"{where}: unknown keys {extra}")


def bar_seasons(status):
    return [CONTRACT["prospective_season"]] if status == "prospective-evaluation" else list(CONTRACT["test_seasons"])


def _withheld(row):
    """The reason of a season row whose comparison is withheld, else None."""
    reason = row.get("withheld") if isinstance(row, dict) else None
    return reason if isinstance(reason, str) and reason.strip() else None


def bar_decision(bar, status="retrospective-held-out-evaluation"):
    """foul_spec.decision_category / prospective_state; any withheld season gives ``withheld`` (not a category)."""
    rows = bar.get("seasons") or []
    if status not in BAR_STATUSES or [r.get("season") if isinstance(r, dict) else None for r in rows] \
            != bar_seasons(status):
        return None
    if any(_withheld(r) for r in rows):
        return WITHHELD
    if any(not _finite(r.get("mcfadden")) or not isinstance(r.get("delta_logloss_ci95"), list)
           or len(r["delta_logloss_ci95"]) != 2 or not all(_finite(v) for v in r["delta_logloss_ci95"]) for r in rows):
        return None
    statistical = [r["delta_logloss_ci95"][1] < 0 for r in rows]
    practical = [r["mcfadden"] >= bar["threshold_mcfadden"] for r in rows]
    if status == "prospective-evaluation":
        return ("prospectively_confirmed" if practical[0] else "statistical_only") if statistical[0] else "not_confirmed"
    if all(statistical):
        return "useful" if all(practical) else "real_but_below_bar"
    if not any(statistical):
        return "unsupported"
    return "inconclusive"


def validate_summary(summary, seasons, data_kind):
    """Validate the content sections against ``seasons`` (the seasons the lock check covered)."""
    _keys(summary, KEYS["summary"], "summary")
    study = summary.get("study")
    if not isinstance(study, dict):
        _fail("study")
    _keys(study, KEYS["study"], "study")
    _text(study.get("spec_id"), "study.spec_id")
    if study.get("status") not in STATUSES[data_kind]:
        _fail("study.status")
    sha = study.get("spec_sha256")
    if (sha is None and data_kind != "synthetic") or (sha is not None and not (isinstance(sha, str) and SHA.fullmatch(sha))):
        _fail("study.spec_sha256")
    if study.get("freeze_tag") is not None:
        _text(study["freeze_tag"], "study.freeze_tag")
    bar = summary.get("bar")
    if bar is not None:
        if data_kind == "synthetic":
            _fail("bar: a synthetic sample never carries a bar decision")
        status = study["status"]
        if status not in BAR_STATUSES:
            _fail("bar: only a retrospective held-out or prospective evaluation carries a bar decision")
        if not isinstance(bar, dict) or bar.get("threshold_mcfadden") != CONTRACT["threshold_mcfadden"] \
                or not isinstance(bar.get("seasons"), list):
            _fail("bar")
        _keys(bar, KEYS["bar"], "bar")
        expected = bar_seasons(status)
        if [r.get("season") if isinstance(r, dict) else None for r in bar["seasons"]] != expected:
            _fail(f"bar.seasons must be exactly {expected}, in order")
        for i, row in enumerate(bar["seasons"]):
            at = f"bar.seasons[{i}]"
            _keys(row, KEYS["bar_row"], at)
            _season(row.get("season"), seasons, f"{at}.season")
            if row.get("withheld") is not None:
                _text(row["withheld"], f"{at}.withheld: a withheld comparison needs its reason")
                given = [key for key in CONTRACT["withheld_row_excludes"] if row.get(key) is not None]
                if given:
                    _fail(f"{at}: a withheld comparison carries no comparison numbers {given}")
            _number(row.get("mcfadden"), f"{at}.mcfadden", high=1)
            _number(row.get("delta_logloss"), f"{at}.delta_logloss")
            if row.get("delta_logloss_ci95") is not None:
                if not isinstance(row["delta_logloss_ci95"], list) or len(row["delta_logloss_ci95"]) != 2:
                    _fail(f"{at}.delta_logloss_ci95")
                _interval(*row["delta_logloss_ci95"], f"{at}.delta_logloss_ci95")
        allowed = (CONTRACT["prospective_states"] if status == "prospective-evaluation"
                   else [*CONTRACT["decisions"], WITHHELD])
        decision = bar.get("decision")
        if decision is not None and (decision not in allowed or decision != bar_decision(bar, status)):
            _fail("bar.decision does not follow from the per-season values")
    for i, m in enumerate(_list(summary, "models")):
        at = f"models[{i}]"
        _keys(m, KEYS["model"], at)
        _text(m.get("name"), f"{at}.name")
        _season(m.get("season"), seasons, f"{at}.season")
        _number(m.get("skill"), f"{at}.skill", high=1)
        _number(m.get("auc"), f"{at}.auc", 0, 1)
        _number(m.get("pr_auc"), f"{at}.pr_auc", 0, 1)
        _number(m.get("brier_skill"), f"{at}.brier_skill", high=1)
        _count(m.get("rows"), f"{at}.rows")
    for i, r in enumerate(_list(summary, "importance")):
        at = f"importance[{i}]"
        _keys(r, KEYS["importance"], at)
        if r.get("group") not in GROUPS:
            _fail(f"{at}.group: not one of the eleven main feature groups")
        _season(r.get("season"), seasons, f"{at}.season")
        _number(r.get("delta"), f"{at}.delta")
        _interval(r.get("lo95"), r.get("hi95"), f"{at}.95")
        _interval(r.get("lo995"), r.get("hi995"), f"{at}.99.5")
        if _finite(r.get("lo95")) and _finite(r.get("lo995")) and (r["lo995"] > r["lo95"] or r["hi995"] < r["hi95"]):
            _fail(f"{at}: the 99.5% interval must contain the 95% interval")
    for i, r in enumerate(_list(summary, "calibration")):
        at = f"calibration[{i}]"
        _keys(r, KEYS["calibration"], at)
        _season(r.get("season"), seasons, f"{at}.season")
        _count(r.get("bin"), f"{at}.bin", required=True)
        _number(r.get("mean_pred"), f"{at}.mean_pred", 0, 1)
        _number(r.get("observed"), f"{at}.observed", 0, 1)
        _count(r.get("n"), f"{at}.n", required=True)
    ids = set()
    for i, g in enumerate(_list(summary, "games")):
        at = f"games[{i}]"
        _keys(g, KEYS["game"], at)
        game_id = g.get("game_id")
        if not isinstance(game_id, str) or not GAME_ID.fullmatch(game_id) or game_id in ids:
            _fail(f"{at}.game_id")
        ids.add(game_id)
        _season(g.get("season"), seasons, f"{at}.season")
        if data_kind == "synthetic" and g.get("date") is not None:
            _fail(f"{at}.date: synthetic games carry no date")
        if g.get("date") is not None and not (isinstance(g["date"], str) and DATE.fullmatch(g["date"])):
            _fail(f"{at}.date")
        _text(g.get("home"), f"{at}.home")
        _text(g.get("away"), f"{at}.away")
        _count(g.get("possessions"), f"{at}.possessions")


def _list(summary, key):
    value = summary.get(key)
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        _fail(key)
    return value


def validate_timeline(timeline):
    rows = timeline.get("possessions")
    if timeline.get("schema_version") != GAME_SCHEMA or not isinstance(rows, list) or not rows:
        _fail(f"game {timeline.get('game_id')}")
    previous, period = 0, 1
    no_periods = all(p.get("period") is None for p in rows)   # runner predictions carry no period
    for i, p in enumerate(rows):
        at = f"game {timeline['game_id']} possessions[{i}]"
        number, this_period = p.get("possession_number"), p.get("period")
        if not isinstance(number, int) or isinstance(number, bool) or number <= previous:
            _fail(at)
        if not no_periods and (not isinstance(this_period, int) or isinstance(this_period, bool) or this_period < period):
            _fail(at)
        previous, period = number, (period if no_periods else this_period)
        _number(p.get("clock"), f"{at}.clock", 0, 720)
        _number(p.get("p_model"), f"{at}.p_model", 0, 1)
        _number(p.get("p_reference"), f"{at}.p_reference", 0, 1)
        if p.get("foul") not in (0, 1, None) or isinstance(p.get("foul"), bool):
            _fail(f"{at}.foul")


def summary_seasons(summary, timelines, data_kind="study"):
    """Every season label in the export: the season fields, plus any YYYY-YY label in any key or string anywhere.

    A label hidden in an extra key or a free-text field is therefore checked by the lock like any other. A synthetic
    sample must use only the ``Sample`` label and may carry no real season label at all.
    """
    fields = set()
    bar = summary.get("bar")
    if isinstance(bar, dict):
        fields.update(r.get("season") for r in bar.get("seasons") or [] if isinstance(r, dict))
    for key in ("models", "importance", "calibration", "games"):
        fields.update(r.get("season") for r in summary.get(key) or [] if isinstance(r, dict))
    fields.update(t.get("season") for t in timelines.values())
    anywhere = {label for _, text in _walk([summary, list(timelines.values())]) for label in SEASON_LABEL.findall(text)}
    if data_kind == "synthetic":
        if fields != {SAMPLE_SEASON} or anywhere:
            _fail(f"a synthetic sample is labelled '{SAMPLE_SEASON}' only; found {sorted(map(str, fields | anywhere))}")
        return [SAMPLE_SEASON]
    if not fields or any(not isinstance(s, str) or not SEASON.fullmatch(s) for s in fields):
        _fail(f"season labels {sorted(map(str, fields))}")
    return sorted(fields | anywhere)


# --- outcome lock ---------------------------------------------------------------------------------------------------

def load_lock_module():
    """``foul_lock`` from this checkout's src, or None when it does not exist here. Other import errors propagate."""
    source = str(ROOT / "src")
    if source not in sys.path:
        sys.path.insert(0, source)
    try:
        return importlib.import_module("whistle_research.foul_lock")
    except ModuleNotFoundError as exc:
        if exc.name in ("whistle_research", "whistle_research.foul_lock"):
            return None
        raise


def check_lock(seasons, allow, lock_module=_AUTO):
    """Refuse unless every season is allowlisted and readable under the outcome lock; return the receipt."""
    seasons = sorted(set(seasons))
    allow = sorted(set(allow))
    if not seasons:
        raise ExportRefused("no seasons declared; refusing")
    outside = [s for s in seasons if s not in allow]
    if outside:
        raise ExportRefused(f"seasons {outside} are not in the allowlist {allow}; refusing")
    module = load_lock_module() if lock_module is _AUTO else lock_module
    if module is None:
        protected = [s for s in seasons if s in PROTECTED_FALLBACK]
        if protected:
            raise ExportRefused(f"whistle_research.foul_lock is not importable, so the lock state of {protected} "
                                "cannot be established; refusing")
        return {"method": "allowlist", "allowlist": allow, "seasons": seasons,
                "note": "foul_lock not importable; protected seasons are always refused"}
    try:
        guard = module.summarize_guard(seasons)
    except Exception as exc:  # OutcomeLocked or any failure keeps the lock
        raise ExportRefused(f"outcome lock refused {seasons}: {exc}") from exc
    state = guard.state if isinstance(getattr(guard, "state", None), dict) else {}
    keep = ("lock_version", "lock_evaluated", "reason", "phase_in_force", "locked_seasons", "repo_head", "checked_at_utc")
    return {"method": "foul_lock", "allowlist": allow, "seasons": seasons,
            **{key: state[key] for key in keep if key in state}}


# --- inputs ---------------------------------------------------------------------------------------------------------

def refuse_forbidden(path):
    """Never read legacy WMI tables, explorer site data or old game lists."""
    resolved = Path(path).resolve()
    name = resolved.name
    try:
        parts = resolved.relative_to(ROOT).parts
    except ValueError:
        parts = ()
    if (parts and parts[0] == "site-data") or (len(parts) == 1 and name.startswith("wmi_")) \
            or re.fullmatch(r"cdnnba_.*_games\.csv", name):
        raise ExportRefused(f"{name} is a forbidden input for this exporter")


def read_input(path, role):
    refuse_forbidden(path)
    path = Path(path)
    data = path.read_bytes()
    return data, {"path": _shown_path(path.resolve()), "sha256": sha256(data).hexdigest(), "bytes": len(data),
                  "role": role}


def _shown_path(resolved):
    """A portable record of an input path: relative to this checkout, else to the git checkout that holds it (for
    example the main checkout's ``output/foul-study/stage5/<season>/predictions.pkl``), else the bare file name."""
    for base in (ROOT, *(parent for parent in resolved.parents if (parent / ".git").exists())):
        try:
            return resolved.relative_to(base).as_posix()
        except ValueError:
            continue
    return resolved.name


def _cell(value, kind, where):
    value = value.strip()
    if value == "":
        return None
    try:
        number = float(value) if kind is float else int(value)
    except ValueError:
        _fail(f"{where} is not a {kind.__name__}")
    if kind is float and not math.isfinite(number):
        _fail(f"{where} is not finite")
    return number


def parse_possessions(data):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    if reader.fieldnames is None or [c for c in POSSESSION_COLUMNS if c not in reader.fieldnames]:
        _fail(f"possessions CSV needs columns {list(POSSESSION_COLUMNS)}")
    timelines = {}
    for line, row in enumerate(reader, start=2):
        where = f"possessions line {line}"
        game_id, season = row["game_id"].strip(), row["season"].strip()
        if not GAME_ID.fullmatch(game_id):
            _fail(f"{where}.game_id")
        timeline = timelines.setdefault(game_id, {"schema_version": GAME_SCHEMA, "game_id": game_id, "season": season,
                                                  "possessions": []})
        if timeline["season"] != season:
            _fail(f"{where}.season differs within game {game_id}")
        timeline["possessions"].append({
            "possession_number": _cell(row["possession_number"], int, f"{where}.possession_number"),
            "period": _cell(row["period"], int, f"{where}.period"),
            "clock": _cell(row["clock"], float, f"{where}.clock"),
            "p_model": _cell(row["p_model"], float, f"{where}.p_model"),
            "p_reference": _cell(row["p_reference"], float, f"{where}.p_reference"),
            "foul": _cell(row["foul"], int, f"{where}.foul"),
        })
    return timelines


# --- synthetic generator ----------------------------------------------------------------------------------------------

def _sigmoid(z):
    return 1.0 / (1.0 + math.exp(-z))


def _logloss(p, y):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -math.log(p) if y else -math.log(1 - p)


def _quantile(ordered, q):
    position = (len(ordered) - 1) * q
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _synthetic_game(rng, index, season):
    base = math.log(0.13 / 0.87)
    crew, schedule, prior = rng.gauss(0, 0.2), rng.gauss(0, 0.05), rng.gauss(0, 0.1)
    periods = 5 if index % 4 == 3 else 4
    rows, contributions, home_margin, number, recent = [], [], 0, 0, []
    for period in range(1, periods + 1):
        length, count = (720, 50) if period <= 4 else (300, 21)
        team_fouls = {"home": 0, "away": 0}
        stint = 0.0
        for k in range(count):
            number += 1
            clock = round(length * (1 - k / count) - rng.uniform(0, 0.6 * length / count), 1)
            offense_home = number % 2 == 1
            defense = "away" if offense_home else "home"
            offense_margin = home_margin if offense_home else -home_margin
            if k % 8 == 0:
                stint = rng.gauss(0, 0.35)
            late = period >= 4 and clock <= 180
            parts = {
                "game_clock_score": 0.15 * (1 - clock / length) - 0.01 * min(abs(offense_margin), 20),
                "endgame_pressure": 2.2 * (1 - clock / 180) if late and 1 <= offense_margin <= 10 else 0.0,
                "team_fouls_bonus": -0.12 if team_fouls[defense] >= 5 else 0.0,
                "possession_start": rng.choice((-0.35, 0.0, 0.0, 0.4)),
                "lineup_player_rates": stint,
                "lineup_profiles": rng.gauss(0, 0.05),
                "player_foul_trouble": -0.15 if rng.random() < 0.1 else 0.0,
                "game_flow": 0.2 * sum(recent[-3:]),
                "referee_crew": crew,
                "team_prior_rates": prior if offense_home else -prior,
                "schedule_setting": schedule,
            }
            z = base + sum(parts.values())
            truth = _sigmoid(z)
            p_model = round(_sigmoid(z + rng.gauss(0, 0.08)), 4)
            p_reference = round(_sigmoid(base + 0.04 + parts["game_clock_score"] + parts["team_fouls_bonus"]
                                         + 0.45 * parts["endgame_pressure"]), 4)
            foul = 1 if rng.random() < truth else 0
            rows.append({"possession_number": number, "period": period, "clock": clock, "p_model": p_model,
                         "p_reference": p_reference, "foul": foul})
            contributions.append(parts)
            recent.append(foul)
            if foul:
                team_fouls[defense] += 1
            weights = (0.53, 0.05, 0.29, 0.13) if offense_margin > 3 else (0.43, 0.05, 0.36, 0.16)  # keeps games close
            points = rng.choices((0, 1, 2, 3), weights=weights)[0] + (foul and rng.random() < 0.5)
            home_margin += points if offense_home else -points
    if index == 1:
        rows[17]["clock"] = None  # a possession whose clock is unknown stays unknown
    return rows, contributions


def _auc(probabilities, outcomes):
    order = sorted(range(len(probabilities)), key=lambda i: probabilities[i])
    ranks, i = [0.0] * len(order), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and probabilities[order[j + 1]] == probabilities[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    positives = sum(outcomes)
    negatives = len(outcomes) - positives
    rank_sum = sum(r for r, y in zip(ranks, outcomes) if y)
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def _average_precision(probabilities, outcomes):
    order = sorted(range(len(probabilities)), key=lambda i: -probabilities[i])
    positives, hits, total, i = sum(outcomes), 0, 0.0, 0
    while i < len(order):  # tied scores enter together, as in scikit-learn
        j = i
        while j + 1 < len(order) and probabilities[order[j + 1]] == probabilities[order[i]]:
            j += 1
        new_hits = sum(outcomes[order[k]] for k in range(i, j + 1))
        hits += new_hits
        total += new_hits / positives * hits / (j + 1)
        i = j + 1
    return total


def _model_metrics(name, season, probabilities, outcomes):
    rate = sum(outcomes) / len(outcomes)
    loss = sum(_logloss(p, y) for p, y in zip(probabilities, outcomes))
    base = sum(_logloss(rate, y) for y in outcomes)
    brier = sum((p - y) ** 2 for p, y in zip(probabilities, outcomes))
    brier_base = sum((rate - y) ** 2 for y in outcomes)
    return {"name": name, "season": season, "skill": 1 - loss / base, "auc": _auc(probabilities, outcomes),
            "pr_auc": _average_precision(probabilities, outcomes), "brier_skill": 1 - brier / brier_base,
            "rows": len(outcomes)}


def synthetic_bundle(seed=20261211, games=8, resamples=2000, season=SAMPLE_SEASON):
    """Seeded synthetic summary and timelines with the study's shapes. Reads nothing; every value is generated.

    The season label is ``Sample`` and games carry no date, so no synthetic number sits beside a real season.
    """
    rng = random.Random(seed)
    summary_games, timelines, per_game = [], {}, []
    for index in range(games):
        rows, parts = _synthetic_game(rng, index, season)
        game_id = f"99{index + 1:08d}"
        timelines[game_id] = {"schema_version": GAME_SCHEMA, "game_id": game_id, "season": season, "possessions": rows}
        summary_games.append({
            "game_id": game_id, "season": season,
            "home": f"Synthetic home {index + 1}", "away": f"Synthetic away {index + 1}", "possessions": len(rows),
        })
        per_game.append((rows, parts))
    rows = [r for game_rows, _ in per_game for r in game_rows]
    outcomes = [r["foul"] for r in rows]
    models = [_model_metrics("Main model", season, [r["p_model"] for r in rows], outcomes),
              _model_metrics("Context reference", season, [r["p_reference"] for r in rows], outcomes)]
    importance = []
    boot = random.Random(seed + 1)
    draws = [[boot.randrange(games) for _ in range(games)] for _ in range(resamples)]
    for group in GROUPS:
        values = [c[group] for _, parts in per_game for c in parts]
        mean_part = sum(values) / len(values)
        totals = []
        for game_rows, parts in per_game:
            total = 0.0
            for r, c in zip(game_rows, parts):
                logit = math.log(r["p_model"] / (1 - r["p_model"]))
                dropped = _sigmoid(logit - c[group] + mean_part)
                total += _logloss(dropped, r["foul"]) - _logloss(r["p_model"], r["foul"])
            totals.append((total, len(game_rows)))
        boot_values = sorted(sum(totals[g][0] for g in draw) / sum(totals[g][1] for g in draw) for draw in draws)
        importance.append({"group": group, "season": season,
                           "delta": sum(t for t, _ in totals) / sum(n for _, n in totals),
                           "lo95": _quantile(boot_values, 0.025), "hi95": _quantile(boot_values, 0.975),
                           "lo995": _quantile(boot_values, 0.0025), "hi995": _quantile(boot_values, 0.9975)})
    ordered = sorted(rows, key=lambda r: (r["p_model"], r["possession_number"]))
    calibration = []
    for b in range(10):
        chunk = ordered[b * len(ordered) // 10:(b + 1) * len(ordered) // 10]
        calibration.append({"season": season, "bin": b + 1, "mean_pred": sum(r["p_model"] for r in chunk) / len(chunk),
                            "observed": sum(r["foul"] for r in chunk) / len(chunk), "n": len(chunk)})
    summary = {
        "study": {"spec_id": SPEC_ID, "spec_sha256": None, "freeze_tag": None, "status": "development-sample"},
        "models": models, "importance": importance, "calibration": calibration, "games": summary_games,
    }
    generator = {"name": GENERATOR, "seed": seed, "games": games,
                 "bootstrap_resamples": resamples, "season_label": season,
                 "note": "Seeded synthetic possessions. No file and no NBA outcome was read. Not results."}
    return summary, timelines, generator


# --- results bundle (ingest_results.py) --------------------------------------------------------------------------------

def _freeze_anchor():
    """``research/foul_predictors_2026_12_11/stage6/freeze_anchor.py`` (shared with the ingest and the artifact)."""
    key = "foul_stage6_freeze_anchor"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, CONTRACT_PATH.parent / "freeze_anchor.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def read_bundle(directory, repo=ROOT):
    """(results, input records) of a verified results bundle; refuses anything but SHA256SUMS + results.json, and a
    study bundle whose git anchor (freeze tag, manifest at the tag, committed ledger) does not verify in ``repo``."""
    directory = Path(directory)
    sums = directory / BUNDLE_SUMS
    if not directory.is_dir() or not sums.is_file():
        raise ExportRefused(f"results bundle: {BUNDLE_SUMS} is missing")
    if sorted(p.name for p in directory.iterdir()) != sorted([BUNDLE_RESULTS, BUNDLE_SUMS]):
        raise ExportRefused(f"results bundle: the directory must hold only {BUNDLE_RESULTS} and {BUNDLE_SUMS}")
    sums_bytes, sums_record = read_input(sums, "results bundle checksums")
    lines = [line for line in sums_bytes.decode("utf-8").splitlines() if line.strip()]
    if len(lines) != 1 or not re.fullmatch(r"[0-9a-f]{64}  " + re.escape(BUNDLE_RESULTS), lines[0]):
        raise ExportRefused(f"results bundle: {BUNDLE_SUMS} must list exactly {BUNDLE_RESULTS}")
    data, record = read_input(directory / BUNDLE_RESULTS, "results bundle")
    if record["sha256"] != lines[0][:64]:
        raise ExportRefused(f"results bundle: {BUNDLE_RESULTS} does not match {BUNDLE_SUMS}")
    try:
        results = json.loads(data.decode("utf-8"), parse_constant=lambda name: _fail(f"results bundle {name}"))
    except json.JSONDecodeError as exc:
        raise ExportRefused(f"results bundle is not JSON: {exc}") from exc
    bundle = results.get("bundle") if isinstance(results, dict) else None
    if not isinstance(bundle, dict) or bundle.get("version") != BUNDLE_VERSION:
        raise ExportRefused(f"results bundle: not a {BUNDLE_VERSION} bundle")
    sample = (results.get("meta") or {}).get("sample")
    if sample is not True and sample is not False or bundle.get("kind") != ("synthetic-dry-run" if sample else "study"):
        raise ExportRefused("results bundle: meta.sample and bundle.kind disagree")
    anchor = _freeze_anchor()
    try:
        anchor.check_study_bundle(results, repo)
    except anchor.AnchorError as exc:
        raise ExportRefused(f"results bundle: git anchor: {exc}") from exc
    return results, [record, sums_record]


def read_predictions(path, season, expected):
    """A runner predictions.pkl, checked against the sha256 the bundle records before it is unpickled."""
    import pandas as pd

    data, record = read_input(path, f"runner predictions ({season})")
    if record["sha256"] != expected.get("sha256"):
        raise ExportRefused(f"predictions for {season}: sha256 {record['sha256'][:12]}… differs from the bundle's "
                            f"record {str(expected.get('sha256'))[:12]}…")
    frame = pd.read_pickle(io.BytesIO(data))
    reference = expected.get("reference_column")   # None: the reference fit was withheld (no p_reference column)
    if reference is None and not (isinstance(expected.get("reference_withheld"), str) and expected["reference_withheld"]):
        raise ExportRefused(f"predictions for {season}: a missing reference column needs its withheld reason")
    columns = ["game_id", "possession_number", expected.get("model_column"), *([reference] if reference else [])]
    if any(c not in frame.columns for c in columns):
        raise ExportRefused(f"predictions for {season}: columns {columns} are required")
    if len(frame) != expected.get("rows") or frame["game_id"].nunique() != expected.get("games"):
        raise ExportRefused(f"predictions for {season}: rows or games differ from the bundle's record")
    out = frame[columns].rename(columns={expected["model_column"]: "p_model", **({reference: "p_reference"}
                                                                                 if reference else {})})
    if reference is None:
        out = out.assign(p_reference=None)
    return out, record


def bundle_summary(results, predictions, games=None):
    """(summary, timelines, data_kind, generator) from a verified bundle and its predictions frames ({season: frame}).

    A sample bundle keeps its first test-season slot only, labelled ``Sample``, with no bar and no date."""
    sample = results["meta"]["sample"]
    test = list(results["seasons"]["test"])
    recorded = results["bundle"].get("predictions") or {}
    bar_rows = {r["season"]: r for r in results["bar"]["seasons"]}
    # A season the runner left without predictions (an aborted scoring) is exported without games; its bar row must
    # carry the withheld reason, which the page shows. Every season with recorded predictions must be given.
    used = (test[:1] if sample else test)
    without = [s for s in used if s not in recorded]
    if sample and without:
        raise ExportRefused(f"the sample bundle records no predictions for {without[0]}")
    for season in without:
        if not (isinstance(bar_rows[season].get("withheld"), str) and bar_rows[season]["withheld"].strip()):
            raise ExportRefused(f"the bundle records no predictions for {season}, but its comparison is not withheld")
    used = [s for s in used if s in recorded]
    if sorted(predictions) != sorted(used):
        raise ExportRefused(f"predictions are required for exactly {used}, got {sorted(predictions)}")
    label = (lambda s: SAMPLE_SEASON) if sample else (lambda s: s)
    primary = results["bundle"].get("primary") or {}
    pv = results.get("provenance") or {}
    study = {"spec_id": SPEC_ID, "spec_sha256": None if sample else pv.get("spec_sha256"),
             "freeze_tag": None if sample else pv.get("freeze_tag"),
             "status": "development-sample" if sample else "retrospective-held-out-evaluation"}
    models, importance, calibration = [], [], []
    for season in used:
        r, d = bar_rows[season], primary.get(season) or {}
        if not r.get("withheld"):
            models.append({"name": "Main model", "season": label(season), "skill": r.get("mcfadden"),
                           "auc": r.get("auc"), "pr_auc": r.get("pr_auc"), "brier_skill": r.get("brier_skill"),
                           "rows": r.get("possessions")})
            models.append({"name": "Context reference", "season": label(season), "skill": r.get("mcfadden_reference"),
                           "auc": r.get("auc_reference"), "pr_auc": d.get("reference_pr_auc"),
                           "brier_skill": d.get("reference_brier_skill"), "rows": r.get("possessions")})
        for row in (results.get("ablation") or {}).get("rows") or []:
            for q in row["per_season"]:
                if q["season"] == season and q.get("ci95") and q.get("ci995"):
                    importance.append({"group": row["group"], "season": label(season), "delta": q["delta_logloss"],
                                       "lo95": q["ci95"][0], "hi95": q["ci95"][1], "lo995": q["ci995"][0],
                                       "hi995": q["ci995"][1]})
        for rel in (results.get("calibration") or {}).get("reliability") or []:
            if rel["season"] == season:
                calibration.extend({"season": label(season), "bin": i + 1, "mean_pred": b["mean_pred"],
                                    "observed": b["observed"], "n": b["n"]} for i, b in enumerate(rel["bins"]))
    meta = {g["game_id"]: g for g in (results["bundle"].get("games") or [])}
    if not sample and not meta:
        raise ExportRefused("results bundle: no game list (ingest with --metadata) for a study export")
    index, timelines = [], {}
    for season in used:
        frame = predictions[season].sort_values(["game_id", "possession_number"])
        for game_id, rows in frame.groupby("game_id", sort=True):
            game_id = str(game_id)
            if games and game_id not in games:
                continue
            if not sample and (game_id not in meta or meta[game_id]["season"] != season):
                raise ExportRefused(f"game {game_id} is not a {season} game of the bundle's game list")
            g = meta.get(game_id) or {}
            index.append({"game_id": game_id, "season": label(season), "possessions": int(len(rows)),
                          **({"date": g["date"]} if g.get("date") and not sample else {}),
                          "home": g.get("home") or "Synthetic home", "away": g.get("away") or "Synthetic away"})
            timelines[game_id] = {"schema_version": GAME_SCHEMA, "game_id": game_id, "season": label(season),
                                  "possessions": [{"possession_number": int(n), "period": None, "clock": None,
                                                   "p_model": float(pm),
                                                   "p_reference": None if pr is None else float(pr), "foul": None}
                                                  for n, pm, pr in zip(rows["possession_number"], rows["p_model"],
                                                                       rows["p_reference"])]}
    if games and set(games) - set(timelines):
        raise ExportRefused(f"--game ids not in the predictions: {sorted(set(games) - set(timelines))}")
    order = {season: i for i, season in enumerate(used)}
    index.sort(key=lambda g: (order[next(s for s in used if label(s) == g["season"])], g.get("date") or "", g["game_id"]))
    summary = {"study": study, "models": models, "importance": importance, "calibration": calibration, "games": index}
    if not sample:
        summary["bar"] = {"threshold_mcfadden": results["bar"]["threshold_mcfadden"], "decision": results["bar"]["decision"],
                          "seasons": [({"season": r["season"], "withheld": r["withheld"]} if r.get("withheld") else
                                       {"season": r["season"], "mcfadden": r["mcfadden"],
                                        "delta_logloss": r["delta_logloss"],
                                        "delta_logloss_ci95": r["delta_logloss_ci95"]})
                                      for r in results["bar"]["seasons"]]}
    generator = ({"name": BUNDLE_GENERATOR, "source": "results-bundle", "season_label": SAMPLE_SEASON,
                  "note": "Synthetic Stage 5 dry-run outputs read through a sample results bundle (its first test-season "
                          "slot). No NBA outcome was read. Not results."} if sample else None)
    return summary, timelines, ("synthetic" if sample else "study"), generator


# --- payload and output -----------------------------------------------------------------------------------------------

def _rounded(value, digits=6):
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ExportRefused("non-finite value in payload")
        return round(value, digits)
    if isinstance(value, dict):
        return {key: _rounded(child, digits) for key, child in value.items()}
    if isinstance(value, list):
        return [_rounded(child, digits) for child in value]
    return value


def build_payload(summary, timelines, data_kind, allow, input_files, generator=None, lock_module=_AUTO):
    """Check the lock, validate everything and return (payload, timelines). Raises ExportRefused; writes nothing."""
    if data_kind not in STATUSES:
        _fail("data_kind")
    seasons = summary_seasons(summary, timelines, data_kind)
    if data_kind == "synthetic":
        note = ("synthetic results bundle; no NBA outcome read" if (generator or {}).get("source") == "results-bundle"
                else "seeded generator; no file and no NBA outcome read")
        receipt = {"method": "synthetic", "seasons": seasons, "note": note}
    else:
        receipt = check_lock(seasons, allow, lock_module)
    # The bar keeps full precision: its decision is recomputed from the exact values (rounding could move a value
    # next to 0 or 0.02 across its threshold). The tables the page prints (models, importance, calibration) also keep
    # full precision, so the page rounds once, at display, and shows the same digits as the paper and the artifact.
    # Everything else (the timelines' probabilities) is rounded to 6 decimals.
    exact = ("bar", "models", "importance", "calibration")
    summary = {key: (value if key in exact else _rounded(value)) for key, value in summary.items()}
    for key in exact[1:]:
        _rounded(summary.get(key))   # still refuses a non-finite value
    timelines = {game_id: _rounded(t) for game_id, t in timelines.items()}
    validate_summary(summary, seasons, data_kind)
    index = {g["game_id"]: g for g in summary["games"]}
    if set(index) != set(timelines):
        _fail("every game in the index needs exactly one timeline and vice versa")
    for game_id, timeline in timelines.items():
        if timeline["season"] != index[game_id]["season"]:
            _fail(f"game {game_id} season differs between index and timeline")
        validate_timeline(timeline)
    if data_kind == "study" and not input_files:
        _fail("study data must name its hashed inputs")
    if data_kind == "synthetic" and (not isinstance(generator, dict) or not isinstance(generator.get("name"), str)
                                     or not (isinstance(generator.get("seed"), int)
                                             or generator.get("source") == "results-bundle")):
        _fail("generator: a synthetic sample names its generator and seed, or a results-bundle source")
    script = Path(__file__).resolve().read_bytes()
    notes = {s: CONTRACT["coverage_notes"][s] for s in seasons if s in CONTRACT["coverage_notes"]}
    payload = {
        "schema_version": SCHEMA, "data_kind": data_kind, "study": summary["study"], "seasons": seasons,
        **({"coverage_notes": notes} if notes else {}),
        **({"bar": summary["bar"]} if summary.get("bar") is not None else {}),
        "models": summary["models"], "importance": summary["importance"], "calibration": summary["calibration"],
        "games": summary["games"], "lock": receipt, "input_files": input_files,
        **({"generator": generator} if generator is not None else {}),
        "exporter": {"script": "scripts/export_predictor_site.py", "script_sha256": sha256(script).hexdigest(),
                     "python": platform.python_version()},
    }
    json.dumps(payload, allow_nan=False)
    return payload, timelines


def _write_json(path, value):
    with open(path, "x", encoding="utf-8") as handle:
        json.dump(value, handle, allow_nan=False, separators=(",", ":"))
        handle.write("\n")


OUTSIDE_LINK = re.compile(r'<a\b[^>]*\bhref="\.\./[^"]*"[^>]*>(.*?)</a>', re.S)
OUTSIDE_RESOURCE = re.compile(r'<link\b[^>]*\bhref="\.\./[^"]*"[^>]*>')


def bundle_html(text):
    """The page for a self-contained bundle: links that leave the bundle become plain text; outside resources go."""
    text = OUTSIDE_RESOURCE.sub("", text)
    text = OUTSIDE_LINK.sub(lambda m: f"<span>{m.group(1)}</span>", text)
    if re.search(r'(?:href|src)="\.\./', text):
        raise ExportRefused("the bundled page still references files outside the bundle")
    return text


def write_output(output, payload, timelines, bundle=False):
    output = Path(output)
    if output.exists():
        raise ExportRefused(f"{output} already exists; exports never overwrite")
    games_dir = output / "data" / "games"
    games_dir.mkdir(parents=True)
    for game_id in sorted(timelines):
        _write_json(games_dir / f"{game_id}.json", timelines[game_id])
    _write_json(output / "data.json", payload)
    if bundle:
        for name in PAGE_FILES:
            if name == "index.html":
                with open(output / name, "x", encoding="utf-8") as target:
                    target.write(bundle_html((PAGE_DIR / name).read_text(encoding="utf-8")))
                continue
            with open(PAGE_DIR / name, "rb") as source, open(output / name, "xb") as target:
                shutil.copyfileobj(source, target)
    return output


def install_guard():
    """Install foul_guard (legacy outcome files are refused) when this checkout has it; returns True if installed."""
    source = str(ROOT / "src")
    if source not in sys.path:
        sys.path.insert(0, source)
    try:
        guard = importlib.import_module("whistle_research.foul_guard")
    except ModuleNotFoundError as exc:
        if exc.name in ("whistle_research", "whistle_research.foul_guard"):
            return False
        raise
    guard.install()
    return True


def main(argv=None):
    guarded = install_guard()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", required=True, help="new directory (must not exist)")
    parser.add_argument("--synthetic", action="store_true", help="write the seeded synthetic development sample")
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--games", type=int, default=8)
    parser.add_argument("--summary", help="study summary JSON")
    parser.add_argument("--possessions", help="study per-possession CSV")
    parser.add_argument("--results-bundle", help="results bundle directory (ingest_results.py)")
    parser.add_argument("--predictions", action="append", default=[],
                        help="SEASON=<runner predictions.pkl> (repeatable; with --results-bundle)")
    parser.add_argument("--game", action="append", default=[], help="export only these game ids (with --results-bundle)")
    parser.add_argument("--repo", default=str(ROOT), help="git checkout for a study bundle's git anchor")
    parser.add_argument("--allow-season", action="append", dest="allow",
                        help=f"season allowed to carry outcomes (repeatable; default {', '.join(DEFAULT_ALLOW)})")
    parser.add_argument("--bundle", action="store_true",
                        help="also copy predictor/index.html (links outside the bundle become plain text), app.js "
                             "and styles.css")
    args = parser.parse_args(argv)
    allow = tuple(args.allow or DEFAULT_ALLOW)
    try:
        if Path(args.output).exists():
            raise ExportRefused(f"{args.output} already exists; exports never overwrite")
        if not guarded and not args.synthetic:
            raise ExportRefused("whistle_research.foul_guard is not importable, so legacy outcome files cannot be "
                                "refused; only --synthetic runs without it")
        if args.results_bundle:
            if args.synthetic or args.summary or args.possessions:
                parser.error("--results-bundle takes only --predictions, --game, --repo and --allow-season")
            results, records = read_bundle(args.results_bundle, repo=args.repo)
            expected = results["bundle"].get("predictions") or {}
            frames = {}
            for item in args.predictions:
                season, sep, path = item.partition("=")
                if not sep or season in frames or season not in expected:
                    raise ExportRefused(f"--predictions {item!r}: give SEASON=PATH once per bundle test season")
                frames[season], record = read_predictions(path, season, expected[season])
                records.append(record)
            summary, timelines, kind, generator = bundle_summary(results, frames, set(args.game))
            payload, timelines = build_payload(summary, timelines, kind, allow, records, generator)
        elif args.synthetic:
            if args.summary or args.possessions:
                parser.error("--synthetic takes no input files")
            if not 1 <= args.games <= 40:
                parser.error("--games must be between 1 and 40")
            summary, timelines, generator = synthetic_bundle(seed=args.seed, games=args.games)
            payload, timelines = build_payload(summary, timelines, "synthetic", allow, [], generator)
        else:
            if not (args.summary and args.possessions):
                parser.error("give --synthetic, --results-bundle with --predictions, or both --summary and "
                             "--possessions")
            summary_bytes, summary_record = read_input(args.summary, "summary")
            possession_bytes, possession_record = read_input(args.possessions, "possessions")
            try:
                summary = json.loads(summary_bytes.decode("utf-8"), parse_constant=lambda name: _fail(f"summary {name}"))
            except json.JSONDecodeError as exc:
                raise ExportRefused(f"summary is not JSON: {exc}") from exc
            if not isinstance(summary, dict):
                _fail("summary must be a JSON object")
            payload, timelines = build_payload(summary, parse_possessions(possession_bytes), "study", allow,
                                               [summary_record, possession_record])
        output = write_output(args.output, payload, timelines, bundle=args.bundle)
    except ExportRefused as exc:
        print(f"export refused: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {output} ({len(timelines)} game timelines; seasons {', '.join(payload['seasons'])}; "
          f"lock check {payload['lock']['method']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
