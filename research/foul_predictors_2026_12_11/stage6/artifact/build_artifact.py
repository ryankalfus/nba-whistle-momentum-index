#!/usr/bin/env python3
"""Render a foul-predictor results JSON (schema ``foul-predictor-results-v1``) into one
self-contained HTML page for a private results Artifact.

    python build_artifact.py --results RESULTS.json --output PAGE.html
    python build_artifact.py --self-test

Standard library plus the repository's ``whistle_research.foul_guard`` (installed first in
``main``, like every foul-study entry point). All charts are inline HTML/SVG generated here;
the page loads no script library. Every input string is escaped. The builder fails closed:
it refuses a results file whose decision category disagrees with the approved bar applied
to its own numbers, whose bar parameters differ from the approved ones, that carries banned
wording or the dropped residual-WMI analysis, or (for real results) whose test seasons are
not exactly 2024-25 and 2025-26, that lacks the declared 2025-26 coverage note, or whose
provenance hashes or freeze tag (local and on origin) cannot be verified. Sample files may
not carry real season labels, so no synthetic number can sit beside a protected season.
The decision enum, bar parameters, declared seasons and coverage note come from
``../bar_contract.json``, shared with the explorer.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import html
import json
import math
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "foul-predictor-results-v1"
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
from whistle_research import foul_guard  # noqa: E402

TEMPLATE = HERE / "template.html"
SAMPLE = HERE / "sample_results.json"
CONTRACT = json.loads((HERE.parent / "bar_contract.json").read_text(encoding="utf-8"))

# Approved bar (research/foul_predictors_2026_12_11/PROPOSED_BAR.md); never changes.
BAR_MCFADDEN = CONTRACT["threshold_mcfadden"]
BAR_LEVEL = CONTRACT["interval_level"]
BAR_RESAMPLES = CONTRACT["bootstrap_resamples"]
TEST_SEASONS = tuple(CONTRACT["test_seasons"])
COVERAGE = dict(CONTRACT["coverage_notes"])
REPLAY_MCFADDEN_TOL = 0.002
REPLAY_ENDPOINT_TOL = 0.0005
CATEGORIES = {
    "useful": "Useful",
    "real_but_below_bar": "Real but below the bar",
    "unsupported": "Unsupported",
    "inconclusive": "Inconclusive",
}
if list(CATEGORIES) != CONTRACT["decisions"]:
    raise RuntimeError("build_artifact categories differ from bar_contract.json")
RULES = {
    "useful": "Useful: both conditions hold in both test seasons.",
    "real_but_below_bar": "Real but below the bar: the statistical condition holds in both seasons, "
                          "but McFadden skill is below 0.02 in at least one.",
    "unsupported": "Unsupported: the statistical condition fails in both seasons.",
    "inconclusive": "Inconclusive: any other split between seasons.",
}
HEADLINES = {
    "useful": "Possession-start information clears the foul-prediction bar in both test seasons",
    "real_but_below_bar": "The model beats the context baseline in both test seasons but stays below the skill bar",
    "unsupported": "The model does not beat the context baseline in either test season",
    "inconclusive": "The two test seasons disagree, so the result is inconclusive",
}
SECTIONS = [
    ("bar", "Bar test"), ("models", "Models"), ("where", "Where"), ("groups", "Feature groups"),
    ("attribution", "Attribution"), ("types", "Foul types"), ("players", "Players"),
    ("referees", "Referees"), ("crowd", "Crowd"), ("history", "History"),
    ("learning", "Learning curve"), ("calibration", "Calibration"), ("playoffs", "Playoffs"),
    ("replay", "Replay"), ("provenance", "Provenance"),
]
# Keys of the results file each section reads. A missing key fails unless the section is
# listed in meta.omitted_sections with a reason.
SECTION_KEYS = {
    "bar": ["bar"], "models": ["model", "models"], "where": ["where"],
    "groups": ["ablation", "add_one", "permutation"], "attribution": ["shap", "interactions", "pdp"],
    "types": ["foul_types"], "players": ["players"], "referees": ["referees"], "crowd": ["crowd"],
    "history": ["history"], "learning": ["learning_curve"], "calibration": ["calibration"],
    "playoffs": ["playoffs_descriptive"], "replay": ["replay"], "provenance": ["provenance"],
}
TOP_LEVEL = {"schema", "meta", "seasons", *[k for ks in SECTION_KEYS.values() for k in ks]}
DROPPED = {"residual_wmi", "wmi", "residual"}  # residual WMI dropped by the owner, 2026-12-11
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


def walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_keys(v)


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


def fci(c, d=3) -> str:
    return DASH if c is None else f"[{fx(c[0], d)}, {fx(c[1], d)}]"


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
    """Decision category from per-season (statistical, practical) conditions."""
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
        s = {
            "season": r["season"],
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
    dropped = sorted({k for k in walk_keys(R) if str(k).lower() in DROPPED})
    if dropped:
        raise ResultsError(f"residual WMI was dropped from the study (owner, 2026-12-11); remove {dropped}")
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
    omitted = meta.get("omitted_sections", {})
    if not isinstance(omitted, dict):
        raise ResultsError("meta.omitted_sections must map section id to reason")
    for sid, reason in omitted.items():
        if sid not in SECTION_KEYS or sid in ("bar", "provenance", "replay"):
            raise ResultsError(f"meta.omitted_sections: '{sid}' cannot be omitted")
        text(reason, f"meta.omitted_sections.{sid}")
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
    if declared not in CATEGORIES:
        raise ResultsError(f"bar.decision must be one of {sorted(CATEGORIES)}")
    computed = bar_decision(rows)
    if declared != computed:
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
            if not HEX64.match(str(need(r, "receipt_sha256", "receipt"))):
                raise ResultsError("receipt_sha256 must be a 64-hex sha256")
    return {"sample": sample, "test": test, "rows": rows, "decision": computed, "omitted": omitted, "coverage": notes}


def verify_tag(tag, commit, repo) -> None:
    """Real results only: the freeze tag must exist locally and on origin, and point at the declared commit."""
    try:
        got = subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"],
                             capture_output=True, text=True, check=False)
        remote = subprocess.run(["git", "-C", str(repo), "ls-remote", "--tags", "origin", f"refs/tags/{tag}",
                                 f"refs/tags/{tag}^{{}}"], capture_output=True, text=True, check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:  # git missing or the remote unreachable
        raise ResultsError(f"cannot verify freeze tag: {exc}") from exc
    if got.returncode != 0:
        raise ResultsError(f"freeze tag '{tag}' does not exist in {repo}")
    if got.stdout.strip() != commit:
        raise ResultsError(f"freeze tag '{tag}' points at {got.stdout.strip()}, not {commit}")
    refs = dict(line.split("\t")[::-1] for line in remote.stdout.splitlines() if "\t" in line)
    on_origin = refs.get(f"refs/tags/{tag}^{{}}", refs.get(f"refs/tags/{tag}"))
    if remote.returncode != 0 or on_origin != commit:
        raise ResultsError(f"freeze tag '{tag}' is not on origin at {commit}")


# ----------------------------------------------------------------------------- sections

def section(sid, title, dek, body, F) -> str:
    stamp = f'<p class="smp">{SAMPLE_LABEL}</p>' if F["sample"] else ""
    dek_html = f'<p class="dek">{dek}</p>' if dek else ""
    return f'<section class="band" id="{sid}"><div class="wrap">{stamp}<h2>{esc(title)}</h2>{dek_html}{body}</div></section>'


def per_season(lst, where, test):
    rows = {need(x, "season", where): x for x in items(lst, where)}
    return [rows[s] for s in test if s in rows] + [x for s, x in rows.items() if s not in test]


def coverage_html(F) -> str:
    """The declared coverage note of every test season that has one (2025-26 playoffs gap)."""
    return "".join(f'<p class="note coverage" role="note"><b>{esc(label)} coverage.</b> {esc(note)}</p>'
                   for label, note in F["coverage"].items())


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
           f'<p class="badge">Decision: {esc(CATEGORIES[dec])}</p>']
    ent = []
    for s in rows:
        extra = (f"<small>{flag(s['prac'], 'Skill at or above 0.02', 'Skill below 0.02')}</small>"
                 f"<small>{flag(s['stat'], 'Interval below 0', 'Interval reaches 0')}</small>")
        ent.append((fx(s["mcf"], 4), f"McFadden skill, {s['season']}", extra))
    out.append(tiles(ent))
    out.append('<p class="note">Bar: skill at least 0.02 over the pooled training base rate, and the 95% whole-game '
               "bootstrap interval of the per-possession log-loss difference against the frozen context logistic "
               "entirely below 0, in each test season.</p></div><div>")
    skill_rows = [{"label": s["season"], "items": [
        {"cls": C.cls(s["season"]), "name": "Main model", "est": s["mcf"], "note": "model"},
        {"cls": C.cls(s["season"]), "name": "Context reference", "est": s["mcf_ref"], "hollow": True, "note": "reference"}]}
        for s in rows]
    out.append("<h3>Skill against the bar</h3>")
    out.append(forest(skill_rows, d=4, zero=True, refs=[(BAR_MCFADDEN, "Bar 0.02")], label="McFadden skill by test season", keys=False,
                      caption="Filled: main model. Hollow: frozen context logistic reference."))
    diff_rows = [{"label": s["season"], "items": [{"cls": C.cls(s["season"]), "name": s["season"], "est": s["dll"], "ci": s["ci"]}]} for s in rows]
    out.append("<h3>Log-loss difference against the reference</h3>")
    out.append(forest(diff_rows, d=4, label="Paired log-loss difference", keys=False,
                      caption="Model minus reference, mean per possession, with the 95% whole-game bootstrap interval "
                              "(2,000 resamples). Left of zero: the model predicts better."))
    out.append("</div></div>")
    return "".join(out)


def sec_bar(R, F, C) -> str:
    bar, rows = R["bar"], F["rows"]
    head = ["Metric"] + [s["season"] for s in rows]

    def g(key, d=3, w="bar"):
        return [esc(fx(num(s["raw"].get(key), f"{w}.{key}", none=True), d)) for s in rows]

    def gci(key, d=4):
        return [esc(fci(ci(s["raw"].get(key), f"bar.{key}", none=True), d)) for s in rows]

    body = [
        ["Games"] + [esc(fint(s["games"])) for s in rows],
        ["Possessions"] + [esc(fint(s["possessions"])) for s in rows],
        ["McFadden skill, main model"] + [esc(fx(s["mcf"], 4)) for s in rows],
        ["McFadden skill, reference"] + [esc(fx(s["mcf_ref"], 4)) for s in rows],
        ["Log-loss difference, model − reference"] + [esc(fx(s["dll"], 5)) for s in rows],
        ["95% interval"] + [esc(fci(s["ci"], 5)) for s in rows],
        ["Statistical condition"] + [flag(s["stat"]) for s in rows],
        ["Practical condition"] + [flag(s["prac"]) for s in rows],
        ["ROC AUC, main model"] + g("auc"),
        ["ROC AUC, reference"] + g("auc_reference"),
        ["AUC difference"] + g("delta_auc", 4),
        ["AUC difference, 95% interval"] + gci("delta_auc_ci95"),
        ["DeLong p (sensitivity)"] + g("delong_p", 4),
        ["PR AUC"] + g("pr_auc"),
        ["Brier skill"] + g("brier_skill", 4),
        ["Calibration slope"] + g("calibration_slope"),
        ["Calibration intercept"] + g("calibration_intercept"),
    ]
    rules = "".join(f'<li class="{"on" if k == F["decision"] else ""}">{esc(v)}</li>' for k, v in RULES.items())
    base = num(bar.get("base_rate_training"), "bar.base_rate_training", none=True)
    dek = ("Primary metric: McFadden skill, 1 − LL(model) / LL(base), where the base is a constant prediction "
           f"equal to the pooled training-season foul rate ({esc(fx(base, 4))}). Secondary metrics are reported, not pass/fail.")
    body_html = table(head, body) + coverage_html(F) + '<h3>Decision rule</h3><ol class="rules">' + rules + "</ol>"
    body_html += '<p class="note">The highlighted rule is the one this page\'s numbers satisfy; the builder recomputes it and refuses a mismatch.</p>'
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
        ("Tuning log loss", esc(fx(num(m.get("tuning_logloss"), "model.tuning_logloss", none=True), 5))),
        ("Tuning calibration slope", esc(fx(num(m.get("tuning_calibration_slope"), "model.tuning_calibration_slope", none=True), 3))),
        ("Platt scaling applied", "Yes" if m.get("platt_applied") else "No"),
    ]
    sel_html = '<dl class="kv">' + "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in sel) + "</dl>"
    mrows = items(need(R["models"], "rows", "models"), "models.rows")
    skill, delta, means = [], [], []
    for r in mrows:
        name = text(need(r, "name", "models.rows[]"), "models.rows[].name")
        ps = per_season(need(r, "per_season", name), name, F["test"])
        its, dits = [], []
        for p in ps:
            w = f"models[{name}][{p['season']}]"
            mc = num(need(p, "mcfadden", w), w + ".mcfadden")
            its.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": mc,
                        "note": f"AUC {fx(num(p.get('auc'), w + '.auc', none=True), 3)}"})
            dl = num(p.get("delta_logloss"), w + ".delta_logloss", none=True)
            if dl is not None:
                dits.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": dl,
                             "ci": ci(p.get("delta_logloss_ci95"), w + ".delta_logloss_ci95", none=True)})
        sub = r.get("kind")
        skill.append({"label": name, "sub": sub, "items": its})
        if dits:
            delta.append({"label": name, "sub": sub, "items": dits})
        if r.get("kind") != "reference":
            means.append((sum(i["est"] for i in its) / len(its), name))
    best = max(means)[1] if means else None
    paired = []
    for r in R["models"].get("paired", []):
        lab = text(need(r, "label", "models.paired[]"), "models.paired[].label")
        paired.append({"label": lab, "items": [
            {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
             "est": num(need(p, "delta_logloss", lab), lab), "ci": ci(need(p, "ci95", lab), lab)}
            for p in per_season(need(r, "per_season", lab), lab, F["test"])]})
    body = sel_html
    body += "<h3>Held-out skill by model family</h3>" + forest(
        skill, d=4, refs=[(BAR_MCFADDEN, "Bar 0.02")], label="McFadden skill by model",
        caption="All families scored on identical rows. Value column adds ROC AUC.")
    if delta:
        body += "<h3>Each family against the context reference</h3>" + forest(
            delta, d=4, label="Log-loss difference against reference",
            caption="Model minus reference, per possession, with 95% whole-game bootstrap intervals. Left of zero is better.")
    if paired:
        body += "<h3>Declared paired comparisons</h3>" + forest(
            paired, d=4, label="Paired comparisons",
            caption="Does raw event history add information beyond the hand-built features? Left of zero: the first-named model is better.")
    # No skill intervals per family here, so the title makes no ranking claim.
    title = "Held-out skill by model family" if best else "Model families"
    return section("models", title, "The tuning fold chose the learner, iterations and calibration; test seasons were not used for any choice.", body, F)


def sec_where(R, F, C) -> str:
    groups = items(need(R["where"], "groups", "where"), "where.groups")
    body = []
    for g in groups:
        gt = text(need(g, "title", "where.groups[]"), "where.groups[].title")
        by_subset, trows = {}, []
        for r in items(need(g, "rows", gt), gt):
            w = f"where[{gt}]"
            sub = text(need(r, "subset", w), w + ".subset")
            season = text(need(r, "season", w), w + ".season")
            src = text(need(r, "source", w), w + ".source")
            mtb = num(need(r, "mcfadden_train_base", w), w + ".mcfadden_train_base")
            msb = num(r.get("mcfadden_subset_base"), w + ".mcfadden_subset_base", none=True)
            auc = num(r.get("auc"), w + ".auc", none=True)
            dl = num(r.get("delta_logloss"), w + ".delta_logloss", none=True)
            dci = ci(r.get("delta_logloss_ci95"), w + ".delta_logloss_ci95", none=True)
            by_subset.setdefault(sub, []).append({"cls": C.cls(season), "name": C.legend_name(season), "est": mtb,
                                                  "note": "" if season in F["test"] else f"({season}, {src})"})
            trows.append([esc(sub), esc(season), esc(src), esc(fx(mtb, 4)), esc(fx(msb, 4)), esc(fx(auc, 3)),
                          esc(fx(dl, 5)) + " " + esc(fci(dci, 5)), esc(fint(r.get("possessions")))])
        frows = [{"label": k, "items": v} for k, v in by_subset.items()]
        body.append(f"<h3>{esc(gt)}</h3>" + forest(frows, d=4, bars=True, refs=[(BAR_MCFADDEN, "Bar 0.02")],
                                                    label=f"McFadden skill, {gt}"))
        body.append(numbers(table(["Subset", "Season", "Source", "McFadden (training base)", "McFadden (subset base)",
                                   "ROC AUC", "Δ vs reference [95%]", "Possessions"], trows, stack=True),
                            "All metrics, including skill against the subset's own base rate"))
    dek = ("Main-model skill within subsets of the test seasons, against the pooled training base rate. Rows from "
           f"training seasons come from out-of-fold or tuning predictions and are labelled “{esc(C.other_name)}”.")
    return section("where", "Where predictability lives", dek, "".join(body), F)


def sec_groups(R, F, C) -> str:
    def grp_rows(rows, where, keys):
        out, means = [], []
        for r in items(rows, where):
            gname = text(need(r, "group", where), where + ".group")
            its = []
            for p in per_season(need(r, "per_season", gname), f"{where}[{gname}]", F["test"]):
                w = f"{where}[{gname}][{p['season']}]"
                it = {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
                      "est": num(need(p, keys[0], w), w + "." + keys[0])}
                if "ci95" in keys:
                    it["ci"] = ci(need(p, "ci95", w), w + ".ci95")
                if "ci995" in keys:
                    it["ci2"] = ci(need(p, "ci995", w), w + ".ci995")
                    ph = num(need(p, "p_holm", w), w + ".p_holm")
                    it["note"] = "p(Holm) " + ("<0.001" if ph < 0.001 else fx(ph, 3))
                if "sd" in keys:
                    sd = num(need(p, "sd", w), w + ".sd")
                    it.update(ci=(it["est"] - sd, it["est"] + sd), hide_ci=True, note=f"SD {fx(sd, 5)}")
                its.append(it)
            out.append({"label": gname, "items": its})
            clear = all(i.get("ci") is not None and not i.get("hide_ci") and i["ci"][0] > 0 for i in its)
            means.append((sum(i["est"] for i in its) / len(its), gname, clear))
        return out, means

    abl, abl_m = grp_rows(need(R["ablation"], "rows", "ablation"), "ablation", ["delta_logloss", "ci95", "ci995"])
    add, add_m = grp_rows(need(R["add_one"], "rows", "add_one"), "add_one", ["delta_logloss", "ci95"])
    per, _ = grp_rows(need(R["permutation"], "rows", "permutation"), "permutation", ["mean", "sd"])
    abl.sort(key=lambda r: -max(i["est"] for i in r["items"]))
    add.sort(key=lambda r: min(i["est"] for i in r["items"]))
    per.sort(key=lambda r: -max(i["est"] for i in r["items"]))
    ctx = ", ".join(R["add_one"].get("context_groups", []))
    reps = R["permutation"].get("repeats", DASH)
    body = ("<h3>Drop one group and refit</h3>" + forest(
        abl, d=5, label="Drop-group ablation",
        caption="Dropped-group model minus full model, log loss per possession. Thick: 95% interval; thin: 99.5% interval; "
                "p values Holm-adjusted across the 11 groups within each season. Right of zero: removing the group made "
                "held-out predictions worse, so the group carries information the others do not replace.")
            + "<h3>Add one group to the context model</h3>" + forest(
        add, d=5, label="Context plus one group",
        caption=f"Context ({esc(ctx)}) plus one group, minus context only, with 95% intervals. Left of zero: the group improves on context.")
            + "<h3>Grouped permutation importance</h3>" + forest(
        per, d=5, bars=True, label="Permutation importance",
        caption=f"Increase in log loss when a group's columns are permuted together on the test season; mean of {esc(reps)} repeats, whisker ±1 SD. Descriptive."))
    clear = [m for m in abl_m if m[2]]
    top = max(clear)[1] if clear else None
    # A claim only when the group's 95% interval lies above 0 in every test season; otherwise a neutral title.
    title = (f"Dropping {top} costs the most held-out log loss (95% interval above 0 in both seasons)" if top
             else "Feature groups: drop-group refits")
    return section("groups", title, "Which declared feature groups carry held-out information, by three complementary measures.", body, F)


def sec_attribution(R, F, C) -> str:
    feats = []
    for f in items(need(R["shap"], "features", "shap"), "shap.features"):
        name = text(need(f, "feature", "shap.features[]"), "shap.features[].feature")
        its = [{"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
                "est": num(need(p, "mean_abs", name), f"shap[{name}].mean_abs")}
               for p in per_season(need(f, "per_season", name), name, F["test"])]
        feats.append({"label": name, "sub": f.get("group"), "items": its})
    feats.sort(key=lambda r: -sum(i["est"] for i in r["items"]))
    pairs = []
    for p in items(need(R["interactions"], "pairs", "interactions"), "interactions.pairs"):
        pr = need(p, "pair", "interactions.pairs[]")
        lab = " × ".join(map(str, pr))
        pairs.append({"label": lab, "sub": "declared" if p.get("declared") else "top pair by magnitude", "items": [
            {"cls": C.cls(q["season"]), "name": C.legend_name(q["season"]),
             "est": num(need(q, "mean_abs", lab), f"interactions[{lab}]")}
            for q in per_season(need(p, "per_season", lab), lab, F["test"])]})
    n_shap = fint(R["shap"].get("sample_size"))
    n_int = fint(R["interactions"].get("sample_size"))
    body = ("<h3>Mean absolute SHAP value per feature</h3>" + forest(
        feats, d=4, bars=True, label="Mean absolute SHAP",
        caption=f"Log-odds scale, fixed {esc(n_shap)}-possession sample per test season. Attribution describes the model, not causes.")
            + "<h3>Interaction strength</h3>" + forest(
        pairs, d=4, bars=True, label="SHAP interaction pairs",
        caption=f"Mean absolute SHAP interaction value, {esc(n_int)}-possession sample. Declared pairs first, then the strongest pairs found."))
    panels, tabs = [], []
    for f in items(need(R["pdp"], "features", "pdp"), "pdp.features"):
        name = text(need(f, "feature", "pdp.features[]"), "pdp.features[].feature")
        cats = f.get("categories")
        series, trows, cat_rows = [], [], {}
        for c in per_season(need(f, "curves", name), name, F["test"]):
            w = f"pdp[{name}][{c['season']}]"
            xs = [num(v, w + ".x") for v in items(need(c, "x", w), w + ".x")]
            pd = [num(v, w + ".pd") for v in items(need(c, "pd", w), w + ".pd")]
            lo = [num(v, w + ".ice_p10") for v in c.get("ice_p10", [])]
            hi = [num(v, w + ".ice_p90") for v in c.get("ice_p90", [])]
            if len(pd) != len(xs) or (lo and len(lo) != len(xs)) or (hi and len(hi) != len(xs)):
                raise ResultsError(f"{w}: x, pd and ICE arrays differ in length")
            if cats and xs != list(range(len(cats))):
                raise ResultsError(f"{w}: a categorical feature's x must be 0..k-1 indexing its categories")
            s = {"cls": C.cls(c["season"]), "name": C.legend_name(c["season"]), "pts": list(zip(xs, pd)), "line": not cats}
            if lo and hi:
                s["band" if not cats else "whisk"] = list(zip(xs, lo, hi))
            series.append(s)
            for i, x in enumerate(xs if cats else []):
                cat_rows.setdefault(cats[i], []).append({"cls": s["cls"], "name": s["name"], "est": pd[i],
                                                         "ci": (lo[i], hi[i]) if lo and hi else None})
            for i, x in enumerate(xs):
                trows.append([esc(c["season"]), esc(cats[i] if cats else fx(x, 2)), esc(fx(pd[i], 4)),
                              esc(fx(lo[i], 4) if lo else DASH), esc(fx(hi[i], 4) if hi else DASH)])
        if cats:
            chart = forest([{"label": k, "items": v} for k, v in cat_rows.items()], d=3, zero=False, keys=False,
                           label=f"Partial dependence, {name}")
            chart += f'<p class="note">{esc(f.get("x_label", name))}; predicted probability.</p>'
        else:
            chart = linechart(series, xlab=f.get("x_label", name), ylab="Predicted probability", h=170, dy=4,
                              label=f"Partial dependence, {name}", keys=False, hit=True)
        panels.append(f"<div><h3>{esc(name)}</h3>{chart}</div>")
        tabs.append(f"<h3>{esc(name)}</h3>" + table(["Season", "Value", "Partial dependence", "ICE 10th pct", "ICE 90th pct"], trows))
    n_pdp = fint(R["pdp"].get("sample_size"))
    pdp_key = legend([(C.cls(t), C.legend_name(t)) for t in F["test"]])
    body += ("<h3>Partial dependence of the top features</h3>" + pdp_key + f'<div class="pdp">{"".join(panels)}</div>'
             + f'<p class="note">Average predicted foul probability as one feature is varied, {esc(n_pdp)}-possession sample; '
               "shaded band or bar: 10th to 90th percentile of individual (ICE) curves.</p>"
             + numbers("".join(tabs), "Partial dependence numbers"))
    top = feats[0]["label"] if feats else None
    title = f"{top} carries the largest attribution" if top else "Attribution"
    return section("attribution", title, "How the main model uses its inputs on the test seasons: SHAP attributions, interactions and partial dependence.", body, F)


def sec_types(R, F, C) -> str:
    rows, trows, lists = [], [], []
    for r in items(need(R["foul_types"], "rows", "foul_types"), "foul_types.rows"):
        lab = text(need(r, "label", "foul_types.rows[]"), "foul_types.rows[].label")
        its = []
        for p in per_season(need(r, "per_season", lab), lab, F["test"]):
            w = f"foul_types[{lab}][{p['season']}]"
            mc = num(need(p, "mcfadden", w), w + ".mcfadden")
            auc = num(p.get("auc"), w + ".auc", none=True)
            br = num(p.get("base_rate"), w + ".base_rate", none=True)
            its.append({"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": mc, "note": f"AUC {fx(auc, 3)}"})
            trows.append([esc(lab), esc(p["season"]), esc(fx(mc, 4)), esc(fx(auc, 3)), esc(pct(br))])
        rows.append({"label": lab, "sub": r.get("target"), "items": its})
        feats = "".join(f"<li>{esc(x)}</li>" for x in r.get("top_features", []))
        lists.append(f"<div><h3>{esc(lab)}: top features</h3><ul class=\"chips\">{feats}</ul></div>")
    body = (forest(rows, d=4, refs=[(BAR_MCFADDEN, "Bar 0.02")], label="Skill by foul type",
                   caption="Same configuration and features as the main model, refit for each target. Skill uses each target's own pooled training base rate.")
            + f'<div class="cols">{"".join(lists)}</div>'
            + numbers(table(["Target", "Season", "McFadden", "ROC AUC", "Recorded rate"], trows, stack=True)))
    return section("types", "Shooting and non-shooting fouls", "Secondary targets: any defensive foul, shooting fouls and non-shooting fouls.", body, F)


def sec_players(R, F, C) -> str:
    P = R["players"]
    body, reps = [], []
    for g in items(need(P, "groups", "players"), "players.groups"):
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
        rep = [(r["season"], num(need(r, "r", lab), f"players[{lab}].replication.r"), r.get("n_players"))
               for r in items(need(g, "replication", lab), f"players[{lab}].replication")]
        reps += [(lab, *x) for x in rep]
        body.append(f"<h3>{esc(lab)}</h3>")
        body.append(tiles([(fx(r, 2), f"Replication r, {s}", f"<small>{esc(fint(n))} players</small>") for s, r, n in rep]))
        body.append('<div class="cols">'
                    + "<div>" + forest(top, d=3, label=f"{lab}: largest effects", caption="Most calls above the model's expectation.") + "</div>"
                    + "<div>" + forest(bottom, d=3, label=f"{lab}: smallest effects", caption="Fewest calls relative to expectation.") + "</div></div>")
    minp = fint(P.get("min_possessions"))
    nb = fint(P.get("bootstrap_refits"))
    dek = (f"Penalized logistic on-court effects (log-odds) with an offset from the main model without lineup groups, for "
           f"players with at least {esc(minp)} training on-court possessions; 95% intervals from {esc(nb)} game-bootstrap refits. "
           "Replication: correlation of training effects with the same estimate on each test season. Effects describe "
           "recorded calls, not player intent or call correctness.")
    # No replication threshold is declared, so the title states the measure, not a claim.
    title = "Player effects and their test-season replication" if reps else "Player effects"
    return section("players", title, dek, "".join(body), F)


def lookup(R, key, group):
    for r in R.get(key, {}).get("rows", []):
        if r.get("group") == group:
            return r
    return None


def sec_referees(R, F, C) -> str:
    Q = R["referees"]
    vrows, shares = [], []
    for v in items(need(Q, "variance", "referees"), "referees.variance"):
        w = "referees.variance[]"
        share = num(need(v, "share_between_game", w), w + ".share_between_game")
        shares.append(share)
        vrows.append([esc(text(need(v, "sample", w), w + ".sample")), esc(v.get("source", DASH)),
                      esc(fx(num(need(v, "variance_logit", w), w), 4)),
                      esc(fci(ci(v.get("ci95"), w + ".ci95", none=True), 4)), esc(pct(share)),
                      esc(fint(v.get("games"))), esc(fint(v.get("officials")))])

    def olist(key):
        out = []
        for o in items(need(Q, key, "referees"), f"referees.{key}"):
            w = f"referees.{key}[]"
            e, sd = num(need(o, "effect", w), w + ".effect"), num(need(o, "sd", w), w + ".sd")
            out.append({"label": text(need(o, "name", w), w + ".name"), "sub": f"{fint(o.get('games'))} games",
                        "items": [{"cls": "s0", "name": "Shrunk effect", "est": e, "ci": (e - 1.96 * sd, e + 1.96 * sd)}]})
        return out

    crew_rows = []
    for key, name in (("ablation", "Dropping referee_crew"), ("add_one", "Adding referee_crew to context")):
        r = lookup(R, key, "referee_crew")
        if r:
            crew_rows.append({"label": name, "items": [
                {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": num(p["delta_logloss"], key),
                 "ci": ci(p["ci95"], key)} for p in per_season(r["per_season"], key, F["test"])]})
    sens = [{"label": "Play-by-play crews everywhere", "items": [
        {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]),
         "est": num(need(p, "delta_logloss", "pbp"), "referees.pbp_sensitivity"), "ci": ci(need(p, "ci95", "pbp"), "pbp.ci95")}
        for p in per_season(need(Q, "pbp_sensitivity", "referees"), "referees.pbp_sensitivity", F["test"])]}]
    body = ("<h3>Variance component</h3>" + table(
        ["Sample", "Source", "Variance (logit)", "95% interval", "Share of between-game variance", "Games", "Officials"], vrows, stack=True)
            + '<p class="note">Random intercepts for each game\'s three officials, with an offset from the model without crew features.</p>'
            + '<div class="cols"><div><h3>Largest official effects</h3>' + forest(olist("officials_top"), d=3, label="Largest official effects")
            + '</div><div><h3>Smallest official effects</h3>' + forest(olist("officials_bottom"), d=3, label="Smallest official effects")
            + "</div></div>"
            + '<p class="note">Posterior means on the log-odds scale, interval ±1.96 posterior SD.</p>')
    if crew_rows:
        body += "<h3>Held-out value of the crew feature</h3>" + forest(
            crew_rows, d=5, label="Crew feature value", caption="From the ablation and add-one analyses above; log loss per possession with 95% intervals.")
    body += "<h3>Sensitivity: crews from play-by-play</h3>" + forest(
        sens, d=5, label="Play-by-play crew sensitivity", caption="Main model refit with play-by-play crews replacing scheduled crews, minus main model.")
    title = (f"Officials account for {pct(min(shares), 0)} to {pct(max(shares), 0)} of between-game variance"
             if shares else "Referees")
    if shares and pct(min(shares), 0) == pct(max(shares), 0):
        title = f"Officials account for about {pct(shares[0], 0)} of between-game variance"
    return section("referees", title, "How much recorded-call variation follows the assigned officials. This measures association with recorded calls, not referee intent or accuracy.", body, F)


def sec_crowd(R, F, C) -> str:
    K = R["crowd"]
    L = need(K, "l2m", "crowd")
    terms = [{"label": text(need(t, "term", "crowd.l2m.terms[]"), "term"), "items": [
        {"cls": "s0", "name": "Estimate", "est": num(need(t, "estimate", "crowd"), "crowd.estimate"),
         "ci": ci(need(t, "ci95", "crowd"), "crowd.ci95")}]} for t in items(need(L, "terms", "crowd.l2m"), "crowd.l2m.terms")]
    hs = []
    for h in items(need(K, "home_by_season", "crowd"), "crowd.home_by_season"):
        season = text(need(h, "season", "crowd.home_by_season[]"), "season")
        hs.append({"label": season, "sub": h.get("note"), "items": [
            {"cls": C.cls(season), "name": C.legend_name(season), "est": num(need(h, "estimate", season), season),
             "ci": ci(need(h, "ci95", season), season)}]})
    note = esc(text(need(K, "selection_note", "crowd"), "crowd.selection_note"))
    body = (f'<p>{note}</p><p class="note">{esc(fint(L.get("games")))} games, {esc(fint(L.get("possessions")))} possessions. '
            "Attendance is never imputed.</p>"
            + "<h3>Close-finish subset with attendance</h3>" + forest(terms, d=3, label="Crowd terms",
                                                                     caption="Logistic coefficients (log-odds) with cluster-robust 95% intervals by game, adjusted for context.")
            + "<h3>Home-defense effect by season, all games</h3>" + forest(hs, d=3, label="Home effect by season",
                                                                         caption="Adjusted for context. Positive: the home defense is called for more fouls."))
    return section("crowd", "Crowd and home court", "Two declared views of crowd effects, each with its selection stated.", body, F)


def sec_history(R, F, C) -> str:
    H = R["history"]
    terms = [{"label": text(need(t, "term", "history.terms[]"), "term"), "items": [
        {"cls": "s0", "name": "Estimate", "est": num(need(t, "estimate", "history"), "history.estimate"),
         "ci": ci(need(t, "ci95", "history"), "history.ci95")}]} for t in items(need(H, "terms", "history"), "history.terms")]
    add = [{"label": "Add history lags to the main model", "items": [
        {"cls": C.cls(p["season"]), "name": C.legend_name(p["season"]), "est": num(need(p, "delta_logloss", "history"), "history.group_added"),
         "ci": ci(need(p, "ci95", "history"), "history.group_added.ci95")}
        for p in per_season(need(H, "group_added", "history"), "history.group_added", F["test"])]}]
    body = (forest(terms, d=3, label="History terms",
                   caption="Log-odds coefficients with game-cluster bootstrap 95% intervals, offset by the main model without game-flow features. "
                           "Negative foul_differential: the team with more fouls so far is less likely to be called next.")
            + "<h3>Does recent history add held-out information?</h3>" + forest(
                add, d=5, label="History group added", caption="Main model plus history lags, minus main model; left of zero is better."))
    return section("history", "Evening out and recent fouls", "Whether recorded calls even out within a game, measured against what the possession-start model already expects.", body, F)


def sec_learning(R, F, C) -> str:
    LC = R["learning_curve"]
    pts, fits = {}, {}
    trows = []
    for p in items(need(LC, "points", "learning_curve"), "learning_curve.points"):
        w = "learning_curve.points[]"
        ev = text(need(p, "eval_set", w), w + ".eval_set")
        n = num(need(p, "n_games", w), w + ".n_games")
        if n <= 0:
            raise ResultsError(f"{w}: n_games must be positive")
        y = num(need(p, "skill_mean", w), w + ".skill_mean")
        lo, hi = num(need(p, "skill_min", w), w), num(need(p, "skill_max", w), w)
        pts.setdefault(ev, []).append((n, y, lo, hi))
        trows.append([esc(ev), esc(fint(int(n))), esc(fx(y, 4)), esc(f"{fx(lo, 4)} to {fx(hi, 4)}")])
    frows = []
    for f in items(need(LC, "fit", "learning_curve"), "learning_curve.fit"):
        ev = text(need(f, "eval_set", "fit"), "fit.eval_set")
        a, b, c = (num(need(f, k, "fit"), f"fit.{k}") for k in ("a", "b", "c"))
        fits[ev] = (a, b, c)
        frows.append([esc(ev), esc(fx(a, 4)), esc(fx(b, 4)), esc(fx(c, 3))])
    series = []
    for ev, ps in pts.items():
        ps.sort()
        s = {"cls": C.cls(ev), "name": ev, "pts": [(n, y) for n, y, _, _ in ps], "whisk": [(n, lo, hi) for n, _, lo, hi in ps], "line": False}
        if ev in fits:
            a, b, c = fits[ev]
            n0, n1 = ps[0][0], ps[-1][0]
            grid = [n0 * (n1 / n0) ** (k / 40) for k in range(41)]
            s["fit"] = [(n, a - b * n ** (-c)) for n in grid]
        series.append(s)
    body = (linechart(series, xlab="Training games", ylab="McFadden skill", xlog=True, dx=0, dy=4, label="Learning curve")
            + '<p class="note">Dots: mean over seeds; whiskers: range over seeds; line: fitted skill(n) = a − b·n<sup>−c</sup>. '
              f'{esc(LC.get("extrapolation_note", "Extrapolation is descriptive."))}</p>'
            + table(["Evaluation set", "a (asymptote)", "b", "c"], frows)
            + numbers(table(["Evaluation set", "Training games", "Mean skill", "Range over seeds"], trows)))
    title = "Learning curve"
    test_fit = [(ev, fits[ev][0]) for ev in F["test"] if ev in fits]
    if test_fit:
        title = "Extrapolated asymptote (descriptive): " + ", ".join(f"{fx(a, 3)} on {ev}" for ev, a in test_fit)
    return section("learning", title, "Main configuration retrained on random subsets of training games; does more data still help?", body, F)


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
    crow = []
    for r in items(need(cr, "rows", "classification"), "classification.rows"):
        w = "classification.rows[]"
        crow.append([esc(text(need(r, "season", w), w)), esc(text(need(r, "subset", w), w)),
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
    title = "Calibration slope " + " and ".join(f"{fx(sl, 2)} ({s})" for s, sl, _ in slopes if sl is not None)
    return section("calibration", title, "Do predicted probabilities match recorded call rates?", body, F)


def sec_playoffs(R, F, C) -> str:
    P = R["playoffs_descriptive"]
    lab = text(need(P, "label", "playoffs_descriptive"), "playoffs_descriptive.label")
    w = "playoffs_descriptive"
    c = ci(P.get("ci95"), w + ".ci95", none=True)
    body = tiles([
        (fint(count(need(P, "games", w), w + ".games")), "Games", ""),
        (fint(count(need(P, "possessions", w), w + ".possessions")), "Possessions", ""),
        (fx(num(need(P, "mcfadden", w), w + ".mcfadden"), 4), "McFadden skill", ""),
        (fx(num(P.get("auc"), w + ".auc", none=True), 3), "ROC AUC", ""),
        (fx(num(P.get("delta_logloss"), w + ".delta_logloss", none=True), 5), "Log-loss difference vs reference",
         f"<small>95% interval {esc(fci(c, 5))}</small>"),
    ]) + '<p class="note">Pre-declared descriptive secondary. These games are also part of their test season; this is not a separate bar test.</p>'
    body += coverage_html(F)
    return section("playoffs", lab, "", body, F)


def sec_replay(R, F, C) -> str:
    P = R["replay"]
    rows, allok = [], True
    main = {s["season"]: s for s in F["rows"]}
    for r in items(need(P, "seasons", "replay"), "replay.seasons"):
        w = "replay.seasons[]"
        s = text(need(r, "season", w), w + ".season")
        if s not in main:
            raise ResultsError(f"replay season {s!r} is not a test season")
        m_main = main[s]["mcf"]
        m_rep = num(need(r, "mcfadden_replay", w), w + ".mcfadden_replay")
        c_rep = ci(need(r, "ci_replay", w), w + ".ci_replay")
        dm = abs(m_main - m_rep)
        de = max(abs(main[s]["ci"][0] - c_rep[0]), abs(main[s]["ci"][1] - c_rep[1]))
        ok1, ok2 = dm <= REPLAY_MCFADDEN_TOL, de <= REPLAY_ENDPOINT_TOL
        allok &= ok1 and ok2
        rows.append([esc(s), esc(fx(m_main, 4)), esc(fx(m_rep, 4)), esc(fx(dm, 4)) + " " + flag(ok1),
                     esc(fci(main[s]["ci"], 5)), esc(fci(c_rep, 5)), esc(fx(de, 5)) + " " + flag(ok2)])
    cat_rep = need(P, "decision_replay", "replay")
    if cat_rep not in CATEGORIES:
        raise ResultsError("replay.decision_replay must be a decision category")
    same = cat_rep == F["decision"]
    allok &= same
    body = (table(["Season", "Skill, main", "Skill, replay", f"|Δ| ≤ {REPLAY_MCFADDEN_TOL}", "Interval, main",
                   "Interval, replay", f"Max endpoint |Δ| ≤ {REPLAY_ENDPOINT_TOL}"], rows, stack=True)
            + f'<p>Decision category: main <b>{esc(CATEGORIES[F["decision"]])}</b>, replay <b>{esc(CATEGORIES[cat_rep])}</b> {flag(same, "Same", "Different")}</p>'
            + f'<p class="note">Replay script <code>{esc(P.get("script", DASH))}</code>, sha256 <code>{esc(P.get("script_sha256", DASH))}</code>. '
              "It has its own feature and model code and imports none of the study's feature or model modules. "
              "The builder recomputes every agreement check from the numbers.</p>")
    title = "An independent replay reproduces the primary results" if allok else "The independent replay does not fully agree"
    return section("replay", title, "Agreement criterion declared before scoring: same decision category, skill within 0.002 per season, interval endpoints within 0.0005.", body, F)


def sec_provenance(R, F, C, build) -> str:
    P = R["provenance"]
    kv = [("Spec", P.get("spec_id")), ("Spec sha256", P.get("spec_sha256")), ("Freeze tag", P.get("freeze_tag")),
          ("Freeze commit", P.get("freeze_commit")), ("Manifest sha256", P.get("manifest_sha256")),
          ("Feature table digest", P.get("feature_table_digest")), ("Cohort ledger sha256", P.get("cohort_ledger_sha256")),
          ("Results file sha256", build["input_sha256"]), ("Template sha256", build["template_sha256"]),
          ("Builder sha256", build["builder_sha256"])]
    dl = '<dl class="kv">' + "".join(f'<dt>{esc(k)}</dt><dd class="mono">{esc(v if v is not None else DASH)}</dd>' for k, v in kv) + "</dl>"
    mods = P.get("modules", {})
    mrows = [[f"<code>{esc(k)}</code>", f'<span class="mono">{esc(v)}</span>'] for k, v in sorted(mods.items())]
    env = P.get("environment", {})
    erows = [[esc(k), f'<span class="mono">{esc(v)}</span>'] for k, v in sorted(env.items())]
    rrows = [[esc(r.get("season")), f'<span class="mono">{esc(r.get("receipt_sha256"))}</span>', esc(r.get("scored_at_utc", DASH))]
             for r in P.get("receipts", [])]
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
    C = Ctx(F["test"], R["seasons"]["other_name"])
    build = {"input_sha256": hashlib.sha256(input_bytes).hexdigest(),
             "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
             "builder_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    secs, nav = [], []
    for sid, short in SECTIONS:
        if sid in F["omitted"]:
            secs.append(section(sid, short, "", f'<p>Not run: {esc(F["omitted"][sid])}</p>', F))
        elif sid == "provenance":
            secs.append(sec_provenance(R, F, C, build))
        else:
            secs.append(RENDER[sid](R, F, C))
        nav.append(f'<a href="#{sid}">{esc(short)}</a>')
    sample = F["sample"]
    strip = (f'<p class="strip" role="note">{SAMPLE_LABEL}. <span>Every number on this page is synthetic placeholder data '
             "used to test the template.</span></p>") if sample else ""
    footer = ("<p>Retrospective held-out evaluation. The models predict recorded calls from information available at "
              "possession start; associations here do not establish call correctness, referee intent or causes. "
              "Reconstruction quality rests on automated evidence: parser and cross-feed agreement, lineup audits, "
              "leakage tests and the independent replay above.</p>"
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

    def expect_ok(name, R):
        page = render(R, input_bytes=raw, template=template)
        checks.append((name, True))
        return page

    def expect_fail(name, R, needle, **kw):
        try:
            render(R, input_bytes=raw, template=template, **kw)
        except ResultsError as exc:
            checks.append((name, needle in str(exc)))
            if needle not in str(exc):
                print(f"  {name}: wrong error: {exc}")
            return
        checks.append((name, False))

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

    R = copy.deepcopy(base)
    R["bar"]["decision"] = "useful" if base["bar"]["decision"] != "useful" else "unsupported"
    expect_fail("decision mismatch refused", R, "approved bar gives")
    R = copy.deepcopy(base)
    R["bar"]["threshold_mcfadden"] = 0.015
    expect_fail("changed threshold refused", R, "approved 0.02")
    R = copy.deepcopy(base)
    R["meta"]["note"] = "Numbers awaiting validation"
    expect_fail("banned wording refused", R, "banned wording")
    R = copy.deepcopy(base)
    R["meta"]["residual_wmi"] = {}
    expect_fail("residual WMI refused", R, "residual WMI was dropped")
    R = copy.deepcopy(base)
    R["playoffs_descriptive"]["label"] = "2025-26 playoffs"
    expect_fail("real season in sample refused", R, "real season labels")
    R = copy.deepcopy(base)
    R["meta"]["sample"] = False
    expect_fail("real results need the declared test seasons", R, "declared test seasons")
    R = copy.deepcopy(base)
    R["bar"]["seasons"][0]["mcfadden"] = float("nan")
    expect_fail("NaN refused", R, "finite number")
    R = copy.deepcopy(base)
    del R["crowd"]
    expect_fail("missing section refused", R, "missing 'crowd'")
    R["meta"]["omitted_sections"] = {"crowd": "Attendance subset unavailable"}
    page = expect_ok("omitted section with reason renders", R)
    checks.append(("omitted reason shown", "Not run: Attendance subset unavailable" in page))
    R = copy.deepcopy(base)
    R["players"]["groups"][0]["top"][0]["name"] = '<img src=x onerror="alert(1)">'
    page = expect_ok("hostile label renders", R)
    checks.append(("hostile label escaped", "<img src=x" not in page and "&lt;img src=x" in page))
    R = copy.deepcopy(base)
    R["bar"]["seasons"][1]["delta_logloss_ci95"] = [0.001, -0.001]
    expect_fail("reversed interval refused", R, "exceeds high")
    R = copy.deepcopy(base)
    R["extra_section"] = {}
    expect_fail("unknown top-level key refused", R, "unknown top-level keys")
    R = copy.deepcopy(base)
    R["seasons"]["coverage_notes"] = {"Test B": "a different note"}
    expect_fail("undeclared coverage note refused", R, "not a declared coverage note")
    # Real-results path, with fictitious far-future season labels (never real seasons) injected as the declared ones.
    real = json.loads(json.dumps(base).replace("Test A", "2098-99").replace("Test B", "2099-00"))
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
    expect_fail("real results: missing freeze tag refused", real, "does not exist", **fiction)
    # Decision rule on all four outcomes.
    mk = lambda st, pr: {"stat": st, "prac": pr}  # noqa: E731
    checks.append(("rule: useful", bar_decision([mk(1, 1), mk(1, 1)]) == "useful"))
    checks.append(("rule: below bar", bar_decision([mk(1, 1), mk(1, 0)]) == "real_but_below_bar"))
    checks.append(("rule: unsupported", bar_decision([mk(0, 1), mk(0, 0)]) == "unsupported"))
    checks.append(("rule: inconclusive", bar_decision([mk(1, 1), mk(0, 1)]) == "inconclusive"))
    checks.append(("nice ticks cover range", nice(-0.0031, 0.0007)[0] <= -0.0031 and nice(-0.0031, 0.0007)[1] >= 0.0007))
    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"{'ok  ' if ok else 'FAIL'} {n}")
    print(f"{len(checks) - len(failed)}/{len(checks)} self-test checks passed")
    return 1 if failed else 0


def main(argv=None) -> int:
    foul_guard.install()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--results", type=Path, help="results JSON (foul-predictor-results-v1)")
    ap.add_argument("--output", type=Path, help="HTML file to write; must not exist")
    ap.add_argument("--template", type=Path, default=TEMPLATE)
    ap.add_argument("--repo", type=Path, default=None, help="git repository holding the freeze tag (real results)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing output (sample renders only)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.results or not a.output:
        ap.error("--results and --output are required")
    try:
        raw, R = load(a.results)
        sample = isinstance(R, dict) and isinstance(R.get("meta"), dict) and R["meta"].get("sample") is True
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
