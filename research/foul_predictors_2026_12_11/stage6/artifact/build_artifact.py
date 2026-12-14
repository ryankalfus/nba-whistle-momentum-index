#!/usr/bin/env python3
"""Render a foul-predictor results JSON (schema ``foul-predictor-results-v1``) into one
self-contained HTML page for a private results Artifact.

    python build_artifact.py --results RESULTS.json --output PAGE.html
    python build_artifact.py --self-test

Standard library plus the repository's ``whistle_research.foul_guard`` (installed first in
``main``, like every foul-study entry point). All charts are inline HTML/SVG generated here;
the page loads no script library. Every input string is escaped. The builder fails closed:
it refuses a results file whose decision (a category, or ``withheld`` when a test season's
comparison is withheld) disagrees with the approved bar applied to its own numbers, whose bar
parameters differ from the approved ones, whose analyses A-P name other groups, subsets, models,
pairs or terms than the pre-registration (docs/FOUL_PREDICTOR_SPEC.md, Section 10), that
carries banned wording or unknown top-level keys, or (for real results) whose test seasons are
not exactly 2024-25 and 2025-26, that lacks the declared 2025-26 coverage note, or whose
provenance hashes, freeze tag (local and on origin) or git anchor (the manifest at the tag and the
committed ledger, ``../freeze_anchor.py``) cannot be verified. Sample files may
not carry real season labels, so no synthetic number can sit beside a protected season.
The decision enum, withheld state, bar parameters, declared seasons, subsets, feature groups
and coverage note come from ``../bar_contract.json``, shared with the explorer; the other
declared names below mirror ``whistle_research.foul_spec`` (tests/v2/test_foul_artifact.py).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import html
import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "foul-predictor-results-v1"
BUNDLE_VERSION = "foul-results-bundle-v1"         # research/foul_predictors_2026_12_11/stage6/ingest_results.py
BUNDLE_RESULTS = "results.json"
BUNDLE_SUMS = "SHA256SUMS"
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
from whistle_research import foul_guard  # noqa: E402

TEMPLATE = HERE / "template.html"
SAMPLE = HERE / "sample_results.json"
CONTRACT = json.loads((HERE.parent / "bar_contract.json").read_text(encoding="utf-8"))


def _freeze_anchor():
    """``../freeze_anchor.py`` (the git anchor of a study bundle; shared with the ingest and the explorer)."""
    key = "foul_stage6_freeze_anchor"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE.parent / "freeze_anchor.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


ANCHOR = _freeze_anchor()

# Approved bar (research/foul_predictors_2026_12_11/PROPOSED_BAR.md); never changes.
BAR_MCFADDEN = CONTRACT["threshold_mcfadden"]
BAR_LEVEL = CONTRACT["interval_level"]
BAR_RESAMPLES = CONTRACT["bootstrap_resamples"]
TEST_SEASONS = tuple(CONTRACT["test_seasons"])
COVERAGE = dict(CONTRACT["coverage_notes"])
WITHHELD = CONTRACT["withheld_state"]
WITHHELD_EXCLUDES = (*CONTRACT["withheld_row_excludes"], "delta_auc", "delta_auc_ci95", "delong_p")
SUBSETS = tuple(CONTRACT["subsets"])
WHERE_SUBSETS = ("overall", *SUBSETS)             # G: each season as a whole, then foul_spec.SUBSETS
MAIN_GROUPS = tuple(CONTRACT["main_groups"])
CONTEXT_GROUPS = tuple(CONTRACT["context_groups"])
ADDED_GROUPS = tuple(g for g in MAIN_GROUPS if g not in CONTEXT_GROUPS)   # B: the other nine
# Declared names of analyses A-P (foul_spec; tests/v2/test_foul_artifact.py checks every one).
REPLAY_MCFADDEN_TOL = 0.002                       # foul_spec.REPLAY_SKILL_TOLERANCE
REPLAY_ENDPOINT_TOL = 0.0005                      # foul_spec.REPLAY_INTERVAL_TOLERANCE
REPLAY_FLOAT_SLACK = 1e-12                        # foul_spec.REPLAY_FLOAT_SLACK
REPLAY_SCRIPT = "research/foul_predictors_2026_12_11/stage5/independent_replay.py"
FREEZE_TAG = "foul-spec-v1-freeze"
PERMUTATION_REPEATS = 5
SHAP_TOP_PAIRS = 5
PD_TOP_FEATURES = 8
TYPE_TOP_FEATURES = 10
HISTORY_LAGS = 10
SHAP_PAIRS = (("clock", "offense_margin"), ("defense_in_penalty", "clock"), ("deficit_vs_time", "clock"),
              ("foul_differential", "clock"))
PLAYER_PAIR = ("off_lineup_ft_pct_min", "endgame_window")     # I(ii): reported with D's declared pairs
DECLARED_PAIRS = (*SHAP_PAIRS, PLAYER_PAIR)
FINAL_NETWORKS = ("seq_only_gru", "seq_only_transformer", "nn_features", "nn_fused_gru", "nn_fused_transformer")
MODELS = {  # F: id -> (kind, default display name)
    "reference": ("reference", "Context logistic (frozen reference)"),
    "main": ("main", "Main model (pre-selected, raw probabilities)"),
    "logistic_all_features": ("family", "Logistic, all features"),
    "best_hgb": ("family", "Best HGB"),
    "best_lightgbm": ("family", "Best LightGBM"),
    "seq_only_gru": ("network", "GRU, sequence only"),
    "seq_only_transformer": ("network", "Transformer, sequence only"),
    "nn_features": ("network", "Network, hand-built features only"),
    "nn_fused_gru": ("network", "Fused GRU + hand-built features"),
    "nn_fused_transformer": ("network", "Fused Transformer + hand-built features"),
}
PAIRED = (("nn_fused_gru", "nn_features"), ("nn_fused_transformer", "nn_features"),
          ("nn_fused_gru", "main"), ("nn_fused_transformer", "main"))
SECONDARY_TARGETS = ("y_shooting", "y_nonshooting")
TYPE_TARGETS = ("y_any", *SECONDARY_TARGETS)      # y_any: the main model, shown for comparison
PLAYER_ROLES = ("defense", "offense")
PLAYER_READS = {  # I(ii)/(iii): read -> (features, PDP rows, SHAP read)
    "bigs": (("def_lineup_reb_share_max", "off_lineup_reb_share_max", "off_lineup_rim_share_max",
              "off_lineup_rim_share_mean"), "all sample rows", True),
    "hack_a_player": (("off_lineup_ft_pct_min",), "clock > 120 (outside the last 2 minutes of every period)", False),
    "intentional_fouling_when_trailing": (("off_lineup_ft_pct_min",), "endgame_window = 1", False),
    "star_usage": (("off_star", "def_star", "off_lineup_usage_max"), "all sample rows", True),
}
READ_TITLES = {"bigs": "Bigs (rebound and rim shares; there is no position label)",
               "hack_a_player": "Hack-a-player: free-throw shooting outside the last 2 minutes",
               "intentional_fouling_when_trailing": "Intentional fouling when trailing: end-game rows",
               "star_usage": "Stars and usage"}
L2M_TERMS = ("defense_home", "attendance", "defense_home:attendance")   # K: no empty-arena term
HISTORY_MODELS = {"stage5_comparable": ("foul_differential", "recent_foul"),
                  "lags": ("foul_differential", *(f"lag_{j}" for j in range(1, HISTORY_LAGS + 1)))}
LC_MULTIPLES = (2.0, 5.0)
CLASSIFICATION_SUBSETS = ("overall", "endgame", "other")
SUBSET_LABELS = {  # display labels; no season label, so a sample page never shows one
    "overall": "Whole season", "endgame": "End game (period 4 or later, last 3:00)", "other": "Rest of game",
    "period_1": "Period 1", "period_2": "Period 2", "period_3": "Period 3", "period_4": "Period 4",
    "overtime": "Overtime", "regular_season": "Regular season", "playoffs": "Playoffs",
    "era_2020_21": "Rule era 1 (first training season)",
    "era_2021_22": "Rule era 2 (non-basketball-move emphasis)",
    "era_2022_23_to_shift": "Rule era 3 (take-foul rule, before 1 Feb 2024)",
    "era_post_shift": "Rule era 4 (from 1 Feb 2024; both test seasons)",
}
CATEGORIES = {
    "useful": "Useful",
    "real_but_below_bar": "Real but below the bar",
    "unsupported": "Unsupported",
    "inconclusive": "Inconclusive",
}
if list(CATEGORIES) != CONTRACT["decisions"]:
    raise RuntimeError("build_artifact categories differ from bar_contract.json")
if WITHHELD in CATEGORIES or set(SUBSET_LABELS) != set(WHERE_SUBSETS):
    raise RuntimeError("build_artifact withheld state or subset labels differ from bar_contract.json")
DECISION_NAMES = {**CATEGORIES, WITHHELD: "Withheld"}
RULES = {
    "useful": "Useful: both conditions hold in both test seasons.",
    "real_but_below_bar": "Real but below the bar: the statistical condition holds in both seasons, "
                          "but McFadden skill is below 0.02 in at least one.",
    "unsupported": "Unsupported: the statistical condition fails in both seasons.",
    "inconclusive": "Inconclusive: any other combination (the statistical condition holds in one season only).",
    WITHHELD: "Withheld (not one of the four categories): a test season's comparison with the reference is "
              "withheld (row-set difference or reference nonconvergence), reported with its reason; the other "
              "season's conditions are still reported.",
}
HEADLINES = {
    "useful": "Possession-start information clears the foul-prediction bar in both test seasons",
    "real_but_below_bar": "The model beats the context baseline in both test seasons but stays below the skill bar",
    "unsupported": "The model does not beat the context baseline in either test season",
    "inconclusive": "The two test seasons disagree, so the result is inconclusive",
    WITHHELD: "The bar decision is withheld: a test season's comparison with the reference could not be made",
}
SECTIONS = [
    ("bar", "Bar test"), ("models", "Models"), ("where", "Where"), ("groups", "Feature groups"),
    ("attribution", "Attribution"), ("types", "Foul types"), ("players", "Players"),
    ("referees", "Referees"), ("crowd", "Crowd"), ("history", "History"),
    ("learning", "Learning curve"), ("calibration", "Calibration"), ("playoffs", "Playoffs"),
    ("replay", "Replay"), ("provenance", "Provenance"),
]
# Keys of the results file each section reads. A missing key fails unless the section is
# listed in meta.withheld_sections with a reason (an output the frozen code could not produce).
SECTION_KEYS = {
    "bar": ["bar"], "models": ["model", "models"], "where": ["where"],
    "groups": ["ablation", "add_one", "permutation"], "attribution": ["shap", "interactions", "pdp"],
    "types": ["foul_types"], "players": ["players"], "referees": ["referees"], "crowd": ["crowd"],
    "history": ["history"], "learning": ["learning_curve"], "calibration": ["calibration"],
    "playoffs": ["playoffs_descriptive"], "replay": ["replay"], "provenance": ["provenance"],
}
# ``bundle``: the ingest's record (verified inputs, freeze, decision record); required for real results, which are
# read only from a verified results bundle (``--bundle``).
TOP_LEVEL = {"schema", "meta", "seasons", "bundle", *[k for ks in SECTION_KEYS.values() for k in ks]}
BANNED = re.compile(r"awaiting validation|\bfilms?\b|manual audit|manual review|hand audit", re.I)
REAL_SEASON = re.compile(r"(?<![\d-])(?:19|20)\d{2}-\d{2}(?![\d-])")
SEASON_ID = re.compile(r"^\d{4}-\d{2}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MINUS = "−"
DASH = "—"
SAMPLE_LABEL = "SAMPLE — NOT RESULTS"


class ResultsError(ValueError):
    """The results file is malformed, inconsistent with the approved bar, or unverifiable."""


# ----------------------------------------------------------------------------- access

def need(obj, key, where):
    if not isinstance(obj, dict) or key not in obj:
        raise ResultsError(f"{where}: missing '{key}'")
    return obj[key]


def num(x, where, *, none=False):
    if x is None and none:
        return None
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ResultsError(f"{where}: expected a finite number, got {x!r}")
    return float(x)


def count(x, where):
    if isinstance(x, bool) or not isinstance(x, int) or x < 0:
        raise ResultsError(f"{where}: expected a non-negative integer, got {x!r}")
    return x


def ci(x, where, *, none=False):
    if x is None and none:
        return None
    if not (isinstance(x, list) and len(x) == 2):
        raise ResultsError(f"{where}: expected an interval [low, high], got {x!r}")
    lo, hi = num(x[0], where), num(x[1], where)
    if lo > hi:
        raise ResultsError(f"{where}: interval low {lo} exceeds high {hi}")
    return (lo, hi)


def text(x, where, *, none=False):
    if x is None and none:
        return None
    if not isinstance(x, str) or not x.strip():
        raise ResultsError(f"{where}: expected non-empty text, got {x!r}")
    return x


def items(x, where):
    if not isinstance(x, list) or not x:
        raise ResultsError(f"{where}: expected a non-empty list")
    return x


def withheld_of(row, where):
    """The reason text of a row given as ``{"withheld": "<reason>"}``, else None."""
    if not isinstance(row, dict) or row.get(WITHHELD) is None:
        return None
    return text(row[WITHHELD], f"{where}.{WITHHELD}")


def withheld_seasons(obj, where, test):
    """An optional ``withheld`` map {test season: reason} (e.g. a failed SHAP additivity check)."""
    out = obj.get(WITHHELD, {}) if isinstance(obj, dict) else {}
    if not isinstance(out, dict):
        raise ResultsError(f"{where}.{WITHHELD} must map a test season to its reason")
    for season, why in out.items():
        if season not in test:
            raise ResultsError(f"{where}.{WITHHELD} names '{season}', which is not a test season")
        text(why, f"{where}.{WITHHELD}.{season}")
    return dict(out)


def exactly(names, declared, where, *, ordered=False):
    """The names must be the declared ones, each once (in order when ``ordered``)."""
    names = list(names)
    if (names != list(declared)) if ordered else (len(names) != len(set(names)) or set(names) != set(declared)):
        raise ResultsError(f"{where} must be exactly {list(declared)}, got {names}")


def walk_strings(obj, path="$"):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}", str(k)
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]")


# ----------------------------------------------------------------------------- formatting

def esc(s) -> str:
    return html.escape(str(s), quote=True)


def fx(x, d=3, *, sign=False) -> str:
    """Plain-text number with a true minus sign; missing stays visibly missing."""
    if x is None:
        return DASH
    s = f"{x:+.{d}f}" if sign else f"{x:.{d}f}"
    if float(s) == 0:
        s = s.lstrip("+-")
    return s.replace("-", MINUS)


def fend(x, d=3) -> str:
    """An interval end: a nonzero value is never printed as a rounded zero, so its side of 0 always shows (as the
    paper, ingest_results.fend)."""
    s = fx(x, d)
    if x is None or x == 0 or float(s.replace(MINUS, "-")) != 0:
        return s
    for digits in range(d + 1, 16):
        s = fx(x, digits)
        if float(s.replace(MINUS, "-")) != 0:
            return s
    return repr(x).replace("-", MINUS)


def fci(c, d=3) -> str:
    return DASH if c is None else f"[{fend(c[0], d)}, {fend(c[1], d)}]"


def fp(x) -> str:
    """A p-value: four decimals, and "< 0.0001" below that (never a rounded zero); as the paper (ingest_results.fp)."""
    return DASH if x is None else ("< 0.0001" if x < 0.0001 else f"{x:.4f}")


def fedge(x, d, edge, *, below) -> str:
    """A bar quantity with enough decimals to read on the same side of its threshold as its value (``below``: the
    statistical condition, upper interval end < edge; otherwise the practical one, skill >= edge); as the paper."""
    if x is None:
        return DASH
    side = x < edge if below else x >= edge
    for digits in range(d, 13):
        s = fx(x, digits)
        shown = float(s.replace(MINUS, "-"))
        if (shown < edge if below else shown >= edge) == side:
            return s
    return repr(x).replace("-", MINUS)


def fci_bar(c, d=5) -> str:
    return DASH if c is None else f"[{fend(c[0], d)}, {fedge(c[1], d, 0.0, below=True)}]"


def fint(n) -> str:
    if n is None:
        return DASH
    if isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n):
        raise ResultsError(f"expected a count, got {n!r}")
    return f"{int(round(n)):,}"


def pct(x, d=1) -> str:
    return DASH if x is None else fx(100 * x, d) + "%"


def flag(ok: bool, yes="Pass", no="Fail") -> str:
    return f'<span class="ok">✓ {yes}</span>' if ok else f'<span class="no">✗ {no}</span>'


def nice(lo, hi, n=4):
    """Domain [a, b] covering lo..hi with round ticks, and the decimals the ticks need."""
    if lo == hi:
        pad = abs(lo) * 0.1 or 1e-3
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if (hi - lo) / step <= n:
            break
    a, b = math.floor(lo / step + 1e-9) * step, math.ceil(hi / step - 1e-9) * step
    ticks = [round(a + k * step, 12) + 0.0 for k in range(int(round((b - a) / step)) + 1)]
    dec = max(0, -math.floor(math.log10(step) + 1e-9)) + (1 if round(step / mag, 6) == 2.5 else 0)
    return a, b, ticks, dec


def pos(v, a, b) -> float:
    return round((v - a) / (b - a) * 100, 3)


# ----------------------------------------------------------------------------- charts

class Ctx:
    """Season identity: the two test seasons keep slots 1 and 2 everywhere; any other
    sample (training out-of-fold, tuning fold) shares slot 3 under one legend name."""

    def __init__(self, test, other_name):
        self.test = list(test)
        self.other_name = other_name

    def cls(self, season):
        return "s" + str(self.test.index(season) + 1) if season in self.test else "s3"

    def legend_name(self, season):
        return season if season in self.test else self.other_name


def legend(entries) -> str:
    seen, out = set(), []
    for cls, name in entries:
        if (cls, name) in seen:
            continue
        seen.add((cls, name))
        out.append(f'<span><i class="k {cls}"></i>{esc(name)}</span>')
    return f'<div class="lg">{"".join(out)}</div>' if len(out) > 1 else ""


def axis_row(ticks, a, b, dec, refs=()) -> str:
    spans = []
    for i, t in enumerate(ticks):
        last = i == len(ticks) - 1
        klass = "last" if last else ("o" if i % 2 else "")
        attr = f' class="{klass}"' if klass else ""
        spans.append(f'<span{attr} style="left:{pos(t, a, b)}%">{esc(fx(t, dec))}</span>')
    for v, label in refs:
        spans.append(f'<span class="rl" style="left:{pos(v, a, b)}%">{esc(label)}</span>')
    klass = "ax hr" if refs else "ax"
    return f'<div class="fa" aria-hidden="true"><span></span><span class="{klass}">{"".join(spans)}</span><span></span></div>'


def forest(rows, *, d=4, zero=True, refs=(), caption="", label="", bars=False, keys=True) -> str:
    """Interval rows. rows: [{label, sub, items: [{cls, name, est, ci, ci2, hollow, note}]}].
    ci is drawn thick (95%), ci2 thin (e.g. 99.5%). bars=True draws a bar from zero instead."""
    vals = [0.0] if (zero or bars) else []
    for r in rows:
        for it in r["items"]:
            vals += [v for v in [it.get("est")] if v is not None]
            for key in ("ci", "ci2"):
                if it.get(key):
                    vals += list(it[key])
    vals += [v for v, _ in refs]
    if not vals:
        raise ResultsError(f"{label or 'chart'}: nothing to plot")
    a, b, ticks, dec = nice(min(vals), max(vals))
    out = [f'<figure class="fp" aria-label="{esc(label)}">']
    if keys:
        out.append(legend([(it["cls"], it["name"]) for r in rows for it in r["items"]]))
    out.append(axis_row(ticks, a, b, dec, refs))
    for r in rows:
        n = len(r["items"])
        track = [f'<i class="g" style="left:{pos(t, a, b)}%"></i>' for t in ticks[1:-1]]
        if zero or bars:
            track.append(f'<i class="z" style="left:{pos(0, a, b)}%"></i>')
        track += [f'<i class="rf" style="left:{pos(v, a, b)}%"></i>' for v, _ in refs]
        vals_html = []
        for k, it in enumerate(r["items"]):
            cls = it["cls"] + (" hol" if it.get("hollow") else "")
            est, c1, c2 = it.get("est"), it.get("ci"), it.get("ci2")
            lane = [f'<span class="ln" style="top:{k * 14}px">']
            if c2:
                lane.append(f'<i class="w {cls}" style="left:{pos(c2[0], a, b)}%;width:{max(pos(c2[1], a, b) - pos(c2[0], a, b), 0.3)}%"></i>')
            if c1:
                lane.append(f'<i class="b {cls}" style="left:{pos(c1[0], a, b)}%;width:{max(pos(c1[1], a, b) - pos(c1[0], a, b), 0.3)}%"></i>')
            value = fx(est, d) + (f" {fci(c1, d)}" if c1 and not it.get("hide_ci") else "") + (f" {it['note']}" if it.get("note") else "")
            tipk = f"{r['label']} · {it['name']}" + (f" · {fci(c2, d)} wide" if c2 else "")
            if est is not None and bars:
                x0, x1 = pos(0, a, b), pos(est, a, b)
                side = "pos" if est >= 0 else "neg"
                lane.append(f'<i class="br {cls} {side}" style="left:{min(x0, x1)}%;width:{max(abs(x1 - x0), 0.3)}%" data-v="{esc(value)}" data-k="{esc(tipk)}"></i>')
                if c1:  # error whisker over a bar
                    lane.append(f'<i class="w s0" style="left:{pos(c1[0], a, b)}%;width:{max(pos(c1[1], a, b) - pos(c1[0], a, b), 0.3)}%"></i>')
            elif est is not None:
                lane.append(f'<i class="d {cls}" style="left:{pos(est, a, b)}%" data-v="{esc(value)}" data-k="{esc(tipk)}"></i>')
            lane.append("</span>")
            track += lane
            vals_html.append(f'<span><i class="k {cls}"></i>{esc(value)}</span>')
        sub = f'<small>{esc(r["sub"])}</small>' if r.get("sub") else ""
        out.append(f'<div class="fr"><span class="fl">{esc(r["label"])}{sub}</span>'
                   f'<span class="ft" style="--n:{n}">{"".join(track)}</span>'
                   f'<span class="fv">{"".join(vals_html)}</span></div>')
    if caption:
        out.append(f"<figcaption>{caption}</figcaption>")
    out.append("</figure>")
    return "".join(out)


def linechart(series, *, xlab, ylab, xlog=False, diag=False, refs_y=(), h=240, xcats=None,
              dx=2, dy=3, label="", keys=True, hit=False) -> str:
    """Lines on an SVG stretched to the plot box (non-scaling strokes); dots, whiskers and
    tick labels are HTML placed in % so text never scales. series: [{cls, name, pts:[(x,y)],
    band:[(x,lo,hi)], whisk:[(x,lo,hi)], fit:[(x,y)], line: bool}]."""
    tx = (lambda v: math.log10(v)) if xlog else (lambda v: v)
    xs, ys = [], list(refs_y)
    for s in series:
        for x, y in s.get("pts", []) + s.get("fit", []):
            xs.append(tx(x))
            ys.append(y)
        for x, lo, hi in s.get("band", []) + s.get("whisk", []):
            xs.append(tx(x))
            ys += [lo, hi]
    if not xs:
        raise ResultsError(f"{label or 'line chart'}: nothing to plot")
    if diag:
        lo = min(min(xs), min(ys), 0.0)
        hi = max(max(xs), max(ys))
        ya, yb, yticks, ydec = nice(lo, hi)
        xa, xb, xticks, xdec = ya, yb, yticks, ydec
    else:
        ya, yb, yticks, ydec = nice(min(ys), max(ys))
        if xlog:
            xa, xb = math.floor(min(xs)), math.ceil(max(xs))
            xticks, xdec = list(range(xa, xb + 1)), 0
        elif xcats:
            xa, xb, xticks, xdec = -0.5, len(xcats) - 0.5, list(range(len(xcats))), 0
        else:
            xa, xb, xticks, xdec = nice(min(xs), max(xs))
    X = lambda v: pos(tx(v), xa, xb)  # noqa: E731
    Y = lambda v: pos(v, ya, yb)  # noqa: E731
    svg = ['<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">']
    svg += [f'<line x1="0" x2="100" y1="{100 - Y(t)}" y2="{100 - Y(t)}" vector-effect="non-scaling-stroke"/>' for t in yticks[1:]]
    if diag:
        svg.append('<line class="dg" x1="0" y1="100" x2="100" y2="0" vector-effect="non-scaling-stroke"/>')
    for v in refs_y:
        svg.append(f'<line class="dg" x1="0" x2="100" y1="{100 - Y(v)}" y2="{100 - Y(v)}" vector-effect="non-scaling-stroke"/>')
    html_marks = []
    for s in series:
        c = s["cls"]
        if s.get("band"):
            top = " ".join(f"{X(x)},{100 - Y(hi)}" for x, _, hi in s["band"])
            bot = " ".join(f"{X(x)},{100 - Y(lo)}" for x, lo, _ in reversed(s["band"]))
            svg.append(f'<polygon class="{c}" points="{top} {bot}"/>')
        if s.get("fit"):
            svg.append(f'<polyline class="{c} fit" points="{" ".join(f"{X(x)},{100 - Y(y)}" for x, y in s["fit"])}" vector-effect="non-scaling-stroke"/>')
        if s.get("line", True) and len(s.get("pts", [])) > 1:
            svg.append(f'<polyline class="{c}" points="{" ".join(f"{X(x)},{100 - Y(y)}" for x, y in s["pts"])}" vector-effect="non-scaling-stroke"/>')
        for x, lo, hi in s.get("whisk", []):
            html_marks.append(f'<i class="vw {c}" style="left:{X(x)}%;bottom:{Y(lo)}%;height:{max(Y(hi) - Y(lo), 0.3)}%"></i>')
        for x, y in s.get("pts", []):
            xl = xcats[int(x)] if xcats else fx(x, dx)
            html_marks.append(f'<i class="d {c}{" hit" if hit else ""}" tabindex="0" style="left:{X(x)}%;bottom:{Y(y)}%" '
                              f'data-v="{esc(fx(y, dy))}" data-k="{esc(s["name"])} · {esc(xlab)} {esc(xl)}" '
                              f'aria-label="{esc(s["name"])}, {esc(xlab)} {esc(xl)}: {esc(fx(y, dy))}"></i>')
    svg.append("</svg>")
    ylabels = [f'<span class="yt" style="bottom:{Y(t)}%">{esc(fx(t, ydec))}</span>' for t in yticks]
    if xlog:
        xlabels = [f'<span class="xt" style="left:{pos(t, xa, xb)}%">{esc(fint(int(round(10 ** t))))}</span>' for t in xticks]
    elif xcats:
        xlabels = [f'<span class="xt" style="left:{pos(t, xa, xb)}%">{esc(xcats[t])}</span>' for t in xticks]
    else:
        xlabels = [f'<span class="xt" style="left:{pos(t, xa, xb)}%">{esc(fx(t, xdec))}</span>' for t in xticks]
    return (f'<figure aria-label="{esc(label)}">{legend([(s["cls"], s["name"]) for s in series]) if keys else ""}'
            f'<div class="lc"><span class="yl">{esc(ylab)}</span><div class="pl" style="--h:{h}px">'
            f'{"".join(svg)}{"".join(ylabels)}{"".join(xlabels)}{"".join(html_marks)}</div></div>'
            f'<div class="xl">{esc(xlab)}{" (log scale)" if xlog else ""}</div></figure>')


def table(head, rows, *, stack=False, cls="") -> str:
    """head: list of header strings; rows: list of lists of (already escaped) cell html."""
    th = "".join(f"<th>{esc(h)}</th>" for h in head)
    body = []
    for r in rows:
        cells = "".join(f'<td data-l="{esc(head[i])}">{c}</td>' for i, c in enumerate(r))
        body.append(f"<tr>{cells}</tr>")
    klass = " ".join(x for x in ["stack" if stack else "", cls] if x)
    return (f'<div class="scroll"><table class="{klass}"><thead><tr>{th}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def numbers(inner, summary="Numbers") -> str:
    return f"<details><summary>{esc(summary)}</summary>{inner}</details>"


def tiles(entries) -> str:
    """entries: [(value_text, label_text, extra_html)]"""
    return '<div class="tiles">' + "".join(
        f'<div class="tile"><b>{esc(v)}</b><span>{esc(lbl)}</span>{extra}</div>' for v, lbl, extra in entries
    ) + "</div>"


# ----------------------------------------------------------------------------- checks

def bar_decision(seasons):
    """Decision from per-season (statistical, practical) conditions, as foul_spec.decision_category:
    any withheld season makes it ``withheld`` (not a category)."""
    if any(s.get("withheld") for s in seasons):
        return WITHHELD
    stat = [s["stat"] for s in seasons]
    prac = [s["prac"] for s in seasons]
    if all(stat) and all(prac):
        return "useful"
    if all(stat):
        return "real_but_below_bar"
    if not any(stat):
        return "unsupported"
    return "inconclusive"


def bar_rows(R, test):
    bar = need(R, "bar", "$")
    if num(need(bar, "threshold_mcfadden", "bar"), "bar.threshold_mcfadden") != BAR_MCFADDEN:
        raise ResultsError("bar.threshold_mcfadden differs from the approved 0.02")
    if num(need(bar, "interval_level", "bar"), "bar.interval_level") != BAR_LEVEL:
        raise ResultsError("bar.interval_level differs from the approved 0.95")
    if count(need(bar, "bootstrap_resamples", "bar"), "bar.bootstrap_resamples") != BAR_RESAMPLES:
        raise ResultsError("bar.bootstrap_resamples differs from the approved 2,000")
    rows = items(need(bar, "seasons", "bar"), "bar.seasons")
    if [need(r, "season", "bar.seasons[]") for r in rows] != list(test):
        raise ResultsError("bar.seasons must list exactly the declared test seasons, in order")
    out = []
    for r in rows:
        w = f"bar[{r['season']}]"
        why = withheld_of(r, w)
        if why is not None:
            # The comparison is withheld: no comparison number may stand beside the reason.
            given = [k for k in WITHHELD_EXCLUDES if r.get(k) is not None]
            if given:
                raise ResultsError(f"{w}: a withheld comparison carries no comparison numbers, got {given}")
            out.append({"season": r["season"], "withheld": why, "raw": r,
                        "games": count(r["games"], w + ".games") if r.get("games") is not None else None,
                        "possessions": (count(r["possessions"], w + ".possessions")
                                        if r.get("possessions") is not None else None),
                        "mcf": num(r.get("mcfadden"), w + ".mcfadden", none=True),
                        "mcf_ref": num(r.get("mcfadden_reference"), w + ".mcfadden_reference", none=True),
                        "dll": None, "ci": None, "stat": None, "prac": None})
            continue
        s = {
            "season": r["season"],
            "withheld": None,
            "games": count(need(r, "games", w), w + ".games"),
            "possessions": count(need(r, "possessions", w), w + ".possessions"),
            "mcf": num(need(r, "mcfadden", w), w + ".mcfadden"),
            "mcf_ref": num(need(r, "mcfadden_reference", w), w + ".mcfadden_reference"),
            "dll": num(need(r, "delta_logloss", w), w + ".delta_logloss"),
            "ci": ci(need(r, "delta_logloss_ci95", w), w + ".delta_logloss_ci95"),
            "raw": r,
        }
        s["stat"] = s["ci"][1] < 0
        s["prac"] = s["mcf"] >= BAR_MCFADDEN
        out.append(s)
    return bar, out


def coverage_notes(seasons, test, sample, declared=None):
    """The coverage notes to show, by test season label; real results must carry every declared one verbatim."""
    declared = COVERAGE if declared is None else declared
    notes = seasons.get("coverage_notes", {})
    if not isinstance(notes, dict):
        raise ResultsError("seasons.coverage_notes must map a test season to its note")
    for label, note in notes.items():
        if label not in test:
            raise ResultsError(f"seasons.coverage_notes names '{label}', which is not a test season")
        if note not in declared.values():
            raise ResultsError(f"seasons.coverage_notes[{label}] is not a declared coverage note (bar_contract.json)")
    if not sample:
        for label in test:
            if label in declared and notes.get(label) != declared[label]:
                raise ResultsError(f"real results for {label} must carry its declared coverage note verbatim "
                                   "(seasons.coverage_notes)")
    return dict(notes)


def validate(R, *, test_seasons=TEST_SEASONS, declared_coverage=None) -> dict:
    """Global fail-closed checks. Returns facts the renderer needs.

    ``test_seasons`` and ``declared_coverage`` exist for the self-test, which uses fictitious far-future labels.
    """
    if not isinstance(R, dict) or R.get("schema") != SCHEMA:
        raise ResultsError(f"schema must be '{SCHEMA}'")
    unknown = sorted(set(R) - TOP_LEVEL)
    if unknown:
        raise ResultsError(f"unknown top-level keys {unknown}")
    for path, s in walk_strings(R):
        if BANNED.search(s):
            raise ResultsError(f"{path}: banned wording {BANNED.search(s).group(0)!r}")
    meta = need(R, "meta", "$")
    sample = meta.get("sample")
    if not isinstance(sample, bool):
        raise ResultsError("meta.sample must be true or false")
    seasons = need(R, "seasons", "$")
    unknown = sorted(set(seasons) - {"test", "other_name", "coverage_notes"}) if isinstance(seasons, dict) else []
    if unknown:
        raise ResultsError(f"unknown seasons keys {unknown}")
    test = items(need(seasons, "test", "seasons"), "seasons.test")
    if len(test) != 2 or len(set(test)) != 2:
        raise ResultsError("seasons.test must name exactly two distinct test seasons")
    if not sample and list(test) != list(test_seasons):
        raise ResultsError(f"seasons.test must be exactly {list(test_seasons)} (the declared test seasons), got {test}")
    text(need(seasons, "other_name", "seasons"), "seasons.other_name")
    notes = coverage_notes(seasons, test, sample, declared_coverage)
    if "omitted_sections" in meta:
        raise ResultsError("meta.omitted_sections is not part of the schema: an output the frozen code cannot "
                           "produce is reported in meta.withheld_sections with its reason")
    omitted = meta.get("withheld_sections", {})
    if not isinstance(omitted, dict):
        raise ResultsError("meta.withheld_sections must map section id to reason")
    for sid, reason in omitted.items():
        if sid not in SECTION_KEYS or sid in ("bar", "provenance", "replay"):
            raise ResultsError(f"meta.withheld_sections: '{sid}' cannot be withheld")
        text(reason, f"meta.withheld_sections.{sid}")
    season_notes = meta.get("withheld_seasons", {})
    if not isinstance(season_notes, dict):
        raise ResultsError("meta.withheld_seasons must map section id to {test season: reason}")
    for sid, per in season_notes.items():
        if sid not in SECTION_KEYS or sid in ("provenance", "replay") or sid in omitted:
            raise ResultsError(f"meta.withheld_seasons: '{sid}' cannot carry per-season reasons")
        if not isinstance(per, dict) or not per:
            raise ResultsError(f"meta.withheld_seasons.{sid} must map a test season to its reason")
        for season, reason in per.items():
            if season not in test:
                raise ResultsError(f"meta.withheld_seasons.{sid} names '{season}', which is not a test season")
            text(reason, f"meta.withheld_seasons.{sid}.{season}")
    for sid, keys in SECTION_KEYS.items():
        if sid not in omitted:
            for k in keys:
                need(R, k, "$")
    if sample:
        hits = [(p, s) for p, s in walk_strings(R) if REAL_SEASON.search(s)]
        if hits:
            raise ResultsError(f"sample results may not carry real season labels: {hits[0][0]} = {hits[0][1]!r}")
    else:
        bad = [s for s in test if not SEASON_ID.match(str(s))]
        if bad:
            raise ResultsError(f"test season labels must be YYYY-YY, got {bad}")
    bar, rows = bar_rows(R, test)
    declared = need(bar, "decision", "bar")
    if declared not in DECISION_NAMES:
        raise ResultsError(f"bar.decision must be one of {list(CATEGORIES)} or '{WITHHELD}'")
    computed = bar_decision(rows)
    if declared != computed:
        if computed == WITHHELD:
            raise ResultsError(f"bar.decision is '{declared}' but a test season's comparison is withheld, so the "
                               f"approved bar gives '{WITHHELD}'")
        raise ResultsError(f"bar.decision is '{declared}' but the approved bar gives '{computed}'")
    if not sample:
        prov = need(R, "provenance", "$")
        for key in ("spec_sha256", "manifest_sha256", "feature_table_digest"):
            if not HEX64.match(str(need(prov, key, "provenance"))):
                raise ResultsError(f"provenance.{key} must be a 64-hex sha256")
        text(need(prov, "freeze_tag", "provenance"), "provenance.freeze_tag")
        if not re.match(r"^[0-9a-f]{40}$", str(need(prov, "freeze_commit", "provenance"))):
            raise ResultsError("provenance.freeze_commit must be a 40-hex commit")
        receipts = items(need(prov, "receipts", "provenance"), "provenance.receipts")
        if sorted(need(r, "season", "receipt") for r in receipts) != sorted(test):
            raise ResultsError("provenance.receipts must hold one receipt per test season")
        for r in receipts:
            if r.get("status") == "aborted" and r.get("receipt_sha256") is None:
                continue  # a hard-killed scoring writes no receipt; its comparison is withheld (bar row)
            if not HEX64.match(str(need(r, "receipt_sha256", "receipt"))):
                raise ResultsError("receipt_sha256 must be a 64-hex sha256")
        if prov["freeze_tag"] != FREEZE_TAG:
            raise ResultsError(f"provenance.freeze_tag must be '{FREEZE_TAG}' (the only freeze tag)")
        rep = need(R, "replay", "$")
        if need(rep, "script", "replay") != REPLAY_SCRIPT:
            raise ResultsError(f"replay.script must be {REPLAY_SCRIPT}")
        if not HEX64.match(str(need(rep, "script_sha256", "replay"))):
            raise ResultsError("replay.script_sha256 must be a 64-hex sha256")
    check_bundle(R, sample, computed)
    F = {"sample": sample, "test": test, "rows": rows, "decision": computed, "omitted": omitted, "coverage": notes,
         "season_notes": {sid: dict(per) for sid, per in season_notes.items()}}
    check_analyses(R, F)
    return F


def check_bundle(R, sample, decision):
    """The ingest's ``bundle`` block: required for real results and consistent with the sections it produced."""
    B = R.get("bundle")
    if B is None:
        if not sample:
            raise ResultsError("real results are read only from a verified results bundle (ingest_results.py); "
                               "this file has no bundle block")
        return
    if not isinstance(B, dict) or B.get("version") != BUNDLE_VERSION:
        raise ResultsError(f"bundle.version must be '{BUNDLE_VERSION}'")
    kind = "synthetic-dry-run" if sample else "study"
    if B.get("kind") != kind:
        raise ResultsError(f"bundle.kind must be '{kind}' for {'sample' if sample else 'real'} results")
    if (B.get("decision") or {}).get("category") != decision:
        raise ResultsError("bundle.decision differs from the decision the approved bar gives")
    if not isinstance(B.get("inputs"), list) or not B["inputs"]:
        raise ResultsError("bundle.inputs must list the verified input files")
    if not sample:
        prov, freeze = R["provenance"], B.get("freeze") or {}
        for ours, theirs in (("manifest_sha256", "manifest_sha256"), ("freeze_commit", "tag_commit"),
                             ("spec_sha256", "spec_sha256")):
            if prov.get(ours) != freeze.get(theirs):
                raise ResultsError(f"provenance.{ours} differs from the bundle's verified freeze")
        anchor = B.get("anchor")
        if not isinstance(anchor, dict) or (anchor.get("tag_commit"), anchor.get("manifest_sha256"),
                                            anchor.get("ledger_sha256")) != (freeze.get("tag_commit"),
                                                                             freeze.get("manifest_sha256"),
                                                                             B.get("ledger_sha256")):
            raise ResultsError("bundle.anchor (the git anchor of a study bundle) is missing or differs from the "
                               "bundle's verified freeze and ledger")
        receipts = {r.get("season"): r.get("receipt_sha256") for r in prov.get("receipts", [])}
        for item in B["inputs"]:
            if not (isinstance(item, dict) and HEX64.match(str(item.get("sha256")))):
                raise ResultsError("bundle.inputs entries need a 64-hex sha256")
        for season, sha in receipts.items():
            if sha is None:
                continue
            if not any(i.get("role") == f"runner:{season}" and i.get("path") == "receipt.json" and i.get("sha256") == sha
                       for i in B["inputs"]):
                raise ResultsError(f"provenance receipt of {season} is not a verified bundle input")


def check_analyses(R, F):
    """Declared names of the secondary analyses A-P (docs/FOUL_PREDICTOR_SPEC.md, Section 10)."""
    test, omitted = F["test"], F["omitted"]

    def present(sid):
        return sid not in omitted

    if present("groups"):
        exactly([need(r, "group", "ablation.rows[]") for r in items(need(R["ablation"], "rows", "ablation"),
                                                                     "ablation.rows")], MAIN_GROUPS, "A: ablation groups")
        exactly(need(R["add_one"], "context_groups", "add_one"), CONTEXT_GROUPS, "B: add_one.context_groups",
                ordered=True)
        exactly([need(r, "group", "add_one.rows[]") for r in items(need(R["add_one"], "rows", "add_one"),
                                                                    "add_one.rows")], ADDED_GROUPS,
                "B: add_one groups (each of the other nine main groups)")
        exactly([need(r, "group", "permutation.rows[]") for r in items(need(R["permutation"], "rows", "permutation"),
                                                                        "permutation.rows")], MAIN_GROUPS,
                "C: permutation groups")
        c_failed = all(not r.get("per_season") for r in R["permutation"]["rows"]) and all_noted(F, "groups")
        if need(R["permutation"], "repeats", "permutation") != PERMUTATION_REPEATS and not (
                c_failed and R["permutation"]["repeats"] is None):
            raise ResultsError(f"C: permutation.repeats must be {PERMUTATION_REPEATS}")
    if present("models"):
        exactly([need(r, "id", "models.rows[]") for r in items(need(R["models"], "rows", "models"), "models.rows")],
                MODELS, "F: models.rows ids")
        exactly([(need(p, "model", "models.paired[]"), need(p, "versus", "models.paired[]"))
                 for p in items(need(R["models"], "paired", "models"), "models.paired")], PAIRED,
                "F: models.paired (model, versus)")
    if present("where"):
        for g in items(need(R["where"], "groups", "where"), "where.groups"):
            for r in items(need(g, "rows", "where.groups[]"), "where.groups[].rows"):
                if need(r, "subset", "where.rows[]") not in WHERE_SUBSETS:
                    raise ResultsError(f"G: where subset '{r['subset']}' is not 'overall' or one of "
                                       f"foul_spec.SUBSETS {list(SUBSETS)} (bar_contract.json)")
    if present("attribution"):
        shap_out = withheld_seasons(R["shap"], "shap", test)
        pdp_out = withheld_seasons(R["pdp"], "pdp", test)
        if not set(shap_out) <= set(pdp_out):
            raise ResultsError("E: partial dependence is withheld for every season whose SHAP values are withheld")
        int_out = withheld_seasons(R["interactions"], "interactions", test)
        for key, out in (("shap", shap_out), ("pdp", pdp_out)):
            entries = [p for f in R[key].get("features", []) for p in f.get("per_season" if key == "shap" else "curves", [])]
            if any(p.get("season") in out for p in entries):
                raise ResultsError(f"{key}: a withheld season carries no values")
        pairs = items(need(R["interactions"], "pairs", "interactions"), "interactions.pairs") if \
            len(int_out) < len(test) else R["interactions"].get("pairs", [])
        declared = {frozenset(p) for p in DECLARED_PAIRS}
        seen, per_season_top = [], {}
        for p in pairs:
            pr = need(p, "pair", "interactions.pairs[]")
            if not (isinstance(pr, list) and len(pr) == 2 and all(isinstance(x, str) for x in pr) and pr[0] != pr[1]):
                raise ResultsError(f"D: interaction pair must name two different features, got {pr!r}")
            key = frozenset(pr)
            if key in seen:
                raise ResultsError(f"D: interaction pair {pr} is listed twice")
            seen.append(key)
            if bool(p.get("declared")) != (key in declared):
                raise ResultsError(f"D: pair {pr} has declared={p.get('declared')!r}; the declared pairs are "
                                   f"{[list(x) for x in DECLARED_PAIRS]}")
            for q in p.get("per_season", []):
                if q.get("season") in int_out:
                    raise ResultsError("interactions: a withheld season carries no values")
                if key not in declared:
                    per_season_top[q.get("season")] = per_season_top.get(q.get("season"), 0) + 1
        if len(int_out) < len(test) and {k for k in seen if k in declared} != declared:
            raise ResultsError(f"D: interactions must report every declared pair {[list(x) for x in DECLARED_PAIRS]}")
        if any(n > SHAP_TOP_PAIRS for n in per_season_top.values()):
            raise ResultsError(f"D: at most the top {SHAP_TOP_PAIRS} other pairs per test season")
        counts = {}
        for f in R["pdp"].get("features", []):
            for c in f.get("curves", []):
                counts[c.get("season")] = counts.get(c.get("season"), 0) + 1
        if any(n > PD_TOP_FEATURES for n in counts.values()):
            raise ResultsError(f"E: partial dependence covers the top {PD_TOP_FEATURES} features per test season")
    if present("types"):
        targets = [need(r, "target", "foul_types.rows[]") for r in items(need(R["foul_types"], "rows", "foul_types"),
                                                                        "foul_types.rows")]
        if len(targets) != len(set(targets)) or not set(SECONDARY_TARGETS) <= set(targets) <= set(TYPE_TARGETS):
            raise ResultsError(f"H: foul_types targets must be {list(SECONDARY_TARGETS)} (optionally y_any), got {targets}")
    if present("players"):
        roles = [need(g, "role", "players.groups[]") for g in items(need(R["players"], "groups", "players"),
                                                                    "players.groups")]
        exactly(roles, PLAYER_ROLES, "I: players.groups roles")
        reads = items(need(R["players"], "reads", "players"), "players.reads")
        exactly(sorted({need(r, "read", "players.reads[]") for r in reads}), sorted(PLAYER_READS), "I: players.reads")
        for name, (features, _, _) in PLAYER_READS.items():
            exactly([need(r, "feature", "players.reads[]") for r in reads if r["read"] == name], features,
                    f"I: features of the {name} read")
    if present("crowd"):
        fits = items(need(R["crowd"], "l2m_fits", "crowd"), "crowd.l2m_fits")
        exactly([f.get("season") for f in fits], [None, *test], "K: crowd.l2m_fits seasons (pooled training = null)",
                ordered=True)
        if withheld_of_missing(fits[-1]) is None:
            raise ResultsError(f"K: the {test[-1]} L2M fit is reported as missing (no L2M attendance), not fitted")
        for f in fits:
            if withheld_of_missing(f) is not None:
                if f.get("terms"):
                    raise ResultsError("K: a missing L2M fit carries no terms")
                continue
            names = [need(t, "term", "crowd.l2m_fits[].terms[]") for t in items(need(f, "terms", "crowd.l2m_fits[]"),
                                                                              "crowd.l2m_fits[].terms")]
            dropped = [need(t, "term", "dropped_terms[]") for t in f.get("dropped_terms", [])]
            if any("empty" in n.lower() for n in names + dropped):
                raise ResultsError("K: there is no empty-arena term (empty_arena was dropped; the empty-arena question "
                                   "is answered only by the all-games season contrast)")
            exactly(names + dropped, L2M_TERMS, "K: L2M terms (fitted plus dropped)")
        need(R["crowd"], "season_contrast", "crowd")
    if present("history"):
        models = items(need(R["history"], "models", "history"), "history.models")
        exactly([need(m, "model", "history.models[]") for m in models], HISTORY_MODELS, "L: history models")
        rows_by_fit = {}
        for m in models:
            for f in items(need(m, "fits", m["model"]), f"history[{m['model']}].fits"):
                names = [need(t, "term", "history terms[]") for t in items(need(f, "terms", m["model"]),
                                                                           f"history[{m['model']}].terms")]
                dropped = [need(t, "term", "dropped_terms[]") for t in f.get("dropped_terms", [])]
                exactly(names + dropped, HISTORY_MODELS[m["model"]],
                        f"L: terms of the {m['model']} model (fitted plus dropped)")
                rows_by_fit.setdefault(need(f, "season", "history fit"), set()).add(f.get("rows"))
        if any(len(v) != 1 for v in rows_by_fit.values()):
            raise ResultsError("L: both history models use the same rows in each fit set")
    if present("calibration"):
        for r in items(need(need(R["calibration"], "classification", "calibration"), "rows", "classification"),
                       "classification.rows"):
            if need(r, "subset", "classification.rows[]") not in CLASSIFICATION_SUBSETS:
                raise ResultsError(f"N: classification subset must be one of {list(CLASSIFICATION_SUBSETS)}")


def withheld_of_missing(fit):
    """A K fit set reported as missing: ``{"missing": "<reason>"}``."""
    return text(fit["missing"], "crowd.l2m_fits[].missing") if isinstance(fit, dict) and fit.get("missing") else None


def verify_tag(tag, commit, repo) -> None:
    """Real results only: the freeze tag must exist locally and on origin, and point at the declared commit.
    The local check runs first, so a missing or wrong local tag is refused without contacting origin."""
    try:
        got = subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"],
                             capture_output=True, text=True, check=False)
        if got.returncode != 0:
            raise ResultsError(f"freeze tag '{tag}' does not exist in {repo}")
        if got.stdout.strip() != commit:
            raise ResultsError(f"freeze tag '{tag}' points at {got.stdout.strip()}, not {commit}")
        remote = subprocess.run(["git", "-C", str(repo), "ls-remote", "--tags", "origin", f"refs/tags/{tag}",
                                 f"refs/tags/{tag}^{{}}"], capture_output=True, text=True, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:  # git missing or the remote unreachable
        raise ResultsError(f"cannot verify freeze tag: {exc}") from exc
    refs = dict(line.split("\t")[::-1] for line in remote.stdout.splitlines() if "\t" in line)
    on_origin = refs.get(f"refs/tags/{tag}^{{}}", refs.get(f"refs/tags/{tag}"))
    if remote.returncode != 0 or on_origin != commit:
        raise ResultsError(f"freeze tag '{tag}' is not on origin at {commit}")


# ----------------------------------------------------------------------------- sections

def section(sid, title, dek, body, F) -> str:
    """One section; a season whose step failed or was withheld (meta.withheld_seasons) is named with its reason,
    and the other season's values are still shown."""
    stamp = f'<p class="smp">{SAMPLE_LABEL}</p>' if F["sample"] else ""
    dek_html = f'<p class="dek">{dek}</p>' if dek else ""
    held = "".join(withheld_html(f"{season} results of this section", why[:1].upper() + why[1:])
                   for season, why in F.get("season_notes", {}).get(sid, {}).items())
    return (f'<section class="band" id="{sid}"><div class="wrap">{stamp}<h2>{esc(title)}</h2>{dek_html}{held}{body}'
            "</div></section>")


def per_season(lst, where, test, *, allow_empty=False):
    """Rows keyed by season, test seasons first. Empty only with ``allow_empty`` (every season's reason recorded)."""
    rows = {need(x, "season", where): x for x in (lst if allow_empty and lst == [] else items(lst, where))}
    return [rows[s] for s in test if s in rows] + [x for s, x in rows.items() if s not in test]


def all_noted(F, sid) -> bool:
    """Every test season of the section has a recorded reason (meta.withheld_seasons), so an empty list is explained."""
    return set(F["test"]) <= set(F.get("season_notes", {}).get(sid, {}))


def coverage_html(F) -> str:
    """The declared coverage note of every test season that has one (2025-26 playoffs gap)."""
    return "".join(f'<p class="note coverage" role="note"><b>{esc(label)} coverage.</b> {esc(note)}</p>'
                   for label, note in F["coverage"].items())


def withheld_html(label, why) -> str:
    """A withheld result: shown with its reason, never as a number or zero."""
    return f'<p class="note withheld" role="note"><b>{esc(label)}: withheld.</b> {esc(why)}</p>'


def wh_cell(why) -> str:
    return f'<span class="wh" title="{esc(why)}">Withheld</span>'


def withheld_notes(out, what="") -> str:
    """Notes for an optional ``withheld`` map {season: reason}."""
    return "".join(withheld_html(f"{season}{what}", why) for season, why in out.items())


ERA_NOTE = ("The rule-era indicators (era_2021, era_2022, era_2024b) are constant on every test row: their attributions "
            "are a level the model learned from training rows, not information that separates test possessions.")


def limits_html(F) -> str:
    """The limits a reader needs next to the decision (paper Section 7.4)."""
    last = F["test"][-1]
    unseen = "the prospective season" if F["sample"] else "2026-27"  # a sample page carries no real season label
    return ('<p class="note" role="note"><b>Limits.</b> Both test seasons had earlier, recorded exposure before this '
            "study scored them (earlier project analyses, and season-level foul rates and aggregate playoff foul "
            "counts seen during this study; paper Section 7.4, item 1). The bar and the specification were fixed before "
            f"scoring, but these are not untouched data: {unseen} is the only unseen season, and it is the "
            "pre-registered prospective test. Every interval is a whole-game bootstrap interval conditional on the "
            "fitted models (refit noise is not included). Only analysis A has a declared multiplicity correction (Holm); "
            "the other intervals are per contrast and unadjusted, so a few will exclude zero by chance. Training crews "
            f"are almost all pre-game assignments, while {esc(last)} crews are measured from play-by-play (recorded "
            f"calls). {ERA_NOTE}</p>")


def hero(R, F, C) -> str:
    rows, dec = F["rows"], F["decision"]
    meta = R["meta"]
    spec = esc(R.get("provenance", {}).get("spec_id", meta.get("spec_id", "foul-predictor-v1")))
    stamp = f'<p class="smp">{SAMPLE_LABEL}</p>' if F["sample"] else ""
    out = [f"{stamp}<h1>{esc(HEADLINES[dec])}</h1>",
           '<div class="hgrid"><div>',
           f'<p class="dek">Retrospective held-out evaluation of <code>{spec}</code>: which information available at '
           f"possession start predicts a called defensive foul. Each test season (regular season plus playoffs) was "
           f"scored once by the frozen model. The model predicts recorded calls, not whether a call was correct.</p>",
           coverage_html(F),
           f'<p class="badge">Decision: {esc(DECISION_NAMES[dec])}</p>',
           limits_html(F)]
    out += [withheld_html(f"{s['season']} comparison", s["withheld"]) for s in rows if s["withheld"]]
    if dec == WITHHELD:
        out.append('<p class="note">Withheld is not one of the four decision categories. The other season\'s '
                   "conditions are still reported.</p>")
    ent = []
    for s in rows:
        if s["withheld"]:
            ent.append(("Withheld", f"Bar conditions, {s['season']}", "<small>Comparison with the reference withheld</small>"))
            continue
        extra = (f"<small>{flag(s['prac'], 'Skill at or above 0.02', 'Skill below 0.02')}</small>"
                 f"<small>{flag(s['stat'], 'Interval below 0', 'Interval reaches 0')}</small>")
        ent.append((fedge(s["mcf"], 4, BAR_MCFADDEN, below=False), f"McFadden skill, {s['season']}", extra))
    out.append(tiles(ent))
    out.append('<p class="note">Bar: skill at least 0.02 over the pooled training base rate, and the 95% whole-game '
               "bootstrap interval of the per-possession log-loss difference against the frozen context logistic "
               "entirely below 0, in each test season.</p></div><div>")
    shown = [s for s in rows if not s["withheld"]]
    if shown:
        skill_rows = [{"label": s["season"], "items": [
            {"cls": C.cls(s["season"]), "name": "Main model", "est": s["mcf"], "note": "model"},
            {"cls": C.cls(s["season"]), "name": "Context reference", "est": s["mcf_ref"], "hollow": True, "note": "reference"}]}
            for s in shown]
        out.append("<h3>Skill against the bar</h3>")
        out.append(forest(skill_rows, d=4, zero=True, refs=[(BAR_MCFADDEN, "Bar 0.02")], label="McFadden skill by test season", keys=False,
                          caption="Filled: main model. Hollow: frozen context logistic reference."))
        diff_rows = [{"label": s["season"], "items": [{"cls": C.cls(s["season"]), "name": s["season"], "est": s["dll"], "ci": s["ci"]}]} for s in shown]
        out.append("<h3>Log-loss difference against the reference</h3>")
        out.append(forest(diff_rows, d=4, label="Paired log-loss difference", keys=False,
                          caption="Model minus reference, mean per possession, with the 95% whole-game bootstrap interval "
                                  "(2,000 resamples). Left of zero: the model predicts better."))
    out += [withheld_html(f"{s['season']} comparison", s["withheld"]) for s in rows if s["withheld"]]
    out.append("</div></div>")
    return "".join(out)


def sec_bar(R, F, C) -> str:
    bar, rows = R["bar"], F["rows"]
    head = ["Metric"] + [s["season"] for s in rows]

    def cmp(s, value):  # a withheld comparison shows "Withheld", never a number or zero
        return wh_cell(s["withheld"]) if s["withheld"] else value

    def g(key, d=3, w="bar"):
        return [cmp(s, esc(fx(num(s["raw"].get(key), f"{w}.{key}", none=True), d))) if key in WITHHELD_EXCLUDES
                else esc(fx(num(s["raw"].get(key), f"{w}.{key}", none=True), d)) for s in rows]

    def gci(key, d=4):
        return [cmp(s, esc(fci(ci(s["raw"].get(key), f"bar.{key}", none=True), d))) for s in rows]

    body = [
        ["Games"] + [esc(fint(s["games"])) for s in rows],
        ["Possessions"] + [esc(fint(s["possessions"])) for s in rows],
        ["McFadden skill, main model"] + [esc(fedge(s["mcf"], 4, BAR_MCFADDEN, below=False)) for s in rows],
        ["McFadden skill, reference"] + [esc(fx(s["mcf_ref"], 4)) for s in rows],
        ["Log-loss difference, model − reference"] + [cmp(s, esc(fx(s["dll"], 5))) for s in rows],
        ["95% interval"] + [cmp(s, esc(fci_bar(s["ci"], 5))) for s in rows],
        ["Statistical condition"] + [cmp(s, flag(s["stat"])) for s in rows],
        ["Practical condition"] + [cmp(s, flag(s["prac"])) for s in rows],
        ["ROC AUC, main model"] + g("auc"),
        ["ROC AUC, reference"] + g("auc_reference"),
        ["AUC difference"] + g("delta_auc", 4),
        ["AUC difference, 95% interval"] + gci("delta_auc_ci95"),
        ["DeLong p (sensitivity)"] + [cmp(s, esc(fp(num(s["raw"].get("delong_p"), "bar.delong_p", none=True))))
                                      for s in rows],
        ["PR AUC"] + g("pr_auc"),
        ["Brier skill"] + g("brier_skill", 4),
        ["Calibration slope"] + g("calibration_slope"),
        ["Calibration intercept"] + g("calibration_intercept"),
    ]
    rules = "".join(f'<li class="{"on" if k == F["decision"] else ""}">{esc(v)}</li>' for k, v in RULES.items())
    base = num(bar.get("base_rate_training"), "bar.base_rate_training", none=True)
    dek = ("Primary metric: McFadden skill, 1 − LL(model) / LL(base), where the base is a constant prediction "
           f"equal to the pooled training-season foul rate ({esc(fx(base, 4))}). Secondary metrics are reported, not pass/fail.")
    body_html = (table(head, body) + "".join(withheld_html(f"{s['season']} comparison", s["withheld"])
                                             for s in rows if s["withheld"])
                 + coverage_html(F) + '<h3>Decision rule</h3><ol class="rules">' + rules + "</ol>")
    body_html += ('<p class="note">The highlighted rule is the one this page\'s numbers satisfy; the builder recomputes '
                  "it and refuses a mismatch, including a category when a season's comparison is withheld and "
                  "<i>withheld</i> when none is.</p>")
    return section("bar", "Bar test, season by season", dek, body_html, F)


def sec_models(R, F, C) -> str:
    m = R["model"]
    cfg = m.get("config", {})
    cfg_txt = ", ".join(f"{k} {v}" for k, v in cfg.items()) if isinstance(cfg, dict) else str(cfg)
    sel = [
        ("Chosen family", esc(text(need(m, "family", "model"), "model.family"))),
        ("Configuration", esc(cfg_txt or DASH)),
        ("Iterations (from tuning fold)", esc(fint(m.get("best_iteration")))),
        ("Tuning fold", esc(m.get("tuning_season", DASH))),
        *([("Tuning log loss", esc(fx(num(m.get("tuning_logloss"), "model.tuning_logloss"), 5)))]
          if m.get("tuning_logloss") is not None else []),
        ("Tuning calibration slope", esc(fx(num(m.get("tuning_calibration_slope"), "model.tuning_calibration_slope", none=True), 3))),
        ("Platt scaling applied", "Yes" if m.get("platt_applied") else "No"),
    ]
    sel_html = '<dl class="kv">' + "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in sel) + "</dl>"
    mrows = sorted(items(need(R["models"], "rows", "models"), "models.rows"), key=lambda r: list(MODELS).index(r["id"]))
    names = {r["id"]: text(r.get("name") or MODELS[r["id"]][1], f"models[{r['id']}].name") for r in mrows}
    skill, delta, trows, notes = [], [], [], []
    for r in mrows:
        mid, name = r["id"], names[r["id"]]
        kind = MODELS[mid][0]
        why = withheld_of(r, f"models[{mid}]")
        if why is not None:
            if r.get("per_season"):
                raise ResultsError(f"models[{mid}]: a withheld model carries no values")
            notes.append(withheld_html(name, why))
            trows.append([esc(name), esc(kind), esc("all")] + [wh_cell(why)] * 5)
            continue
        its, dits = [], []
        for p in per_season(need(r, "per_season", name), name, F["test"]):
            w = f"models[{mid}][{p['season']}]"
            pwhy = withheld_of(p, w)
            if pwhy is not None:
                notes.append(withheld_html(f"{name}, {p['season']}", pwhy))
                trows.append([esc(name), esc(kind), esc(p["season"])] + [wh_cell(pwhy)] * 5)
                continue
            mc = num(need(p, "mcfadden", w), w + ".mcfadden")
            auc = num(p.get("auc"), w + ".auc", none=True)
            its.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": mc, "note": f"AUC {fx(auc, 3)}"})
            dl = num(p.get("delta_logloss"), w + ".delta_logloss", none=True)
            dci = ci(p.get("delta_logloss_ci95"), w + ".delta_logloss_ci95", none=True)
            if mid == "reference" and (dl is not None or dci is not None):
                raise ResultsError(f"{w}: the reference is not compared with itself")
            if dl is not None:
                dits.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": dl, "ci": dci})
            stat = flag(dci[1] < 0) if dci else DASH
            trows.append([esc(name), esc(kind), esc(p["season"]), esc(fx(mc, 4)), esc(fx(auc, 3)),
                          esc(fx(dl, 5)) + " " + esc(fci(dci, 5)), stat, flag(mc >= BAR_MCFADDEN)])
        if its:
            skill.append({"label": name, "sub": kind, "items": its})
        if dits:
            delta.append({"label": name, "sub": kind, "items": dits})
    paired = []
    for p in sorted(R["models"]["paired"], key=lambda p: PAIRED.index((p["model"], p["versus"]))):
        lab = f"{names[p['model']]} − {names[p['versus']]}"
        its = []
        for q in per_season(need(p, "per_season", lab), lab, F["test"]):
            w = f"models.paired[{p['model']} - {p['versus']}][{q['season']}]"
            qwhy = withheld_of(q, w)
            if qwhy is not None:
                notes.append(withheld_html(f"{lab}, {q['season']}", qwhy))
                continue
            its.append({"cls": C.cls(q["season"]), "name": C.legend_name(q["season"]),
                        "est": num(need(q, "delta_logloss", w), w + ".delta_logloss"), "ci": ci(need(q, "ci95", w), w + ".ci95")})
        if its:
            paired.append({"label": lab, "sub": f"{p['model']} − {p['versus']}", "items": its})
    body = sel_html
    if skill:
        body += "<h3>Held-out skill by model family</h3>" + forest(
            skill, d=4, refs=[(BAR_MCFADDEN, "Bar 0.02")], label="McFadden skill by model",
            caption="Every family and network scored on identical test rows with raw probabilities. Value column adds ROC AUC.")
    if delta:
        body += "<h3>Each family and network against the context reference</h3>" + forest(
            delta, d=4, label="Log-loss difference against reference",
            caption="Model minus reference, per possession, with 95% whole-game bootstrap intervals from the primary draw "
                    "matrix. Left of zero is better.")
    if paired:
        body += "<h3>Declared paired comparisons</h3>" + forest(
            paired, d=4, label="Paired comparisons",
            caption="Fused network minus the hand-built-features network: does raw event history add information beyond "
                    "the hand-built features? Fused network minus main model: does it beat the pre-selected main model? "
                    "Primary draw matrix, 95% intervals, raw probabilities. Left of zero: the first-named model is better.")
    body += "".join(notes)
    body += numbers(table(["Model", "Kind", "Season", "McFadden", "ROC AUC", "Δ vs reference [95%]",
                           "Statistical condition (descriptive)", "Practical condition (descriptive)"], trows, stack=True),
                    "All families, with their bar conditions (descriptive only)")
    dek = ("Analysis F. The tuning fold chose the learner, iterations and calibration; test seasons were not used for any "
           "choice. The decision category comes only from the pre-selected main model in the bar test; every other "
           "family's bar conditions are descriptive and never change it.")
    return section("models", "Model families on identical rows", dek, body, F)


def sec_where(R, F, C) -> str:
    groups = items(need(R["where"], "groups", "where"), "where.groups")
    body = []
    for g in groups:
        gt = text(need(g, "title", "where.groups[]"), "where.groups[].title")
        by_subset, trows = {}, []
        for r in items(need(g, "rows", gt), gt):
            w = f"where[{gt}]"
            sub = r["subset"]
            lab = SUBSET_LABELS[sub]
            season = text(need(r, "season", w), w + ".season")
            src = text(need(r, "source", w), w + ".source")
            mtb = num(need(r, "mcfadden_train_base", w), w + ".mcfadden_train_base")
            msb = num(r.get("mcfadden_subset_base"), w + ".mcfadden_subset_base", none=True)
            mref = num(r.get("mcfadden_reference"), w + ".mcfadden_reference", none=True)
            auc = num(r.get("auc"), w + ".auc", none=True)
            dl = num(r.get("delta_logloss"), w + ".delta_logloss", none=True)
            dci = ci(r.get("delta_logloss_ci95"), w + ".delta_logloss_ci95", none=True)
            by_subset.setdefault(lab, []).append({"cls": C.cls(season), "name": C.legend_name(season), "est": mtb,
                                                  "note": "" if season in F["test"] else f"({season}, {src})"})
            trows.append([f"{esc(lab)} <code>{esc(sub)}</code>", esc(season), esc(src), esc(fx(mtb, 4)), esc(fx(msb, 4)),
                          esc(fx(mref, 4)), esc(fx(auc, 3)), esc(fx(dl, 5)) + " " + esc(fci(dci, 5)),
                          esc(fint(r.get("possessions")))])
        frows = [{"label": k, "items": v} for k, v in by_subset.items()]
        body.append(f"<h3>{esc(gt)}</h3>" + forest(frows, d=4, bars=True, refs=[(BAR_MCFADDEN, "Bar 0.02")],
                                                    label=f"McFadden skill, {gt}"))
        body.append(numbers(table(["Subset", "Season", "Source", "McFadden (training base)", "McFadden (training subset base)",
                                   "Reference McFadden (training base)", "ROC AUC", "Δ vs reference [95%]", "Possessions"],
                                  trows, stack=True),
                            "All metrics, including skill against the training base rate of the same subset"))
    dek = ("Analysis G. Main-model skill within the declared subsets (foul_spec.SUBSETS) and each season as a whole, "
           "against the pooled training base rate. Both test seasons lie wholly in the last rule era. Training-season rows "
           "come from the 5-fold out-of-fold predictions (the reference fitted on the same folds) and are labelled "
           f"“{esc(C.other_name)}”.")
    return section("where", "Where predictability lives", dek, "".join(body), F)


def sec_groups(R, F, C) -> str:
    def grp_rows(rows, where, keys):
        out, means = [], []
        for r in items(rows, where):
            gname = text(need(r, "group", where), where + ".group")
            its = []
            for p in per_season(need(r, "per_season", gname), f"{where}[{gname}]", F["test"],
                                allow_empty=all_noted(F, "groups")):
                w = f"{where}[{gname}][{p['season']}]"
                it = {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
                      "est": num(need(p, keys[0], w), w + "." + keys[0])}
                if "ci95" in keys:
                    it["ci"] = ci(need(p, "ci95", w), w + ".ci95")
                if "ci995" in keys:
                    it["ci2"] = ci(need(p, "ci995", w), w + ".ci995")
                    if not (it["ci2"][0] <= it["ci"][0] and it["ci"][1] <= it["ci2"][1]):
                        raise ResultsError(f"{w}: the 99.5% interval must contain the 95% interval")
                    ph = num(need(p, "p_holm", w), w + ".p_holm")
                    if not 0 <= ph <= 1:
                        raise ResultsError(f"{w}.p_holm must lie in [0, 1]")
                    it["note"] = "p(Holm) " + ("<0.001" if ph < 0.001 else fx(ph, 3))
                if "sd" in keys:
                    sd = num(need(p, "sd", w), w + ".sd")
                    it.update(ci=(it["est"] - sd, it["est"] + sd), hide_ci=True, note=f"SD {fx(sd, 5)}")
                its.append(it)
            if not its:   # this analysis failed in every season; the reasons are shown at the top of the section
                continue
            out.append({"label": gname, "items": its})
            # A claim needs the interval above 0 in every test season, so a missing season never makes one.
            clear = len(its) == len(F["test"]) and all(i.get("ci") is not None and not i.get("hide_ci")
                                                       and i["ci"][0] > 0 for i in its)
            means.append((sum(i["est"] for i in its) / len(its), gname, clear))
        return out, means

    abl, abl_m = grp_rows(need(R["ablation"], "rows", "ablation"), "ablation", ["delta_logloss", "ci95", "ci995"])
    add, add_m = grp_rows(need(R["add_one"], "rows", "add_one"), "add_one", ["delta_logloss", "ci95"])
    per, _ = grp_rows(need(R["permutation"], "rows", "permutation"), "permutation", ["mean", "sd"])
    abl.sort(key=lambda r: -max(i["est"] for i in r["items"]))
    add.sort(key=lambda r: min(i["est"] for i in r["items"]))
    per.sort(key=lambda r: -max(i["est"] for i in r["items"]))
    ctx = " + ".join(R["add_one"]["context_groups"])
    reps = R["permutation"]["repeats"]
    none = '<p class="note">No values in any test season; the reasons are given above.</p>'
    body = ("<h3>A. Drop one group and refit</h3>" + (forest(
        abl, d=5, label="Drop-group ablation",
        caption="Mean[log loss without the group − log loss of the full model] per possession. Thick: 95% interval; thin: "
                "99.5% interval (primary draw matrix); two-sided bootstrap p values Holm-adjusted across the 11 groups "
                "within each season. Right of zero: removing the group made held-out predictions worse, so the group "
                "carries information the others do not replace.") if abl else none)
            + "<h3>B. Add one group to the context model</h3>" + (forest(
        add, d=5, label="Context plus one group",
        caption=f"Context ({esc(ctx)}) plus each of the other nine groups singly, minus context only, with 95% intervals. "
                "Left of zero: the group improves on context.") if add else none)
            + "<h3>C. Grouped permutation importance</h3>" + (forest(
        per, d=5, bars=True, label="Permutation importance",
        caption=f"Increase in log loss when a group's columns are permuted together on the test season; mean of {esc(reps)} "
                "repeats, whisker ±1 SD over the repeats. Descriptive: permuting correlated features creates unrealistic rows.")
        if per else none))
    clear = [m for m in abl_m if m[2]]
    top = max(clear)[1] if clear else None
    # A claim only when the group's 95% interval lies above 0 in every test season; otherwise a neutral title.
    title = (f"Dropping {top} costs the most held-out log loss (95% interval above 0 in both seasons)" if top
             else "Feature groups: drop-group refits")
    return section("groups", title, "Which declared feature groups carry held-out information, by three complementary measures (analyses A, B and C).", body, F)


def curve_series(c, cats, where, C):
    """One season's partial-dependence curve. The band is the 10th-90th percentile of centred ICE curves,
    anchored at the curve's first grid value (centred ICE is 0 there, and its mean is pd - pd[0])."""
    xs = [num(v, where + ".x") for v in items(need(c, "x", where), where + ".x")]
    pd = [num(v, where + ".pd") for v in items(need(c, "pd", where), where + ".pd")]
    ice = {q: [num(v, f"{where}.ice_centred_{q}") for v in items(need(c, f"ice_centred_{q}", where), f"{where}.ice_centred_{q}")]
           for q in ("p10", "p50", "p90")}
    if len(pd) != len(xs) or any(len(v) != len(xs) for v in ice.values()):
        raise ResultsError(f"{where}: x, pd and centred ICE arrays differ in length")
    if any(not (ice["p10"][i] <= ice["p50"][i] <= ice["p90"][i]) for i in range(len(xs))):
        raise ResultsError(f"{where}: centred ICE quantiles out of order")
    if cats and xs != list(range(len(cats))):
        raise ResultsError(f"{where}: a categorical feature's x must be 0..k-1 indexing its categories")
    missing_pd = num(c.get("pd_missing"), where + ".pd_missing", none=True)
    lo = [pd[0] + v for v in ice["p10"]]
    hi = [pd[0] + v for v in ice["p90"]]
    s = {"cls": C.cls(c["season"]), "name": C.legend_name(c["season"]), "pts": list(zip(xs, pd)), "line": not cats,
         "band" if not cats else "whisk": list(zip(xs, lo, hi))}
    return s, xs, pd, ice, missing_pd


def pdp_panel(name, x_label, cats, curves, where, F, C):
    """(panel html, numbers table html) for one feature's partial-dependence curves by season."""
    series, trows, cat_rows, missing = [], [], {}, []
    for c in per_season(curves, where, F["test"]):
        w = f"{where}[{c['season']}]"
        s, xs, pd, ice, mpd = curve_series(c, cats, w, C)
        series.append(s)
        if mpd is not None:
            missing.append(f"{c['season']} {fx(mpd, 4)}")
        for i, x in enumerate(xs if cats else []):
            cat_rows.setdefault(cats[i], []).append({"cls": s["cls"], "name": s["name"], "est": pd[i],
                                                     "ci": (s["whisk"][i][1], s["whisk"][i][2])})
        for i, x in enumerate(xs):
            trows.append([esc(c["season"]), esc(cats[i] if cats else fx(x, 2)), esc(fx(pd[i], 4))]
                         + [esc(fx(ice[q][i], 4)) for q in ("p10", "p50", "p90")])
        if mpd is not None:
            trows.append([esc(c["season"]), "Missing (separate value)", esc(fx(mpd, 4)), DASH, DASH, DASH])
    if cats:
        chart = forest([{"label": k, "items": v} for k, v in cat_rows.items()], d=3, zero=False, keys=False,
                       label=f"Partial dependence, {name}")
        chart += f'<p class="note">{esc(x_label)}; predicted probability.</p>'
    else:
        chart = linechart(series, xlab=x_label, ylab="Predicted probability", h=170, dy=4,
                          label=f"Partial dependence, {name}", keys=False, hit=True)
    if missing:
        chart += f'<p class="note">Feature set to missing in every row (not on the curve): {esc("; ".join(missing))}.</p>'
    tab = table(["Season", "Value", "Partial dependence", "Centred ICE 10th pct", "Centred ICE 50th pct",
                 "Centred ICE 90th pct"], trows)
    return chart, tab


ICE_NOTE = ("Band or bar: 10th to 90th percentile of centred ICE curves (each individual curve minus its value at the "
            "first grid point), drawn from the curve's first grid value. A feature's missing value is reported "
            "separately, never on the curve.")


def sample_text(block) -> str:
    """The sample an analysis used: one size per test season when they agree, else each season's size."""
    common, per = block.get("sample_size"), block.get("sample_rows") or {}
    if common is not None:
        return f"a fixed {fint(common)}-possession sample per test season"
    if per:
        return "per-season samples (" + ", ".join(f"{s}: {fint(n)}" for s, n in per.items()) + " possessions)"
    return "a fixed sample per test season"


def sec_attribution(R, F, C) -> str:
    shap_out = withheld_seasons(R["shap"], "shap", F["test"])
    int_out = withheld_seasons(R["interactions"], "interactions", F["test"])
    pdp_out = withheld_seasons(R["pdp"], "pdp", F["test"])
    feats = []
    for f in R["shap"].get("features", []) if len(shap_out) == len(F["test"]) else items(need(R["shap"], "features", "shap"), "shap.features"):
        name = text(need(f, "feature", "shap.features[]"), "shap.features[].feature")
        its = [{"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
                "est": num(need(p, "mean_abs", name), f"shap[{name}].mean_abs")}
               for p in per_season(need(f, "per_season", name), name, F["test"])]
        feats.append({"label": name, "sub": f.get("group"), "items": its})
    feats.sort(key=lambda r: -sum(i["est"] for i in r["items"]))
    rank = {frozenset(p): i for i, p in enumerate(DECLARED_PAIRS)}
    pairs = []
    for p in R["interactions"].get("pairs", []):
        pr = p["pair"]
        lab = " × ".join(map(str, pr))
        key = frozenset(pr)
        sub = ("declared (players, I(ii))" if key == frozenset(PLAYER_PAIR) else "declared") if key in rank else "top pair by magnitude"
        its = [{"cls": C.cls(q["season"]), "name": C.legend_name(q["season"]),
                "est": num(need(q, "mean_abs", lab), f"interactions[{lab}]")}
               for q in per_season(need(p, "per_season", lab), lab, F["test"])]
        if its:
            pairs.append(({"label": lab, "sub": sub, "items": its}, rank.get(key, len(rank)), -max(i["est"] for i in its)))
    pairs = [p for p, *_ in sorted(pairs, key=lambda t: (t[1], t[2]))]
    n_shap = sample_text(R["shap"])
    n_int = sample_text(R["interactions"])
    body = "<h3>D. Mean absolute SHAP value per feature</h3>" + withheld_notes(shap_out, " SHAP values")
    if feats:
        body += forest(feats, d=4, bars=True, label="Mean absolute SHAP",
                       caption=f"Exact TreeSHAP on the main booster's raw log-odds, on {esc(n_shap)}, additivity checked. "
                               "Attribution describes the model, not causes."
                               + (f" {ERA_NOTE}" if any(str(r.get("label", "")).startswith("era_") for r in feats) else ""))
    body += "<h3>Interaction strength</h3>" + withheld_notes(int_out, " SHAP interaction values")
    if pairs:
        body += forest(pairs, d=4, bars=True, label="SHAP interaction pairs",
                       caption=f"Mean over the interaction sample ({esc(n_int)}) of |Φ<sub>jk</sub> + Φ<sub>kj</sub>| (the "
                               "pair's total interaction), log-odds scale. The five named pairs come first and are reported "
                               f"whatever their size; then the top {SHAP_TOP_PAIRS} other pairs per season."
                               + (f" {ERA_NOTE}" if any("era_" in str(r.get("label", "")) for r in pairs) else ""))
    panels, tabs = [], []
    for f in R["pdp"].get("features", []) if len(pdp_out) == len(F["test"]) else items(need(R["pdp"], "features", "pdp"), "pdp.features"):
        name = text(need(f, "feature", "pdp.features[]"), "pdp.features[].feature")
        chart, tab = pdp_panel(name, f.get("x_label", name), f.get("categories"), need(f, "curves", name), f"pdp[{name}]", F, C)
        panels.append(f"<div><h3>{esc(name)}</h3>{chart}</div>")
        tabs.append(f"<h3>{esc(name)}</h3>" + tab)
    n_pdp = sample_text(R["pdp"])
    pdp_key = legend([(C.cls(t), C.legend_name(t)) for t in F["test"] if t not in pdp_out])
    body += ("<h3>E. Partial dependence of the top features</h3>"
             + withheld_notes(pdp_out, " partial dependence (no substitute ranking when SHAP is withheld)"))
    if panels:
        body += (pdp_key + f'<div class="pdp">{"".join(panels)}</div>'
                 + f'<p class="note">Average calibrated probability as one feature is varied, top {PD_TOP_FEATURES} features '
                   f"by mean |SHAP| in the same season, on {esc(n_pdp)}. {ICE_NOTE}</p>"
                 + numbers("".join(tabs), "Partial dependence numbers"))
    top = feats[0]["label"] if feats else None
    title = f"{top} carries the largest attribution" if top else "Attribution"
    return section("attribution", title, "How the main model uses its inputs on the test seasons: SHAP attributions, interactions and partial dependence (analyses D and E).", body, F)


def sec_types(R, F, C) -> str:
    rows, trows, lists = [], [], []
    for r in sorted(R["foul_types"]["rows"], key=lambda r: TYPE_TARGETS.index(r["target"])):
        lab = text(need(r, "label", "foul_types.rows[]"), "foul_types.rows[].label")
        its, chips = [], []
        for p in per_season(need(r, "per_season", lab), lab, F["test"]):
            w = f"foul_types[{lab}][{p['season']}]"
            mc = num(need(p, "mcfadden", w), w + ".mcfadden")
            auc = num(p.get("auc"), w + ".auc", none=True)
            br = num(p.get("base_rate"), w + ".base_rate", none=True)
            its.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": mc, "note": f"AUC {fx(auc, 3)}"})
            trows.append([esc(lab), esc(p["season"]), esc(fx(mc, 4)), esc(fx(auc, 3)), esc(pct(br))])
            why = p.get("top_features_withheld")
            if why is not None:
                if p.get("top_features"):
                    raise ResultsError(f"{w}: withheld top features carry no list")
                chips.append(f"<p><b>{esc(p['season'])}</b></p>" + withheld_html("Top features", text(why, w + ".top_features_withheld")))
                continue
            top = [text(x, w + ".top_features[]") for x in items(need(p, "top_features", w), w + ".top_features")]
            if len(top) > TYPE_TOP_FEATURES:
                raise ResultsError(f"{w}: at most the top {TYPE_TOP_FEATURES} features by mean |SHAP|")
            chips.append(f"<p><b>{esc(p['season'])}</b></p><ol class=\"chips\">{''.join(f'<li>{esc(x)}</li>' for x in top)}</ol>")
        rows.append({"label": lab, "sub": r["target"], "items": its})
        lists.append(f"<div><h3>{esc(lab)}: top features by mean |SHAP|</h3>{''.join(chips)}</div>")
    body = (forest(rows, d=4, refs=[(BAR_MCFADDEN, "Bar 0.02")], label="Skill by foul type",
                   caption="Main family, hyperparameters and features, iteration count re-selected per target, raw "
                           "probabilities. Skill uses each target's own pooled training base rate.")
            + f'<div class="cols">{"".join(lists)}</div>'
            + '<p class="note">Top features: mean |SHAP| on the D sample under its additivity check; withheld if the '
              "check fails." + (f" {ERA_NOTE}" if "<li>era_" in "".join(lists) else "") + "</p>"
            + numbers(table(["Target", "Season", "McFadden", "ROC AUC", "Recorded rate"], trows, stack=True)))
    return section("types", "Shooting and non-shooting fouls", "Analysis H. Secondary targets: shooting fouls and non-shooting fouls, beside any defensive foul.", body, F)


def sec_players(R, F, C) -> str:
    P = R["players"]
    shap_out = withheld_seasons(R.get("shap", {}), "shap", F["test"]) if "attribution" not in F["omitted"] else {
        t: "SHAP output withheld (attribution section)" for t in F["test"]}
    body, reps = [], []
    for g in sorted(items(need(P, "groups", "players"), "players.groups"), key=lambda g: PLAYER_ROLES.index(g["role"])):
        lab = text(need(g, "label", "players.groups[]"), "players.groups[].label")

        def plist(key, lab=lab, g=g):
            out = []
            for p in items(need(g, key, lab), f"players[{lab}].{key}"):
                w = f"players[{lab}].{key}"
                out.append({"label": text(need(p, "name", w), w + ".name"),
                            "sub": f"{fint(p.get('possessions'))} possessions",
                            "items": [{"cls": "s0", "name": "Training-season effect",
                                       "est": num(need(p, "effect", w), w + ".effect"),
                                       "ci": ci(need(p, "ci95", w), w + ".ci95")}]})
            return out

        top, bottom = plist("top"), plist("bottom")
        rep = []
        for r in items(need(g, "replication", lab), f"players[{lab}].replication"):
            w = f"players[{lab}].replication"
            pr, sp = num(need(r, "pearson", w), w + ".pearson"), num(need(r, "spearman", w), w + ".spearman")
            if not (-1 <= pr <= 1 and -1 <= sp <= 1):
                raise ResultsError(f"{w}: correlations lie in [-1, 1]")
            rep.append((r["season"], pr, sp, r.get("n_players")))
        reps += [(lab, *x) for x in rep]
        body.append(f"<h3>{esc(lab)}</h3>")
        body.append(tiles([(f"{fx(pr, 2)} / {fx(sp, 2)}", f"Replication, Pearson / Spearman, {s}",
                            f"<small>{esc(fint(n))} players</small>") for s, pr, sp, n in rep]))
        body.append('<div class="cols">'
                    + "<div>" + forest(top, d=3, label=f"{lab}: largest effects", caption="Most calls above the model's expectation.") + "</div>"
                    + "<div>" + forest(bottom, d=3, label=f"{lab}: smallest effects", caption="Fewest calls relative to expectation.") + "</div></div>")
    abl = lookup(R, "ablation", "lineup_profiles")
    if abl and abl.get("per_season"):
        body.append("<h3>lineup_profiles: drop-group value (analysis A)</h3>" + forest([{"label": "Dropping lineup_profiles", "items": [
            {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": num(p["delta_logloss"], "ablation"),
             "ci": ci(p["ci95"], "ablation")} for p in per_season(abl["per_season"], "ablation", F["test"])]}],
            d=5, label="lineup_profiles ablation", caption="From analysis A; log loss per possession with 95% intervals."))
    reads = P["reads"]
    for read, (features, rows_text, is_shap) in PLAYER_READS.items():
        body.append(f"<h3>{esc(READ_TITLES[read])}</h3>"
                    f'<p class="note">PDP rows: {esc(rows_text)} of the E sample; grid computed on those rows.'
                    + (" SHAP read: mean |SHAP| from D." if is_shap else "") + "</p>")
        shap_rows, panels, tabs, empties = [], [], [], []
        for feat in features:
            r = next(x for x in reads if x["read"] == read and x["feature"] == feat)
            w = f"players.reads[{read}][{feat}]"
            curves, cells = [], {}
            for p in per_season(need(r, "per_season", w), w, F["test"]):
                pw = f"{w}[{p['season']}]"
                given = p.get("mean_abs_shap")
                if given is not None and (not is_shap or p["season"] in shap_out):
                    raise ResultsError(f"{pw}: mean_abs_shap is reported only for a SHAP read whose SHAP values are not withheld")
                if is_shap:
                    cells[p["season"]] = (wh_cell(shap_out[p["season"]]) if p["season"] in shap_out
                                          else esc(fx(num(need(p, "mean_abs_shap", pw), pw + ".mean_abs_shap"), 4)))
                if p.get("empty") is not None:
                    if p.get("pd"):
                        raise ResultsError(f"{pw}: an empty read carries no curve")
                    empties.append(f'<p class="note"><b>{esc(feat)}, {esc(p["season"])}: no PDP (no non-missing value '
                                   f'in the read\'s rows).</b> {esc(text(p["empty"], pw + ".empty"))}</p>')
                    continue
                curves.append(p)
            if is_shap:
                shap_rows.append([f"<code>{esc(feat)}</code>"] + [cells.get(t, esc(DASH)) for t in F["test"]])
            if curves:
                chart, tab = pdp_panel(feat, feat, None, curves, w, F, C)
                panels.append(f"<div><h3>{esc(feat)}</h3>{chart}</div>")
                tabs.append(f"<h3>{esc(feat)}</h3>" + tab)
        if shap_rows:
            body.append(table(["Feature"] + [f"Mean |SHAP|, {t}" for t in F["test"]], shap_rows))
        if read == "intentional_fouling_when_trailing":
            pair = next((p for p in R.get("interactions", {}).get("pairs", []) if frozenset(p.get("pair", [])) == frozenset(PLAYER_PAIR)), None)
            int_out = withheld_seasons(R.get("interactions", {}), "interactions", F["test"])
            vals = {q["season"]: q["mean_abs"] for q in (pair or {}).get("per_season", [])}
            body.append(table(["SHAP interaction (D sample)"] + list(F["test"]), [
                [" × ".join(PLAYER_PAIR)] + [wh_cell(int_out[t]) if t in int_out else esc(fx(vals.get(t), 4)) for t in F["test"]]]))
        if panels:
            body.append(legend([(C.cls(t), C.legend_name(t)) for t in F["test"]]) + f'<div class="pdp">{"".join(panels)}</div>'
                        + numbers("".join(tabs), "Partial dependence numbers"))
        body += empties
    minp = fint(P.get("min_possessions"))
    nb = fint(P.get("bootstrap_refits"))
    lam = num(P.get("lambda"), "players.lambda", none=True)
    lam_txt = f"; λ = {esc(fx(lam, 0))}, chosen by game-grouped cross-validation" if lam is not None else ""
    dek = (f"Analysis I. Ridge-penalized logistic on-court effects (log-odds) with an offset from the main model refit "
           f"without lineup_player_rates and lineup_profiles, for players with at least {esc(minp)} training on-court "
           f"possessions{lam_txt}; "
           f"95% intervals from {esc(nb)} game-bootstrap refits. Replication: Pearson and Spearman correlation of the "
           "training effects with the same estimate on each test season. Then the declared lineup-profile and star reads. "
           f"Effects describe recorded calls, not player intent or call correctness. {ICE_NOTE}")
    # No replication threshold is declared, so the title states the measure, not a claim.
    title = "Player effects and their test-season replication" if reps else "Player effects"
    return section("players", title, dek, "".join(body), F)


def lookup(R, key, group):
    for r in R.get(key, {}).get("rows", []):
        if r.get("group") == group:
            return r
    return None


def season_forest_items(lst, where, F, C, notes, label):
    """Per-season {delta_logloss, ci95} items; a season given as {"withheld": reason} becomes a note."""
    out = []
    for p in per_season(lst, where, F["test"]):
        why = withheld_of(p, f"{where}[{p['season']}]")
        if why is not None:
            notes.append(withheld_html(f"{label}, {p['season']}", why))
            continue
        out.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
                    "est": num(need(p, "delta_logloss", where), where + ".delta_logloss"),
                    "ci": ci(need(p, "ci95", where), where + ".ci95")})
    return out


def sec_referees(R, F, C) -> str:
    Q = R["referees"]
    vrows, shares, notes, bound_rows, share_notes = [], [], [], [], []
    for v in items(need(Q, "variance", "referees"), "referees.variance"):
        w = "referees.variance[]"
        so = num(need(v, "s_official", w), w + ".s_official")
        sg = num(need(v, "s_game", w), w + ".s_game")
        if so < 0 or sg < 0:
            raise ResultsError(f"{w}: standard deviations are not negative")
        band = need(v, "s_official_ci95", w)
        if not (isinstance(band, list) and len(band) == 2):
            raise ResultsError(f"{w}.s_official_ci95: expected [low, high]; high is null when the interval reaches the bound")
        lo = num(band[0], w + ".s_official_ci95")
        hi = num(band[1], w + ".s_official_ci95", none=True)
        if lo < 0 or lo > so or (hi is not None and hi < so):
            raise ResultsError(f"{w}.s_official_ci95 must contain s_official and start at 0 or above")
        # A share is not identified when either SD sits at its lower bound (with s_g there it is near 1 by
        # construction; foul_analysis.official_effects flags both): it is never shown as a number or used in the title.
        bound = [name for name, key in (("s_o", "official_at_lower_bound"), ("s_g", "game_at_lower_bound"))
                 if v.get(key) is True]
        given = num(v.get("share"), w + ".share", none=True)
        share = given if given is not None else (3 * so ** 2 / (3 * so ** 2 + sg ** 2) if so or sg else None)
        if v.get("share_note") and v["share_note"] not in share_notes:
            share_notes.append(text(v["share_note"], w + ".share_note"))
        if bound:
            bound_rows.append(v.get("sample"))
            share_txt = f"not identified ({' and '.join(bound)} at the lower bound)"
        else:
            share_txt = pct(share)
            if share is not None:
                shares.append(share)
        ci_txt = f"[{fx(lo, 3)}, {fx(hi, 3) if hi is not None else 'unbounded (reaches 3)'}]"
        var_txt = f"{fx(so ** 2, 4)} [{fx(lo ** 2, 4)}, {fx(hi ** 2, 4) if hi is not None else 'unbounded'}]"
        vb = num(v.get("s_official_vb"), w + ".s_official_vb", none=True)
        vrows.append([esc(text(need(v, "sample", w), w + ".sample")), esc(v.get("source", DASH)),
                      esc(fx(so, 3) + (" (bound)" if "s_o" in bound else "")), esc(ci_txt),
                      esc(var_txt), esc(fx(sg, 3) + (" (bound)" if "s_g" in bound else "")), esc(share_txt),
                      esc(fint(v.get("games"))), esc(fint(v.get("officials"))),
                      esc(fint(v.get("games_unknown_crew"))), esc(fx(vb, 3))])

    def olist(key):
        out = []
        for o in items(need(Q, key, "referees"), f"referees.{key}"):
            w = f"referees.{key}[]"
            e, sd = num(need(o, "conditional_mode", w), w + ".conditional_mode"), num(need(o, "conditional_sd", w), w + ".conditional_sd")
            if sd < 0:
                raise ResultsError(f"{w}.conditional_sd must not be negative")
            out.append({"label": text(need(o, "name", w), w + ".name"), "sub": f"{fint(o.get('games'))} games",
                        "items": [{"cls": "s0", "name": "Conditional mode", "est": e, "ci": (e - 1.96 * sd, e + 1.96 * sd)}]})
        return out

    crew_rows = []
    for key, name in (("ablation", "Dropping referee_crew (A)"), ("add_one", "Adding referee_crew to context (B)")):
        r = lookup(R, key, "referee_crew")
        if r and r.get("per_season"):
            crew_rows.append({"label": name, "items": [
                {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": num(p["delta_logloss"], key),
                 "ci": ci(p["ci95"], key)} for p in per_season(r["per_season"], key, F["test"])]})
    sens_items = season_forest_items(need(Q, "pbp_sensitivity", "referees"), "referees.pbp_sensitivity", F, C, notes,
                                     "Play-by-play crew sensitivity")
    fit = Q.get("officials_fit")
    body = ("<h3>(i) Variance component</h3>" + table(
        ["Fit set", "Offsets", "s_o (officials' SD, logit)", "95% profile-likelihood interval", "Variance s_o² [interval]",
         "s_g (game SD)", "Officials' share 3s_o²/(3s_o² + s_g²)", "Games", "Officials", "Games with unknown crew (excluded)",
         "Cross-check s_o (variational; not the estimate)"], vrows, stack=True)
            + '<p class="note">Laplace-approximate multi-membership logistic mixed model (lme4 glmer style): each possession '
              "carries its game's three official effects u_o ~ N(0, s_o²) and a game effect v_g ~ N(0, s_g²), with an exact "
              "offset from the main model refit without referee_crew (out-of-fold on training seasons). The share is a point "
              "estimate; “(bound)” marks a standard deviation at its lower bound (1e-4), where the share is not identified "
              "and is not shown. The variational BinomialBayesMixedGLM fit is a cross-check only: its mean-field fit lets "
              "the game component absorb the officials' variance.</p>"
            + "".join(f'<p class="note">Runner\'s note on the share: “{esc(n)}”</p>' for n in share_notes)
            + f"<h3>(ii) Officials, with shrinkage{f' ({esc(fit)})' if fit else ''}</h3>"
            + '<div class="cols"><div><h3>Largest official effects</h3>' + forest(olist("officials_top"), d=3, label="Largest official effects")
            + '</div><div><h3>Smallest official effects</h3>' + forest(olist("officials_bottom"), d=3, label="Smallest official effects")
            + "</div></div>"
            + '<p class="note">Conditional modes (empirical Bayes) from the Laplace fit, log-odds scale; bars ±1.96 '
              "conditional SD.</p>")
    if crew_rows:
        body += "<h3>(iii) Held-out value of the crew features</h3>" + forest(
            crew_rows, d=5, label="Crew feature value", caption="From analyses A and B; log loss per possession with 95% intervals.")
    body += "<h3>(iv) Sensitivity: play-by-play crews everywhere</h3>" + "".join(notes)
    if sens_items:
        body += forest([{"label": "Play-by-play crews everywhere", "items": sens_items}], d=5,
                       label="Play-by-play crew sensitivity",
                       caption="Main model refit with the play-by-play crew columns (current game and history) in place "
                               "of the metadata crew columns (the official pre-game assignment), minus the main model; "
                               "paired, primary draw matrix.")
    share_txt = []
    if shares:
        lo_s, hi_s = pct(min(shares), 0), pct(max(shares), 0)
        share_txt.append(f"Officials' share of between-game variance where identified: about {lo_s} (point estimate)"
                         if lo_s == hi_s else
                         f"Officials' share of between-game variance where identified: {lo_s} to {hi_s} (point estimates)")
    if bound_rows:
        share_txt.append(f"the officials' share is not identified for {len(bound_rows)} fit "
                         f"set{'s' if len(bound_rows) > 1 else ''} (a variance component at its lower bound)")
    if share_txt:
        body = f'<p class="note">{esc("; ".join(share_txt))}.</p>' + body
    return section("referees", "Referees: variance components and crew features",
                   "Analysis J. How much recorded-call variation follows the officials in the game metadata (pre-game "
                   "assignments; crews measured from play-by-play where no assignment exists, as in all of the last "
                   "test season). This measures association with recorded calls, not referee intent or accuracy.",
                   body, F)


def sec_crowd(R, F, C) -> str:
    K = R["crowd"]
    fit_names = {None: "Training seasons pooled", F["test"][0]: f"{F['test'][0]}, regular season only",
                 F["test"][-1]: F["test"][-1]}
    by_term, notes, frows = {}, [], []
    for f in K["l2m_fits"]:
        season = f.get("season")
        name = fit_names[season]
        cls = "s3" if season is None else C.cls(season)
        miss = withheld_of_missing(f)
        if miss is not None:
            notes.append(f'<p class="note missing" role="note"><b>{esc(name)}: missing, not fitted.</b> {esc(miss)}</p>')
            continue
        w = f"crowd.l2m_fits[{name}]"
        for t in f["terms"]:
            by_term.setdefault(t["term"], []).append({"cls": cls, "name": name, "est": num(need(t, "estimate", w), w + ".estimate"),
                                                      "ci": ci(need(t, "ci95", w), w + ".ci95")})
        for t in f.get("dropped_terms", []):
            notes.append(f'<p class="note"><b>{esc(name)}: {esc(t["term"])} dropped before fitting.</b> '
                         f'{esc(text(t.get("reason"), w + ".dropped_terms[].reason"))}</p>')
        frows.append([esc(name), esc(fint(count(need(f, "games", w), w + ".games"))),
                      esc(fint(count(need(f, "possessions", w), w + ".possessions"))),
                      esc(fint(f.get("rows_dropped_missing_context")))])
    terms = [{"label": t, "items": by_term[t]} for t in L2M_TERMS if t in by_term]
    hs = []
    for h in items(need(K, "home_by_season", "crowd"), "crowd.home_by_season"):
        season = text(need(h, "season", "crowd.home_by_season[]"), "season")
        hs.append({"label": season, "sub": h.get("note"), "items": [
            {"cls": C.cls(season), "name": C.legend_name(season), "est": num(need(h, "estimate", season), season),
             "ci": ci(need(h, "ci95", season), season)}]})
    sc = K["season_contrast"]
    first = "the first training season" if F["sample"] else "2020-21"
    contrast = [{"label": f"defense_home × 1{{season = {first}}}", "items": [
        {"cls": "s3", "name": "Pooled training model", "est": num(need(sc, "estimate", "crowd.season_contrast"), "crowd.season_contrast.estimate"),
         "ci": ci(need(sc, "ci95", "crowd.season_contrast"), "crowd.season_contrast.ci95")}]}]
    note = esc(text(need(K, "selection_note", "crowd"), "crowd.selection_note"))
    body = (f"<p>{note}</p>"
            + "<h3>Close-finish subset with recorded attendance (L2M)</h3>"
            + (forest(terms, d=3, label="Crowd terms",
                      caption="GLM logistic coefficients (log-odds), cluster-robust 95% intervals by game, with the Stage 5 "
                              "context covariates minus home and teams. attendance = log1p(attendance) centred at its mean "
                              "over the fit's rows, so defense_home is the home effect at typical attendance. There is no "
                              "empty-arena term: a recorded 0 or missing attendance does not say whether fans were present.")
               if terms else "")
            + "".join(notes)
            + table(["Fit set", "Games", "Possessions", "Rows dropped (missing context)"], frows)
            + '<p class="note">Attendance is never imputed; a recorded 0 or NA is missing.</p>'
            + "<h3>Home-defense effect by season, all games</h3>" + forest(
                hs, d=3, label="Home effect by season",
                caption="defense_home coefficient with the same context, cluster-robust by game. Positive: the home defense is "
                        "called for more fouls.")
            + "<h3>Empty-arena question: the season contrast</h3>" + forest(
                contrast, d=3, label="Season contrast",
                caption=f"Pooled training model with season fixed effects: the home-defense effect in {first} (closed or "
                        "limited attendance for much of the season) minus the other training seasons. This contrast, not "
                        "an attendance term, is the study's only answer to the empty-arena question."))
    return section("crowd", "Crowd and home court", "Analysis K. Two declared views of crowd effects, each with its selection stated.", body, F)


def sec_history(R, F, C) -> str:
    H = R["history"]
    body, notes = [], []
    titles = {"stage5_comparable": "(a) Stage 5 comparable: foul_differential + recent_foul",
              "lags": "(b) Lags: foul_differential + lag_1 to lag_10 (no recent_foul)"}
    for m in sorted(H["models"], key=lambda m: list(HISTORY_MODELS).index(m["model"])):
        by_term, trows = {}, []
        for f in m["fits"]:
            season = text(f["season"], "history fit season")
            w = f"history[{m['model']}][{season}]"
            for t in f["terms"]:
                est = num(need(t, "estimate", w), w + ".estimate")
                c95 = ci(need(t, "ci95", w), w + ".ci95")
                se = num(t.get("se_cluster"), w + ".se_cluster", none=True)
                by_term.setdefault(t["term"], []).append({"cls": C.cls(season), "name": C.legend_name(season), "est": est, "ci": c95})
                trows.append([esc(season), f"<code>{esc(t['term'])}</code>", esc(fx(est, 4)), esc(fci(c95, 4)), esc(fx(se, 4))])
            for t in f.get("dropped_terms", []):
                notes.append(f'<p class="note"><b>{esc(season)}: {esc(t["term"])} dropped before fitting.</b> '
                             f'{esc(text(t.get("reason"), w + ".dropped_terms[].reason"))}</p>')
            trows.append([esc(season), "Rows", esc(fint(f.get("rows"))), esc(f"{fint(f.get('rows_excluded'))} excluded (missing lag or covariate)"), ""])
        rows = [{"label": t, "items": by_term[t]} for t in HISTORY_MODELS[m["model"]] if t in by_term]
        body.append(f"<h3>{esc(titles[m['model']])}</h3>" + forest(rows, d=3, label=f"History terms, {m['model']}")
                    + numbers(table(["Fit set", "Term", "Estimate", "95% interval (bootstrap)", "Game-clustered SE"], trows),
                              "Estimates, intervals and game-clustered SEs"))
    add = season_forest_items(need(H, "group_added", "history"), "history.group_added", F, C, notes, "History lags added")
    body.append('<p class="note">Two separate models because, on rows with every lag observed, recent_foul = lag_1 + lag_2 − '
                "lag_1·lag_2: in one model recent_foul would be identified only through the lag_1 × lag_2 product. Both use "
                "the same rows, the same offset (the main model refit without game_flow) and the same 200 game-cluster "
                "bootstrap refits. foul_differential is the defense's fouls so far minus the offense's: a negative "
                "coefficient means the defense that has committed more is less likely to be called next.</p>")
    if add:
        body.append("<h3>Does recent history add held-out information?</h3>" + forest(
            [{"label": "Add history_lags to the main model", "items": add}], d=5, label="History group added",
            caption="Main model plus the history_lags group (recent_foul and lag_1 to lag_10), minus main model; paired, "
                    "primary draw matrix. Left of zero is better."))
    body += notes
    return section("history", "Evening out and recent fouls", "Analysis L. Whether recorded calls even out within a game, measured against what the possession-start model already expects.", "".join(body), F)


def sec_learning(R, F, C) -> str:
    LC = R["learning_curve"]
    pts, fits, trows, frows, xrows = {}, {}, [], [], []
    for p in items(need(LC, "points", "learning_curve"), "learning_curve.points"):
        w = "learning_curve.points[]"
        ev = text(need(p, "eval_set", w), w + ".eval_set")
        n = num(need(p, "n_possessions", w), w + ".n_possessions")
        if n <= 0:
            raise ResultsError(f"{w}: n_possessions must be positive")
        y = num(need(p, "skill_mean", w), w + ".skill_mean")
        lo, hi = num(need(p, "skill_min", w), w), num(need(p, "skill_max", w), w)
        if not lo <= y <= hi:
            raise ResultsError(f"{w}: the mean skill lies within the seed range")
        pts.setdefault(ev, []).append((n, y, lo, hi))
        trows.append([esc(ev), esc(fint(n)), esc(fint(p.get("n_games"))), esc(fx(y, 4)), esc(f"{fx(lo, 4)} to {fx(hi, 4)}")])
    for f in items(need(LC, "fit", "learning_curve"), "learning_curve.fit"):
        ev = text(need(f, "eval_set", "fit"), "fit.eval_set")
        a, b, c, scale = (num(need(f, k, "fit"), f"fit.{k}") for k in ("a", "b", "c", "n_scale"))
        if scale <= 0 or b < 0:
            raise ResultsError("fit: n_scale must be positive and b non-negative")
        fits[ev] = (a, b, c, scale)
        frows.append([esc(ev), esc(fx(a, 4)), esc(fx(b, 4)), esc(fx(c, 3)), esc(fint(scale))])
    extra = {}
    for x in LC.get("extrapolation", []):
        w = "learning_curve.extrapolation[]"
        ev = text(need(x, "eval_set", w), w + ".eval_set")
        mult = num(need(x, "multiple", w), w + ".multiple")
        if mult not in LC_MULTIPLES:
            raise ResultsError(f"{w}: multiple must be one of {list(LC_MULTIPLES)}")
        sk = num(need(x, "skill", w), w + ".skill")
        xci = ci(x.get("ci95"), w + ".ci95", none=True)
        extra[(ev, mult)] = sk
        xrows.append([esc(ev), esc(f"{fx(mult, 0)}×"), esc(fx(sk, 4)), esc(fci(xci, 4)), esc(fint(x.get("failed_fits")))])
    series = []
    for ev, ps in pts.items():
        ps.sort()
        s = {"cls": C.cls(ev), "name": ev, "pts": [(n, y) for n, y, _, _ in ps], "whisk": [(n, lo, hi) for n, _, lo, hi in ps], "line": False}
        if ev in fits:
            a, b, c, scale = fits[ev]
            n0 = ps[0][0]
            # Drawn on to the largest declared extrapolation reported for this set (descriptive).
            n1 = max([ps[-1][0]] + [m * scale for m in LC_MULTIPLES if (ev, m) in extra])
            grid = [n0 * (n1 / n0) ** (k / 40) for k in range(41)]
            s["fit"] = [(n, a - b * (n / scale) ** (-c)) for n in grid]
        series.append(s)
    body = (linechart(series, xlab="Training possessions", ylab="McFadden skill", xlog=True, dx=0, dy=4, label="Learning curve")
            + '<p class="note">Dots: mean over seeds; whiskers: range over seeds; line: fitted skill(n) = a − b·(n / n<sub>scale</sub>)'
              "<sup>−c</sup>, n = training possessions, n<sub>scale</sub> = max(n); beyond the last dot it is the "
              "extrapolation to 2× and 5× the full training size. "
              f'{esc(LC.get("extrapolation_note", "Extrapolation is descriptive."))}</p>'
            + table(["Evaluation set", "a (asymptote)", "b", "c", "n scale"], frows)
            + ("<h3>Extrapolated skill</h3>" + table(["Evaluation set", "Training size", "Skill", "95% interval (seed resamples)",
                                                       "Failed fits"], xrows) if xrows else "")
            + numbers(table(["Evaluation set", "Training possessions", "Training games", "Mean skill", "Range over seeds"], trows)))
    test_x = [(ev, extra[(ev, LC_MULTIPLES[0])]) for ev in F["test"] if (ev, LC_MULTIPLES[0]) in extra]
    title = "Learning curve (descriptive)"
    if test_x:
        title += (f": skill extrapolated to {fx(LC_MULTIPLES[0], 0)}× the training data, "
                  + ", ".join(f"{fedge(v, 4, BAR_MCFADDEN, below=False)} on {ev}" for ev, v in test_x)
                  + (f" (below {fx(BAR_MCFADDEN, 2)})" if all(v < BAR_MCFADDEN for _, v in test_x) else ""))
    return section("learning", title, "Analysis M. The main configuration retrained on random subsets of training games; does more data still help?", body, F)


def sec_calibration(R, F, C) -> str:
    K = R["calibration"]
    series, trows = [], []
    for r in per_season(need(K, "reliability", "calibration"), "calibration.reliability", F["test"]):
        w = f"calibration[{r['season']}]"
        bins = items(need(r, "bins", w), w + ".bins")
        p = [(num(need(b, "mean_pred", w), w + ".mean_pred"), num(need(b, "observed", w), w + ".observed")) for b in bins]
        series.append({"cls": C.cls(r["season"]), "name": C.legend_name(r["season"]), "pts": p})
        for b in bins:
            trows.append([esc(r["season"]), esc(fx(b["mean_pred"], 4)), esc(fx(b["observed"], 4)), esc(fint(b.get("n")))])
    slopes = [(s["season"], num(s["raw"].get("calibration_slope"), "slope", none=True),
               num(s["raw"].get("calibration_intercept"), "intercept", none=True)) for s in F["rows"]]
    cr = need(K, "classification", "calibration")
    thr = num(need(cr, "threshold", "classification"), "classification.threshold")
    names = {"overall": "All possessions", "endgame": SUBSET_LABELS["endgame"], "other": SUBSET_LABELS["other"]}
    crow = []
    for r in items(need(cr, "rows", "classification"), "classification.rows"):
        w = "classification.rows[]"
        crow.append([esc(text(need(r, "season", w), w)), esc(names[r["subset"]]),
                     esc(fx(num(need(r, "precision", w), w), 3)), esc(fx(num(need(r, "recall", w), w), 3)),
                     esc(fx(num(need(r, "f1", w), w), 3))] + [esc(fint(count(need(r, k, w), w + "." + k))) for k in ("tn", "fp", "fn", "tp")])
    body = (tiles([(fx(sl, 3), f"Calibration slope, {s}", f"<small>Intercept {esc(fx(ic, 3))}</small>") for s, sl, ic in slopes])
            + "<h3>Reliability</h3>" + linechart(series, xlab="Mean predicted probability", ylab="Recorded foul rate", diag=True,
                                                 h=300, dx=3, dy=3, label="Reliability diagram")
            + f'<p class="note">{esc(fint(K.get("bins")))} equal-count bins per test season; dashed diagonal is perfect calibration.</p>'
            + numbers(table(["Season", "Mean predicted", "Recorded rate", "Possessions"], trows))
            + "<h3>Classification report</h3>"
            + f'<p class="note">Threshold {esc(fx(thr, 3))}, {esc(cr.get("threshold_source", "chosen on training data only"))}. '
              "Accuracy is not reported as a bar: always predicting no foul is mostly right.</p>"
            + table(["Season", "Subset", "Precision", "Recall", "F1", "TN", "FP", "FN", "TP"], crow, stack=True))
    shown = [(s, sl) for s, sl, _ in slopes if sl is not None]
    title = ("Calibration slope " + " and ".join(f"{fx(sl, 2)} ({s})" for s, sl in shown)) if shown else "Calibration"
    return section("calibration", title, "Analysis N. Do predicted probabilities match recorded call rates? Overall, end game and the rest.", body, F)


def sec_playoffs(R, F, C) -> str:
    P = R["playoffs_descriptive"]
    lab = text(need(P, "label", "playoffs_descriptive"), "playoffs_descriptive.label")
    w = "playoffs_descriptive"
    c = ci(P.get("ci95"), w + ".ci95", none=True)
    body = tiles([
        (fint(count(need(P, "games", w), w + ".games")), "Games", ""),
        (fint(count(need(P, "possessions", w), w + ".possessions")), "Possessions", ""),
        (fx(num(need(P, "mcfadden", w), w + ".mcfadden"), 4), "McFadden skill, main model",
         f"<small>Reference {esc(fx(num(P.get('mcfadden_reference'), w + '.mcfadden_reference', none=True), 4))}</small>"),
        (fx(num(P.get("auc"), w + ".auc", none=True), 3), "ROC AUC, main model",
         f"<small>Reference {esc(fx(num(P.get('auc_reference'), w + '.auc_reference', none=True), 3))}</small>"),
        (fx(num(P.get("delta_logloss"), w + ".delta_logloss", none=True), 5), "Log-loss difference vs reference",
         f"<small>95% interval {esc(fci(c, 5))}</small>"),
        (fx(num(P.get("pr_auc"), w + ".pr_auc", none=True), 3), "PR AUC", ""),
        (fx(num(P.get("brier_skill"), w + ".brier_skill", none=True), 4), "Brier skill", ""),
    ]) + ('<p class="note">Analysis O: pre-declared descriptive secondary, bootstrap within these games. These games are '
          "also part of their test season; this is not a separate bar test.</p>")
    body += coverage_html(F)
    return section("playoffs", lab, "", body, F)


def replay_agreement(R, F):
    """Per-season replay status and the overall agreement, recomputed from the numbers (spec 10P):

    - a replay season given as ``{"withheld": reason}`` was not run: neither agreement nor disagreement;
    - a replayed season agrees when both skills and intervals are within the declared tolerances; a season whose
      runner comparison is withheld while the replay gave numbers is not comparable (a disagreement);
    - the replay's decision exists only when it was computed (``replay.decision_computed``; without the key, when every
      season was replayed): then it must equal the runner's;
    - *not reproduced* when a compared season or a computed decision disagrees; *not run* when nothing was replayed;
    *incomplete* when nothing compared disagrees but a season was not replayed or no decision was computed;
    otherwise *reproduced*. A results bundle's own verdict (``bundle.replay.agreement``) must match."""
    P = R["replay"]
    main = {s["season"]: s for s in F["rows"]}
    seen, statuses = [], {}
    for r in items(need(P, "seasons", "replay"), "replay.seasons"):
        w = "replay.seasons[]"
        s = text(need(r, "season", w), w + ".season")
        if s not in main:
            raise ResultsError(f"replay season {s!r} is not a test season")
        seen.append(s)
        why_rep, why_main = withheld_of(r, w), main[s]["withheld"]
        if why_rep is not None:
            statuses[s] = {"status": "not run", "why": why_rep}
            continue
        m_rep = num(need(r, "mcfadden_replay", w), w + ".mcfadden_replay")
        c_rep = ci(need(r, "ci_replay", w), w + ".ci_replay")
        if why_main is not None:
            statuses[s] = {"status": "not reproduced", "m_rep": m_rep, "c_rep": c_rep, "comparable": False}
            continue
        dm = abs(main[s]["mcf"] - m_rep)
        de = max(abs(main[s]["ci"][0] - c_rep[0]), abs(main[s]["ci"][1] - c_rep[1]))
        ok1, ok2 = dm <= REPLAY_MCFADDEN_TOL + REPLAY_FLOAT_SLACK, de <= REPLAY_ENDPOINT_TOL + REPLAY_FLOAT_SLACK
        statuses[s] = {"status": "reproduced" if ok1 and ok2 else "not reproduced", "m_rep": m_rep, "c_rep": c_rep,
                       "dm": dm, "de": de, "ok1": ok1, "ok2": ok2, "comparable": True}
    if sorted(seen) != sorted(F["test"]):
        raise ResultsError("replay.seasons must hold each test season once")
    cat_rep = need(P, "decision_replay", "replay")
    if cat_rep not in DECISION_NAMES:
        raise ResultsError(f"replay.decision_replay must be a decision category or '{WITHHELD}'")
    not_run = [s for s in F["test"] if statuses[s]["status"] == "not run"]
    computed = P.get("decision_computed", not not_run)
    if not isinstance(computed, bool) or (computed and not_run):
        raise ResultsError("replay.decision_computed must be true or false, and false when a season was not replayed")
    if not computed and cat_rep != WITHHELD:
        raise ResultsError(f"replay.decision_replay must be '{WITHHELD}' when no replay decision was computed")
    same = (cat_rep == F["decision"]) if computed else None
    failed = [s for s in F["test"] if statuses[s]["status"] == "not reproduced"]
    if failed or same is False:
        verdict = "not reproduced"
    elif len(not_run) == len(F["test"]):
        verdict = "not run"
    elif not_run or not computed:
        verdict = "incomplete"
    else:
        verdict = "reproduced"
    B = R.get("bundle")
    if isinstance(B, dict) and (B.get("replay") or {}).get("agreement") not in (None, verdict):
        raise ResultsError(f"the results bundle's replay agreement ({B['replay']['agreement']}) differs from the one "
                           f"recomputed here ({verdict})")
    return statuses, cat_rep, computed, same, not_run, verdict


def sec_replay(R, F, C) -> str:
    P = R["replay"]
    statuses, cat_rep, computed, same, not_run, verdict = replay_agreement(R, F)
    main = {s["season"]: s for s in F["rows"]}
    rows = []
    for s in F["test"]:
        st = statuses[s]
        why_main = main[s]["withheld"]
        main_cell = wh_cell(why_main) if why_main else esc(fx(main[s]["mcf"], 4))
        if st["status"] == "not run":
            rows.append([esc(s), main_cell, wh_cell(st["why"]), '<span class="wh">Not run</span>', DASH, DASH, DASH])
        elif not st["comparable"]:
            rows.append([esc(s), main_cell, esc(fx(st["m_rep"], 4)), flag(False, no="Not comparable"), DASH, DASH, DASH])
        else:
            rows.append([esc(s), main_cell, esc(fx(st["m_rep"], 4)), esc(fx(st["dm"], 4)) + " " + flag(st["ok1"]),
                         esc(fci(main[s]["ci"], 5)), esc(fci(st["c_rep"], 5)), esc(fx(st["de"], 5)) + " " + flag(st["ok2"])])
    decision = (f'<p>Decision: main <b>{esc(DECISION_NAMES[F["decision"]])}</b>, replay '
                + (f'<b>{esc(DECISION_NAMES[cat_rep])}</b> {flag(same, "Same", "Different")}' if computed else
                   "<b>not computed</b> (the replay's decision needs both seasons' replays)") + "</p>")
    notes = "".join(withheld_html(f"Replay of {s}", f"not run: {statuses[s]['why']}") for s in not_run)
    if not_run:
        notes += ('<p class="note">The declared one replay per test season (spec 10P) is not met for '
                  f"{esc(', '.join(not_run))}. A season that was not replayed is neither agreement nor "
                  "disagreement.</p>")
    body = (table(["Season", "Skill, main", "Skill, replay", f"|Δ| ≤ {REPLAY_MCFADDEN_TOL}", "Interval, main",
                   "Interval, replay", f"Max endpoint |Δ| ≤ {REPLAY_ENDPOINT_TOL}"], rows, stack=True)
            + decision + notes
            + f'<p class="note">Replay script <code>{esc(P.get("script", DASH))}</code>, sha256 <code>{esc(P.get("script_sha256", DASH))}</code>. '
              "It has its own target, feature, model, metric and bootstrap code and imports none of the study's feature or "
              "model modules. The builder recomputes every agreement check from the numbers (float slack 1e-12). On "
              "failure the primary result stays the runner's and is reported as not reproduced.</p>")
    title = {"reproduced": "An independent replay reproduces the primary results",
             "not reproduced": "Not reproduced: the independent replay does not agree with the primary results",
             "not run": "Replay not run: the independent replay produced no result to compare",
             "incomplete": "Replay incomplete: part of the declared replay did not run, and nothing it compared "
                           "disagrees"}[verdict]
    return section("replay", title, "Analysis P. Agreement criterion declared before scoring: same decision, skill within 0.002 per season, interval endpoints within 0.0005.", body, F)


def sec_provenance(R, F, C, build) -> str:
    P = R["provenance"]
    kv = [("Spec", P.get("spec_id")), ("Spec version", P.get("spec_version")), ("Spec sha256", P.get("spec_sha256")),
          ("Freeze tag", P.get("freeze_tag")),
          ("Freeze commit", P.get("freeze_commit")), ("Manifest sha256", P.get("manifest_sha256")),
          ("Feature table digest", P.get("feature_table_digest")), ("Cohort ledger sha256", P.get("cohort_ledger_sha256")),
          ("Results file sha256", build["input_sha256"]), ("Template sha256", build["template_sha256"]),
          ("Builder sha256", build["builder_sha256"])]
    dl = '<dl class="kv">' + "".join(f'<dt>{esc(k)}</dt><dd class="mono">{esc(v if v is not None else DASH)}</dd>' for k, v in kv) + "</dl>"
    mods = P.get("modules", {})
    mrows = [[f"<code>{esc(k)}</code>", f'<span class="mono">{esc(v)}</span>'] for k, v in sorted(mods.items())]
    env = P.get("environment", {})
    erows = [[esc(k), f'<span class="mono">{esc(v)}</span>'] for k, v in sorted(env.items())]
    rrows = [[esc(r.get("season")), f'<span class="mono">{esc(r.get("receipt_sha256") or "none (" + str(r.get("status")) + ")")}</span>',
              esc(r.get("scored_at_utc", DASH))] for r in P.get("receipts", [])]
    B = R.get("bundle")
    if isinstance(B, dict):
        checks = "".join(f"<li>{esc(c)}</li>" for c in B.get("checks", []))
        dl += (f'<p class="note">Every number on this page was inserted by <code>{esc(B.get("ingest", DASH))}</code> '
               f'from {esc(fint(len(B.get("inputs", []))))} hash-verified Stage 5 files (results bundle '
               f'<code>{esc(B.get("version", DASH))}</code>).</p>' + (f"<ul>{checks}</ul>" if checks else ""))
    body = (dl + "<h3>Hash-bound modules</h3>" + table(["Module", "sha256"], mrows)
            + "<h3>One-time scoring receipts</h3>" + table(["Season", "Receipt sha256", "Scored at (UTC)"], rrows, stack=True)
            + "<h3>Environment</h3>" + table(["Component", "Version"], erows))
    return section("provenance", "Provenance", "Everything needed to tie this page to the frozen specification and its one-time scoring runs.", body, F)


RENDER = {
    "bar": sec_bar, "models": sec_models, "where": sec_where, "groups": sec_groups,
    "attribution": sec_attribution, "types": sec_types, "players": sec_players, "referees": sec_referees,
    "crowd": sec_crowd, "history": sec_history, "learning": sec_learning, "calibration": sec_calibration,
    "playoffs": sec_playoffs, "replay": sec_replay,
}


def render(R, *, input_bytes: bytes, template: str, repo: Path | None = None, test_seasons=TEST_SEASONS,
           declared_coverage=None) -> str:
    F = validate(R, test_seasons=test_seasons, declared_coverage=declared_coverage)
    if not F["sample"]:
        verify_tag(R["provenance"]["freeze_tag"], R["provenance"]["freeze_commit"], repo or HERE)
        try:   # the manifest at the tag and the committed ledger, from the bundle's git anchor
            ANCHOR.check_study_bundle(R, repo or HERE)
        except ANCHOR.AnchorError as exc:
            raise ResultsError(f"git anchor: {exc}") from exc
    C = Ctx(F["test"], R["seasons"]["other_name"])
    build = {"input_sha256": hashlib.sha256(input_bytes).hexdigest(),
             "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
             "builder_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    secs, nav = [], []
    for sid, short in SECTIONS:
        if sid in F["omitted"]:
            secs.append(section(sid, short, "", withheld_html("This section", F["omitted"][sid]), F))
        elif sid == "provenance":
            secs.append(sec_provenance(R, F, C, build))
        else:
            secs.append(RENDER[sid](R, F, C))
        nav.append(f'<a href="#{sid}">{esc(short)}</a>')
    sample = F["sample"]
    strip = (f'<p class="strip" role="note">{SAMPLE_LABEL}. <span>Every number on this page is synthetic placeholder data '
             "used to test the template.</span></p>") if sample else ""
    footer = ("<p>Retrospective held-out evaluation on previously exposed test seasons; "
              f"{'the prospective season' if sample else '2026-27'} is the only unseen, "
              "pre-registered prospective test. The models predict recorded calls from information available at "
              "possession start; associations here do not establish call correctness, referee intent or causes. "
              "Reconstruction quality rests on automated evidence: parser and cross-feed agreement, the v7/v8 "
              "equivalence, the team-foul cross-check, lineup audits and leakage tests; the independent replay above "
              "checks the analysis code, not the reconstruction.</p>"
              + (f"<p><b>{SAMPLE_LABEL}</b></p>" if sample else ""))
    search = ("A results page for a retrospective held-out evaluation of models that predict called defensive fouls in NBA "
              "possessions from information available at possession start. Readers scan a season-by-season bar test, model "
              "comparisons, feature-group ablations, attributions, calibration and provenance. Navy report with interval "
              "plots, small multiples and tables; also called a model evaluation report or forest-plot summary.")
    if sample:
        search += " This copy holds synthetic sample numbers."
    fills = {
        "title": "Sample foul predictor results" if sample else "Foul predictor results",
        "search": esc(search), "strip": strip, "hero": hero(R, F, C), "nav": "".join(nav),
        "sections": "".join(secs), "footer": footer,
    }

    def fill(m):
        if m.group(1) not in fills:
            raise ResultsError(f"template placeholder {{{{{m.group(1)}}}}} has no value")
        return fills[m.group(1)]

    out = re.sub(r"\{\{(\w+)\}\}", fill, template)
    if BANNED.search(out):
        raise ResultsError(f"rendered page contains banned wording {BANNED.search(out).group(0)!r}")
    return out


def load_bundle(directory: Path):
    """A results bundle written by ingest_results.py: ``SHA256SUMS`` lists exactly ``results.json`` and its sha256, and
    the directory holds nothing else. Returns (bytes, results)."""
    directory = Path(directory)
    sums = directory / BUNDLE_SUMS
    if not directory.is_dir() or not sums.is_file():
        raise ResultsError(f"bundle: {BUNDLE_SUMS} is missing")
    if sorted(p.name for p in directory.iterdir()) != sorted([BUNDLE_RESULTS, BUNDLE_SUMS]):
        raise ResultsError(f"bundle: the directory must hold only {BUNDLE_RESULTS} and {BUNDLE_SUMS}")
    lines = [line for line in sums.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) != 1 or not re.fullmatch(r"[0-9a-f]{64}  " + re.escape(BUNDLE_RESULTS), lines[0]):
        raise ResultsError(f"bundle: {BUNDLE_SUMS} must list exactly {BUNDLE_RESULTS}")
    raw, R = load(directory / BUNDLE_RESULTS)
    if hashlib.sha256(raw).hexdigest() != lines[0][:64]:
        raise ResultsError(f"bundle: {BUNDLE_RESULTS} does not match {BUNDLE_SUMS}")
    if not isinstance(R, dict) or (R.get("bundle") or {}).get("version") != BUNDLE_VERSION:
        raise ResultsError(f"bundle: {BUNDLE_RESULTS} carries no '{BUNDLE_VERSION}' bundle block")
    return raw, R


def load(path: Path):
    raw = path.read_bytes()

    def bad_constant(c):
        raise ResultsError(f"{path}: non-finite number {c} is not allowed")

    return raw, json.loads(raw, parse_constant=bad_constant)


# ----------------------------------------------------------------------------- self-test

def self_test() -> int:
    template = TEMPLATE.read_text(encoding="utf-8")
    raw, base = load(SAMPLE)
    checks = []

    def expect_ok(name, R, **kw):
        try:
            page = render(R, input_bytes=raw, template=template, **kw)
        except ResultsError as exc:
            print(f"  {name}: refused: {exc}")
            checks.append((name, False))
            return ""
        checks.append((name, True))
        return page

    def expect_fail(name, R, needle, **kw):
        needles = needle if isinstance(needle, tuple) else (needle,)
        try:
            render(R, input_bytes=raw, template=template, **kw)
        except ResultsError as exc:
            ok = any(n in str(exc) for n in needles)
            checks.append((name, ok))
            if not ok:
                print(f"  {name}: wrong error: {exc}")
            return
        checks.append((name, False))

    def mutated(fn):
        R = copy.deepcopy(base)
        fn(R)
        return R

    def find(lst, **kw):
        return next(x for x in lst if all(x.get(k) == v for k, v in kw.items()))

    A, B = base["seasons"]["test"]
    page = expect_ok("sample renders", copy.deepcopy(base))
    checks.append(("sample banner present", page.count(SAMPLE_LABEL) >= len(SECTIONS)))
    hero_html = page.split("<h1>", 1)[0].rsplit('<p class="strip"', 1)[-1]
    checks.append(("hero carries the sample stamp", f'<p class="smp">{SAMPLE_LABEL}</p>' in hero_html))
    note = next(iter(COVERAGE.values()))
    checks.append(("coverage note in hero, bar table and playoffs", page.count(esc(note)) == 3))
    checks.append(("no ranking claim without an interval", "has the highest mean held-out skill" not in page
                   and "replicate at a mean r" not in page and "Fitted skill ceilings" not in page))
    checks.append(("single inline script", page.count("<script") == 1 and "src=" not in page.split("<script")[1].split(">")[0]))
    checks.append(("no unfilled placeholder", "{{" not in page))
    checks.append(("no banned wording in template", not BANNED.search(template)))
    checks.append(("sample page shows no real season label", not REAL_SEASON.search(re.sub(r"<[^>]+>", " ", page))))
    checks.append(("no external request (system fonts only)", "https://" not in template and "@import" not in template
                   and "<link" not in template))
    checks.append(("forest rows share the figure's columns (subgrid)", "grid-template-columns:subgrid" in template
                   and ".fp>*{grid-column:1/-1}" in template))
    top = page.split("<h1>", 1)[1].split('<section class="band"', 1)[0]
    checks.append(("limits next to the decision", "<b>Limits.</b>" in top and "only unseen season" in top
                   and "unadjusted" in top))
    checks.append(("interval ends never print as a rounded zero", fci([-7.857e-07, 0.5], 5) == "[−0.000001, 0.50000]"
                   and fci([-0.00019, 2.99e-06], 5) == "[−0.00019, 0.000003]" and fci([0.0, 1.0], 3) == "[0.000, 1.000]"))
    checks.append(("all eleven groups, nine added groups, five declared pairs and ten models shown",
                   all(g in page for g in MAIN_GROUPS) and all(" × ".join(p) in page for p in DECLARED_PAIRS)
                   and all(esc(MODELS[m][1]) in page for m in MODELS)))
    checks.append(("no empty-arena term and both history models shown", "empty_arena" not in page
                   and "(a) Stage 5 comparable" in page and "(b) Lags" in page and "lag_10" in page))
    checks.append(("referee wording follows the Laplace fit", "Conditional modes (empirical Bayes)" in page
                   and "Posterior means" not in page and "profile-likelihood" in page))

    # --- bar and decision ---
    R = copy.deepcopy(base)
    R["bar"]["decision"] = "useful" if base["bar"]["decision"] != "useful" else "unsupported"
    expect_fail("decision mismatch refused", R, "approved bar gives")
    expect_fail("changed threshold refused", mutated(lambda R: R["bar"].update(threshold_mcfadden=0.015)), "approved 0.02")
    expect_fail("banned wording refused", mutated(lambda R: R["meta"].update(note="Numbers awaiting validation")), "banned wording")
    expect_fail("unknown seasons key refused", mutated(lambda R: R["seasons"].update(extra=0)), "unknown seasons keys")
    expect_fail("real season in sample refused", mutated(lambda R: R["playoffs_descriptive"].update(label="2025-26 playoffs")),
                "real season labels")
    expect_fail("real results need the declared test seasons", mutated(lambda R: R["meta"].update(sample=False)),
                "declared test seasons")
    R = copy.deepcopy(base)
    R["bar"]["seasons"][0]["mcfadden"] = float("nan")
    expect_fail("NaN refused", R, "finite number")
    R = copy.deepcopy(base)
    del R["crowd"]
    expect_fail("missing section refused", R, "missing 'crowd'")
    R["meta"]["withheld_sections"] = {"crowd": "Attendance subset unavailable"}
    page = expect_ok("withheld section with reason renders", R)
    checks.append(("withheld section reason shown", "This section: withheld.</b> Attendance subset unavailable" in page))
    R["meta"]["omitted_sections"] = R["meta"].pop("withheld_sections")
    expect_fail("old omitted_sections key refused", R, "withheld_sections")
    R = copy.deepcopy(base)
    R["players"]["groups"][0]["top"][0]["name"] = '<img src=x onerror="alert(1)">'
    page = expect_ok("hostile label renders", R)
    checks.append(("hostile label escaped", "<img src=x" not in page and "&lt;img src=x" in page))
    R = copy.deepcopy(base)
    R["bar"]["seasons"][1]["delta_logloss_ci95"] = [0.001, -0.001]
    expect_fail("reversed interval refused", R, "exceeds high")
    expect_fail("unknown top-level key refused", mutated(lambda R: R.update(extra_section={})), "unknown top-level keys")
    expect_fail("undeclared coverage note refused",
                mutated(lambda R: R["seasons"].update(coverage_notes={B: "a different note"})), "not a declared coverage note")

    # --- withheld comparisons (foul_spec.WITHHELD) ---
    def withhold(R, i=1, decision=WITHHELD):
        row = R["bar"]["seasons"][i]
        for k in (*WITHHELD_EXCLUDES, "mcfadden_reference", "auc_reference"):
            row.pop(k, None)
        row[WITHHELD] = "reference nonconvergence (ConvergenceWarning at max_iter 2000)"
        R["bar"]["decision"] = decision
        R["replay"]["decision_replay"] = decision
        R["replay"]["seasons"][i] = {"season": row["season"], WITHHELD: "comparison withheld by the runner"}
    page = expect_ok("withheld season with decision 'withheld' renders", mutated(withhold))
    checks.append(("withheld decision and reason shown", "Decision: Withheld" in page and esc(HEADLINES[WITHHELD]) in page
                   and "reference nonconvergence (ConvergenceWarning at max_iter 2000)" in page
                   and f"{B} comparison: withheld." in page and "Not run" in page))
    checks.append(("P: a season not replayed makes the replay incomplete, not 'not reproduced'",
                   "Replay incomplete" in page and "Not reproduced" not in page))
    checks.append(("withheld season is never shown as zero", f">Withheld</b><span>Bar conditions, {B}" in page
                   and f"McFadden skill, {B}" not in page))
    expect_fail("category refused when a season is withheld",
                mutated(lambda R: withhold(R, decision=base["bar"]["decision"])), "comparison is withheld")
    expect_fail("'withheld' refused when no season is withheld",
                mutated(lambda R: R["bar"].update(decision=WITHHELD)), "approved bar gives 'real_but_below_bar'")

    def withhold_with_numbers(R):
        withhold(R)
        R["bar"]["seasons"][1]["delta_logloss"] = -0.001
    expect_fail("withheld comparison with numbers refused", mutated(withhold_with_numbers), "carries no comparison numbers")
    expect_fail("unknown decision refused", mutated(lambda R: R["bar"].update(decision="withdrawn")), "must be one of")

    # --- A, B, C ---
    expect_fail("A: missing group refused", mutated(lambda R: R["ablation"]["rows"].pop()), "A: ablation groups")

    def wide(R):
        p = R["ablation"]["rows"][0]["per_season"][0]
        p["ci995"] = [p["ci95"][0] + 1e-6, p["ci995"][1]]
    expect_fail("A: 99.5% interval must contain the 95% interval", mutated(wide), "must contain the 95%")
    expect_fail("B: a context group added to itself refused",
                mutated(lambda R: R["add_one"]["rows"].append(copy.deepcopy(R["ablation"]["rows"][0]))), "B: add_one groups")
    expect_fail("C: other repeat count refused", mutated(lambda R: R["permutation"].update(repeats=3)), "repeats must be 5")

    # --- D, E ---
    def drop_pair(R):
        R["interactions"]["pairs"] = [p for p in R["interactions"]["pairs"] if frozenset(p["pair"]) != frozenset(PLAYER_PAIR)]
    expect_fail("D: missing declared pair refused", mutated(drop_pair), "every declared pair")

    def wrong_flag(R):
        next(p for p in R["interactions"]["pairs"] if not p["declared"])["declared"] = True
    expect_fail("D: undeclared pair flagged as declared refused", mutated(wrong_flag), "declared pairs are")

    def six_pairs(R):
        R["interactions"]["pairs"].append({"pair": ["after_timeout", "clock"], "declared": False,
                                           "per_season": [{"season": A, "mean_abs": 0.001}]})
    expect_fail("D: more than five other pairs refused", mutated(six_pairs), "top 5 other pairs")

    def shap_out(R, pdp=True):
        R["shap"][WITHHELD] = {B: "additivity check failed: max error 3.2e-06"}
        for f in R["shap"]["features"]:
            f["per_season"] = [p for p in f["per_season"] if p["season"] != B]
        if pdp:
            R["pdp"][WITHHELD] = {B: "SHAP values withheld (no substitute ranking)"}
            for f in R["pdp"]["features"]:
                f["curves"] = [c for c in f["curves"] if c["season"] != B]
        for r in R["players"]["reads"]:
            for p in r["per_season"]:
                if p["season"] == B:
                    p.pop("mean_abs_shap", None)
    page = expect_ok("D/E: SHAP withheld for a season renders", mutated(shap_out))
    checks.append(("D/E: withheld SHAP reason shown", "additivity check failed: max error 3.2e-06" in page
                   and "SHAP values withheld (no substitute ranking)" in page))
    expect_fail("E: partial dependence kept when SHAP is withheld refused", mutated(lambda R: shap_out(R, pdp=False)),
                "E: partial dependence is withheld")

    def shap_still_given(R):
        R["shap"][WITHHELD] = {B: "additivity check failed"}
        R["pdp"][WITHHELD] = {B: "SHAP values withheld"}
    expect_fail("D: values for a withheld season refused", mutated(shap_still_given), "withheld season carries no values")

    def ice_order(R):
        c = R["pdp"]["features"][0]["curves"][0]
        c["ice_centred_p10"][2] = c["ice_centred_p90"][2] + 0.01
    expect_fail("E: centred ICE quantiles out of order refused", mutated(ice_order), "out of order")

    # --- F ---
    expect_fail("F: a missing network refused",
                mutated(lambda R: R["models"]["rows"].__setitem__(slice(None), [r for r in R["models"]["rows"]
                                                                               if r["id"] != "nn_fused_transformer"])),
                "F: models.rows ids")
    expect_fail("F: an undeclared paired comparison refused",
                mutated(lambda R: R["models"]["paired"][0].update(versus="reference")), "F: models.paired")

    def logistic_out(R):
        row = find(R["models"]["rows"], id="logistic_all_features")
        row.pop("per_season")
        row[WITHHELD] = "ConvergenceWarning at max_iter 5000 (never changed)"
    page = expect_ok("F: a withheld family renders", mutated(logistic_out))
    checks.append(("F: withheld family reason shown", "ConvergenceWarning at max_iter 5000 (never changed)" in page))

    # --- G, H, I ---
    expect_fail("G: undeclared subset refused",
                mutated(lambda R: R["where"]["groups"][0]["rows"][0].update(subset="Era 1")), "G: where subset")

    def eleven(R):
        R["foul_types"]["rows"][1]["per_season"][0]["top_features"] += ["x"] * 2
    expect_fail("H: more than ten top features refused", mutated(eleven), "top 10 features")

    def types_out(R):
        p = R["foul_types"]["rows"][1]["per_season"][1]
        p.pop("top_features")
        p["top_features_withheld"] = "y_shooting additivity check failed"
    page = expect_ok("H: withheld top features render", mutated(types_out))
    checks.append(("H: withheld top features reason shown", "y_shooting additivity check failed" in page))
    expect_fail("I: a missing read feature refused",
                mutated(lambda R: R["players"]["reads"].pop(0)), "I: features of the bigs read")

    def shap_on_pdp_read(R):
        find(R["players"]["reads"], read="hack_a_player")["per_season"][0]["mean_abs_shap"] = 0.01
    expect_fail("I: SHAP value on a PDP-only read refused", mutated(shap_on_pdp_read), "mean_abs_shap is reported only")

    def empty_read(R):
        p = find(R["players"]["reads"], read="hack_a_player")["per_season"][1]
        for k in ("x", "pd", "ice_centred_p10", "ice_centred_p50", "ice_centred_p90"):
            p.pop(k)
        p["empty"] = "no non-missing off_lineup_ft_pct_min in the filtered rows"
    page = expect_ok("I: an empty read renders", mutated(empty_read))
    checks.append(("I: empty read reason shown", "no non-missing off_lineup_ft_pct_min in the filtered rows" in page))
    checks.append(("I: Pearson and Spearman shown", "Pearson / Spearman" in page))

    # --- J, K, L, M, N ---
    def old_official(R):
        o = R["referees"]["officials_top"][0]
        o["effect"] = o.pop("conditional_mode")
    expect_fail("J: posterior-mean field names refused", mutated(old_official), "missing 'conditional_mode'")

    def unbounded(R):
        R["referees"]["variance"][0]["s_official_ci95"][1] = None
    page = expect_ok("J: profile interval reaching the bound renders", mutated(unbounded))
    checks.append(("J: unbounded upper end shown", "unbounded (reaches 3)" in page))

    def empty_arena(R):
        R["crowd"]["l2m_fits"][0]["terms"][1]["term"] = "defense_home:empty_arena"
    expect_fail("K: empty-arena term refused", mutated(empty_arena), "no empty-arena term")

    def fitted_last(R):
        R["crowd"]["l2m_fits"][2] = copy.deepcopy(R["crowd"]["l2m_fits"][1]) | {"season": B}
    expect_fail("K: a fitted second-test-season L2M set refused", mutated(fitted_last), "reported as missing")

    def dropped(R):
        f = R["crowd"]["l2m_fits"][1]
        f["terms"] = [t for t in f["terms"] if t["term"] != "defense_home:attendance"]
        f["dropped_terms"] = [{"term": "defense_home:attendance", "reason": "constant in the fit set (402 games, 0 of the "
                                                                            "other value)"}]
    page = expect_ok("K: a dropped constant term renders", mutated(dropped))
    checks.append(("K: dropped term reason shown", "defense_home:attendance dropped before fitting" in page))

    def recent_in_lags(R):
        f = find(R["history"]["models"], model="lags")["fits"][0]
        f["terms"].append({"term": "recent_foul", "estimate": 0.01, "ci95": [0.0, 0.02]})
    expect_fail("L: recent_foul in the lags model refused", mutated(recent_in_lags), "L: terms of the lags model")

    def rows_differ(R):
        find(R["history"]["models"], model="lags")["fits"][0]["rows"] += 1
    expect_fail("L: different rows in the two models refused", mutated(rows_differ), "same rows")
    expect_fail("M: undeclared extrapolation multiple refused",
                mutated(lambda R: R["learning_curve"]["extrapolation"][0].update(multiple=3)), "multiple must be one of")
    expect_fail("N: undeclared classification subset refused",
                mutated(lambda R: R["calibration"]["classification"]["rows"][0].update(subset="All possessions")),
                "N: classification subset")

    # --- P: agreement with the declared tolerances and float slack ---
    def at_tolerance(R):
        main = {s["season"]: s for s in R["bar"]["seasons"]}
        for r in R["replay"]["seasons"]:
            m = main[r["season"]]
            r["mcfadden_replay"] = m["mcfadden"] + REPLAY_MCFADDEN_TOL
            r["ci_replay"] = [v + REPLAY_ENDPOINT_TOL for v in m["delta_logloss_ci95"]]
    page = expect_ok("P: replay at the tolerance renders", mutated(at_tolerance))
    checks.append(("P: agreement at the tolerance (float slack)", "An independent replay reproduces the primary results" in page))

    def beyond(R):
        at_tolerance(R)
        R["replay"]["seasons"][0]["mcfadden_replay"] += 1e-6
    page = expect_ok("P: replay beyond the tolerance renders", mutated(beyond))
    checks.append(("P: disagreement reported as not reproduced", "Not reproduced" in page))

    def one_not_run(R):   # the first season replayed and agreeing, the second not run: incomplete, never a failure
        at_tolerance(R)
        R["replay"]["seasons"][1] = {"season": B, WITHHELD: "replay not run: archives unavailable"}
        R["replay"].update(decision_replay=WITHHELD, decision_computed=False)
    page = expect_ok("P: a replay run for one season only renders", mutated(one_not_run))
    checks.append(("P: one season not replayed is incomplete", "Replay incomplete" in page and "Not reproduced" not in page
                   and "not computed" in page and "spec 10P" in page))
    expect_fail("P: a computed decision with a season not replayed refused",
                mutated(lambda R: (one_not_run(R), R["replay"].update(decision_computed=True))), "decision_computed")
    expect_fail("P: a bundle verdict differing from the recomputed one refused",
                mutated(lambda R: (one_not_run(R), R.update(bundle={
                    "version": BUNDLE_VERSION, "kind": "synthetic-dry-run", "decision": {"category": R["bar"]["decision"]},
                    "inputs": [{"role": "self-test", "path": "none", "sha256": "ab" * 32}],
                    "replay": {"agreement": "reproduced"}}))), "replay agreement")

    # --- F8, F11: p-values and bar values next to a threshold ---
    def tiny_p(R):
        R["bar"]["seasons"][0]["delong_p"] = 5.98e-102
    page = expect_ok("DeLong p below the display floor renders", mutated(tiny_p))
    row = page.split("DeLong p (sensitivity)", 1)[1].split("</tr>", 1)[0]
    checks.append(("DeLong p below 1e-4 shown as < 0.0001, never 0.0000", "&lt; 0.0001" in row and "0.0000" not in row))

    def near_bar(R):
        row = R["bar"]["seasons"][0]
        row["mcfadden"] = BAR_MCFADDEN - 4e-6
        row["delta_logloss_ci95"] = [row["delta_logloss_ci95"][0], -4e-6]
        R["bar"]["decision"] = bar_decision([{"stat": True, "prac": False},
                                             {"stat": R["bar"]["seasons"][1]["delta_logloss_ci95"][1] < 0,
                                              "prac": R["bar"]["seasons"][1]["mcfadden"] >= BAR_MCFADDEN}])
        R["replay"]["decision_replay"] = R["bar"]["decision"]
    page = expect_ok("bar values next to the thresholds render", mutated(near_bar))
    checks.append(("bar values printed on their side of the threshold", "0.019996" in page and "−0.000004" in page))

    # --- F4: a variance component at its lower bound ---
    def at_bound(R):
        for v in R["referees"]["variance"]:
            v.update(s_game=0.0001, game_at_lower_bound=True, share=0.999996,
                     share_note="point estimate; near 1 by construction when s_g is at its lower bound")
    page = expect_ok("J: a component at its lower bound renders", mutated(at_bound))
    checks.append(("J: share not identified at the bound, never in the title", "not identified (s_g at the lower bound)"
                   in page and "share is not identified" in page and "100%" not in page.split("</h2>", 9)[-1][:0]
                   and "Officials' share of between-game variance: 100%" not in page))

    # --- F3: a step that failed for one season shows its reason and the other season's values ---
    def groups_one_season(R):
        for key in ("ablation", "add_one", "permutation"):
            for r in R[key]["rows"]:
                r["per_season"] = [p for p in r["per_season"] if p["season"] != B]
        R["meta"]["withheld_seasons"] = {"groups": {B: "analysis A failed: RuntimeError: synthetic"}}
    page = expect_ok("groups failed for one season renders the other", mutated(groups_one_season))
    checks.append(("per-season reason shown and no two-season claim", f"{B} results of this section: withheld." in page
                   and "Analysis A failed: RuntimeError: synthetic" in page
                   and "interval above 0 in both seasons" not in page))
    expect_fail("per-season reason for an unknown season refused",
                mutated(lambda R: R["meta"].update(withheld_seasons={"groups": {"Test Z": "x"}})), "not a test season")

    # Real-results path, with fictitious far-future season labels (never real seasons) injected as the declared ones.
    real = json.loads(json.dumps(base).replace(A, "2098-99").replace(B, "2099-00"))
    real["meta"]["sample"] = False
    fiction = {"test_seasons": ("2098-99", "2099-00"), "declared_coverage": {"2099-00": note}}
    expect_fail("real results: undeclared test seasons refused", copy.deepcopy(real), "declared test seasons")
    R = copy.deepcopy(real)
    del R["seasons"]["coverage_notes"]
    expect_fail("real results: missing coverage note refused", R, "declared coverage note verbatim", **fiction)
    expect_fail("real results: placeholder hashes refused", copy.deepcopy(real), "64-hex sha256", **fiction)
    good = "ab" * 32
    real["provenance"].update(spec_sha256=good, manifest_sha256=good, feature_table_digest=good,
                              freeze_commit="cd" * 20, freeze_tag="no-such-tag-for-self-test")
    for r in real["provenance"]["receipts"]:
        r["receipt_sha256"] = good
    expect_fail("real results: a tag other than the freeze tag refused", copy.deepcopy(real), f"'{FREEZE_TAG}'", **fiction)
    real["provenance"]["freeze_tag"] = FREEZE_TAG
    expect_fail("real results: another replay script refused", copy.deepcopy(real), "replay.script must be", **fiction)
    real["replay"].update(script=REPLAY_SCRIPT, script_sha256=good)
    expect_fail("real results: no bundle block refused", copy.deepcopy(real), "results bundle", **fiction)
    real["bundle"] = {"version": BUNDLE_VERSION, "kind": "study", "decision": {"category": real["bar"]["decision"]},
                      "freeze": {"manifest_sha256": good, "tag_commit": "cd" * 20, "spec_sha256": good},
                      "ledger_sha256": "ef" * 32,
                      "anchor": {"tag_commit": "cd" * 20, "manifest_sha256": good, "ledger_sha256": "ef" * 32},
                      "inputs": [{"role": f"runner:{r['season']}", "path": "receipt.json", "sha256": good}
                                 for r in real["provenance"]["receipts"]], "checks": ["self-test"]}
    R = copy.deepcopy(real)
    del R["bundle"]["anchor"]
    expect_fail("real results: a study bundle without its git anchor refused", R, "bundle.anchor", **fiction)
    R = copy.deepcopy(real)
    R["bundle"]["freeze"]["manifest_sha256"] = "ef" * 32
    expect_fail("real results: bundle freeze differing from provenance refused", R, "bundle's verified freeze", **fiction)
    R = copy.deepcopy(real)
    R["bundle"]["kind"] = "synthetic-dry-run"
    expect_fail("real results: a synthetic bundle refused", R, "bundle.kind", **fiction)
    R = copy.deepcopy(real)
    R["bundle"]["inputs"] = R["bundle"]["inputs"][:1]
    expect_fail("real results: a receipt outside the verified inputs refused", R, "not a verified bundle input",
                **fiction)
    try:
        validate(copy.deepcopy(real), **fiction)
        checks.append(("real results: validation passes", True))
    except ResultsError as exc:
        print(f"  real results: validation passes: refused: {exc}")
        checks.append(("real results: validation passes", False))
    expect_fail("real results: freeze tag not at the declared commit refused", real, ("does not exist", "points at"),
                **fiction)
    # Bundle directories (ingest_results.py): the checksum list must cover exactly results.json.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        sample_bundle = copy.deepcopy(base)
        sample_bundle["bundle"] = {"version": BUNDLE_VERSION, "kind": "synthetic-dry-run",
                                   "decision": {"category": base["bar"]["decision"]},
                                   "inputs": [{"role": "self-test", "path": "none", "sha256": "ab" * 32}]}
        data = json.dumps(sample_bundle).encode()

        def bundle_dir(name, sums=None, extra=False):
            d = Path(tmp) / name
            d.mkdir()
            (d / BUNDLE_RESULTS).write_bytes(data)
            (d / BUNDLE_SUMS).write_text(sums if sums is not None else
                                         f"{hashlib.sha256(data).hexdigest()}  {BUNDLE_RESULTS}\n", encoding="utf-8")
            if extra:
                (d / "notes.txt").write_text("x", encoding="utf-8")
            return d

        def bundle_check(name, d, needle=None):
            try:
                raw_b, R_b = load_bundle(d)
                render(R_b, input_bytes=raw_b, template=template)
                checks.append((name, needle is None))
            except ResultsError as exc:
                checks.append((name, needle is not None and needle in str(exc)))
        bundle_check("bundle: a verified sample bundle renders", bundle_dir("ok"))
        bundle_check("bundle: a wrong checksum refused", bundle_dir("bad", sums=f"{'0' * 64}  {BUNDLE_RESULTS}\n"),
                     "does not match")
        bundle_check("bundle: an extra file refused", bundle_dir("extra", extra=True), "must hold only")
        bundle_check("bundle: a checksum list naming another file refused",
                     bundle_dir("other", sums=f"{'0' * 64}  other.json\n"), "must list exactly")
    # Decision rule on all four outcomes, and withheld (foul_spec.decision_category).
    mk = lambda st, pr: {"stat": st, "prac": pr}  # noqa: E731
    checks.append(("rule: useful", bar_decision([mk(1, 1), mk(1, 1)]) == "useful"))
    checks.append(("rule: below bar", bar_decision([mk(1, 1), mk(1, 0)]) == "real_but_below_bar"))
    checks.append(("rule: unsupported", bar_decision([mk(0, 1), mk(0, 0)]) == "unsupported"))
    checks.append(("rule: inconclusive", bar_decision([mk(1, 1), mk(0, 1)]) == "inconclusive"))
    checks.append(("rule: withheld", bar_decision([mk(1, 1), {"withheld": "row-set difference"}]) == WITHHELD))
    checks.append(("nice ticks cover range", nice(-0.0031, 0.0007)[0] <= -0.0031 and nice(-0.0031, 0.0007)[1] >= 0.0007))
    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"{'ok  ' if ok else 'FAIL'} {n}")
    print(f"{len(checks) - len(failed)}/{len(checks)} self-test checks passed")
    return 1 if failed else 0


def main(argv=None) -> int:
    foul_guard.install()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--results", type=Path, help="sample results JSON (foul-predictor-results-v1); real results are "
                                                 "read only with --bundle")
    ap.add_argument("--bundle", type=Path, help="results bundle directory written by ingest_results.py")
    ap.add_argument("--output", type=Path, help="HTML file to write; must not exist")
    ap.add_argument("--template", type=Path, default=TEMPLATE)
    ap.add_argument("--repo", type=Path, default=None, help="git repository holding the freeze tag (real results)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing output (sample renders only)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if bool(a.results) == bool(a.bundle) or not a.output:
        ap.error("give --output and exactly one of --bundle or --results")
    try:
        raw, R = load_bundle(a.bundle) if a.bundle else load(a.results)
        sample = isinstance(R, dict) and isinstance(R.get("meta"), dict) and R["meta"].get("sample") is True
        if a.results and not sample:
            raise ResultsError("real results are read only from a verified results bundle: use --bundle")
        if a.output.exists() and not (a.force and sample):
            raise ResultsError(f"{a.output} exists; results pages are never overwritten (use a new path)")
        page = render(R, input_bytes=raw, template=a.template.read_text(encoding="utf-8"), repo=a.repo)
    except ResultsError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except (TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
        print(f"refused: malformed results file ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 2
    a.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(a.output, "w" if (a.force and sample) else "x", encoding="utf-8") as handle:
            handle.write(page)
    except FileExistsError:
        print(f"refused: {a.output} exists; results pages are never overwritten (use a new path)", file=sys.stderr)
        return 2
    print(f"wrote {a.output} ({len(page.encode()):,} bytes, sha256 {hashlib.sha256(page.encode()).hexdigest()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
