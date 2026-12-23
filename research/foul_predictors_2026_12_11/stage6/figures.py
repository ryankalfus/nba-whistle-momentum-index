#!/usr/bin/env python3
"""Draw Figures 1-10 of docs/paper/FOUL_PAPER.md from committed files.

    .venv/bin/python research/foul_predictors_2026_12_11/stage6/figures.py

Writes docs/paper/figures/figure_01.svg ... figure_10.svg. It fits, scores and simulates nothing: every mark is a
number in one of the files below, or arithmetic on such numbers named in the figure's caption. A specified element whose
numbers are in no committed file is not drawn, and the caption says so.

Inputs, each checked against a recorded sha256 before use:
- stage6/results_bundle/results.json (``SHA256SUMS`` beside it; read by ``artifact/build_artifact.py``'s loader);
- stage4/tuning_preview.json (``PREVIEW_SHA256`` below);
- research/foul_sources_2026_12_11/cohort_ledger.csv and game_metadata.csv (``stage1_receipt.json``), Figure 1 only,
  with the main model's column and group counts from ``whistle_research.foul_features``.

The output is byte-reproducible with the pinned matplotlib: fixed pixel layout, the bundled DejaVu Sans for measuring,
text kept as text, a fixed id salt and no date.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "artifact"))
import build_artifact  # noqa: E402  (also puts the repository's src/ on sys.path)

import matplotlib  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

from whistle_research import foul_features, foul_guard  # noqa: E402

REPO = build_artifact.REPO
BUNDLE = HERE / "results_bundle"
PREVIEW = HERE.parent / "stage4" / "tuning_preview.json"
PREVIEW_SHA256 = "9cd9cbc06a950ce4e5aa553723160947da65657b2764825a0127bc4fa9ec468d"
SOURCES = REPO / "research" / "foul_sources_2026_12_11"
OUT = REPO / "docs" / "paper" / "figures"

SEASONS = build_artifact.TEST_SEASONS
BAR = build_artifact.BAR_MCFADDEN

INK, MUTED, GRID, MODEL, REFERENCE, WHITE = "#172b41", "#536578", "#d9e1e8", "#b7481e", "#1f6f8b", "#ffffff"
WIDTH = 800                      # CSS pixels; all layout below is in pixels from the top left corner
PT = 72 / 96                     # points per CSS pixel
BODY, HEAD = 15, 16              # type sizes in pixels, so that a 400-pixel-wide copy still has type of 7.5 pixels
MEASURED_FONT = "DejaVu Sans"    # bundled with matplotlib, so layout does not depend on the machine's fonts
SHOWN_FONTS = "'Helvetica Neue', Helvetica, Arial, 'DejaVu Sans', sans-serif"
RC = {
    "svg.fonttype": "none", "svg.hashsalt": "foul-paper-figures", "path.simplify": False,
    "font.family": "sans-serif", "font.sans-serif": [MEASURED_FONT], "font.size": BODY * PT, "text.color": INK,
}
TIMES, MINUS = "×", "−"


class FigureError(RuntimeError):
    """A committed input is not what the figure needs."""


def check(ok, message):
    if not ok:
        raise FigureError(message)


# ---------------------------------------------------------------------------------------------- inputs

def verified(path: Path, sha256: str) -> bytes:
    raw = path.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == sha256, f"{path}: sha256 differs from the recorded one")
    return raw


def load_inputs() -> dict:
    _, results = build_artifact.load_bundle(BUNDLE)
    check(tuple(results["seasons"]["test"]) == tuple(SEASONS), "the bundle's test seasons differ from the declared ones")
    preview = json.loads(verified(PREVIEW, PREVIEW_SHA256))
    receipt = json.loads((SOURCES / "stage1_receipt.json").read_bytes())
    tables = {}
    for name in ("cohort_ledger.csv", "game_metadata.csv"):
        text = verified(SOURCES / name, receipt["outputs"][name]).decode("utf-8")
        tables[name] = list(csv.DictReader(io.StringIO(text)))
    return {"R": results, "preview": preview, "ledger": tables["cohort_ledger.csv"],
            "metadata": tables["game_metadata.csv"], "parser": receipt["parser_version"]}


def by_season(entries) -> list:
    """One entry per declared test season, in order."""
    found = {e["season"]: e for e in entries}
    check(len(entries) == len(found) == len(SEASONS) and set(found) == set(SEASONS), "one entry per test season expected")
    return [found[s] for s in SEASONS]


# ---------------------------------------------------------------------------------------------- drawing

def number(x, digits) -> str:
    if x == 0:
        return "0"
    return (MINUS if x < 0 else "") + f"{abs(x):,.{digits}f}"


class Canvas:
    """An 800-pixel-wide figure addressed in CSS pixels from the top left corner."""

    def __init__(self, height: int):
        self.height = height
        self.fig = Figure(figsize=(WIDTH / 96, height / 96), dpi=96, facecolor=WHITE)
        self.page = self.fig.add_axes((0, 0, 1, 1), zorder=5)      # text, legends and diagram shapes
        self.page.set(xlim=(0, WIDTH), ylim=(height, 0))
        self.page.axis("off")

    def text(self, x, y, s, *, size=BODY, color=INK, weight="normal", ha="left", va="baseline", rotation=0):
        self.page.text(x, y, s, fontsize=size * PT, color=color, fontweight=weight, ha=ha, va=va, rotation=rotation,
                       rotation_mode="anchor")    # anchored text stays centred in whatever font shows it

    def title(self, x, y, s, note=None):
        self.text(x, y, s, size=HEAD, weight="bold")
        if note:
            self.text(x, y + 19, note, color=MUTED)

    def axes(self, x, y, w, h, *, xlim, ylim, xticks=(), yticks=(), xfmt=str, yfmt=str, grid="y", xlabel=None,
             ylabel=None, ylabel_x=None, ylabels=True):
        ax = self.fig.add_axes((x / WIDTH, 1 - (y + h) / self.height, w / WIDTH, h / self.height), facecolor="none")
        ax.set(xlim=xlim, ylim=ylim)
        for side in ("top", "left", "right"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set(color=MUTED if grid == "y" else GRID, linewidth=1 * PT)
        ax.set_xticks(list(xticks), [xfmt(t) for t in xticks])
        ax.set_yticks(list(yticks), [yfmt(t) if ylabels else "" for t in yticks])
        ax.tick_params(axis="both", length=0, pad=6 * PT, colors=MUTED, labelsize=BODY * PT)
        ax.minorticks_off()
        ax.set_axisbelow(True)
        for axis in {"y": ("y",), "x": ("x",), "both": ("x", "y"), "": ()}[grid]:
            ax.grid(True, axis=axis, color=GRID, linewidth=1 * PT)
        if xlabel:
            self.text(x + w / 2, y + h + 42, xlabel, color=MUTED, ha="center")
        if ylabel:
            self.text(x - 53 if ylabel_x is None else ylabel_x, y + h / 2, ylabel, color=MUTED, ha="center",
                      va="center", rotation=90)
        return ax

    def legend(self, x, y, entries):
        """Entries are (kind, colour, label); samples use the marks' own drawing functions."""
        for kind, color, label in entries:
            if kind in ("line", "dashed", "thin", "thin dashed", "line dot"):
                style = (0, (5, 3)) if "dashed" in kind else "-"
                self.page.plot([x, x + 24], [y - 5, y - 5], color=color, linestyle=style,
                               linewidth=(1.25 if "thin" in kind else 2) * PT, solid_capstyle="butt")
            if kind in ("dot", "line dot"):
                dot(self.page, [x + 12], [y - 5], color)
            if kind == "square":
                dot(self.page, [x + 12], [y - 5], color, marker="s")
            if kind == "diamond":
                hollow(self.page, [x + 12], [y - 5], color, marker="D", size=7)
            if kind == "ring":
                ring(self.page, [x + 12], [y - 5], color)
            if kind == "circle":
                hollow(self.page, [x + 12], [y - 5], color)
            if kind == "band":
                self.page.fill_between([x, x + 24], y - 12, y + 2, color=color, alpha=0.18, linewidth=0)
            if kind in ("interval", "wide interval"):
                self.page.plot([x, x + 24], [y - 5, y - 5], color=color, linewidth=(2 if kind == "interval" else 6) * PT,
                               solid_capstyle="butt")
            self.text(x + 31, y, label, color=INK)
            x += 31 + 7.2 * len(label) + 24

    def save(self, number_: int, title: str) -> Path:
        path = OUT / f"figure_{number_:02d}.svg"
        buffer = io.StringIO()
        self.fig.savefig(buffer, format="svg", metadata={"Date": None, "Title": f"Figure {number_}. {title}"})
        svg = buffer.getvalue()
        measured = f"'{MEASURED_FONT}', sans-serif"
        check(measured in svg, "matplotlib wrote another font list than expected")
        path.write_text(svg.replace(measured, SHOWN_FONTS), encoding="utf-8", newline="\n")
        return path


def dot(ax, x, y, color, *, marker="o", size=9, **kw):
    ax.plot(x, y, linestyle="none", marker=marker, markersize=size * PT, markerfacecolor=color, markeredgecolor=WHITE,
            markeredgewidth=1 * PT, clip_on=False, **{"zorder": 4, **kw})


def hollow(ax, x, y, color, *, marker="o", size=8):
    ax.plot(x, y, linestyle="none", marker=marker, markersize=size * PT, markerfacecolor=WHITE, markeredgecolor=color,
            markeredgewidth=1.5 * PT, clip_on=False, zorder=4)


def ring(ax, x, y, color):
    """An open diamond that leaves the mark under it visible."""
    ax.plot(x, y, linestyle="none", marker="D", markersize=12 * PT, markerfacecolor="none", markeredgecolor=color,
            markeredgewidth=1.5 * PT, clip_on=False, zorder=5)


def tag(ax, x, y, s, *, ha="left"):
    """A value beside its mark, on white so that no gridline runs through it."""
    ax.text(x, y, s, va="center", ha=ha, fontsize=BODY * PT, zorder=4,
            bbox={"facecolor": WHITE, "edgecolor": "none", "pad": 1 * PT})


def line(ax, x, y, color, *, width=2, dashed=False, **kw):
    ax.plot(x, y, color=color, linewidth=width * PT, linestyle=(0, (5, 3)) if dashed else "-", solid_capstyle="round",
            solid_joinstyle="round", **{"zorder": 3, **kw})


# ---------------------------------------------------------------------------------------------- figures

def figure_1(D) -> Path:
    """Study flow, with counts recomputed from the cohort ledger and checked against the bundle and the preview."""
    ledger, fold, R = D["ledger"], D["preview"]["fold"], D["R"]
    status = {s: [r for r in ledger if r["status"] == s] for s in ("included", "excluded", "failed")}
    check(sum(map(len, status.values())) == len(ledger) == len(D["metadata"]), "unknown status in the cohort ledger")

    def size(rows):
        return len(rows), sum(int(r["n_possessions_reconstructed"]) for r in rows)

    def cohort(*seasons):
        return size([r for r in status["included"] if r["season"] in seasons])

    declared = R["bundle"]["declared"]
    training, tuning = cohort(*declared["training"]), declared["tuning"]
    fit, held = cohort(*[s for s in declared["training"] if s != tuning]), cohort(tuning)
    tests = [cohort(s) for s in SEASONS]
    check(fit == (fold["tune_train_games"], fold["tune_train_rows"]) and held == (fold["tune_eval_games"],
          fold["tune_eval_rows"]), "the tuning fold's counts differ between the ledger and the preview")
    for row, counts in zip(by_season(R["bar"]["seasons"]), tests, strict=True):
        check(counts == (row["games"], row["possessions"]), f"{row['season']}: the ledger and the bundle differ")
    games, possessions = size(ledger)
    crews = Counter(r["crew_source"] for r in D["metadata"])
    known = crews["assignments"] + crews["pbp"]
    check(known == sum(r["crew_known"] == "1" for r in D["metadata"]) and known + crews["unknown"] == len(ledger),
          "unknown crew source in the game metadata")
    configs, networks = len(D["preview"]["selection_table"]["configurations"]), len(D["preview"]["network_search"])
    scored = {R["bundle"]["scoring"][s]["started_at_utc"][:10] for s in SEASONS}
    check(len(scored) == 1, "the test seasons were scored on different days")

    def counts(pair):
        return f"{pair[0]:,} games, {pair[1]:,} possessions"

    c = Canvas(1000)
    middle, right = 258, 660        # the two columns' centre lines

    def box(x, y, w, h, title, *lines, dashed=False):
        c.page.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=5", facecolor=WHITE,
                                        edgecolor=MUTED, linewidth=1.25 * PT, linestyle=(0, (5, 3)) if dashed else "-"))
        top = y + (h - 20 * (1 + len(lines))) / 2 + 15
        c.text(x + w / 2, top, title, size=HEAD, weight="bold", ha="center")
        for i, s in enumerate(lines, 1):
            c.text(x + w / 2, top + 20 * i, s, color=MUTED, ha="center")

    def arrow(*points):
        for a, b in zip(points[:-2], points[1:-1]):
            c.page.plot([a[0], b[0]], [a[1], b[1]], color=MUTED, linewidth=1.5 * PT, solid_capstyle="projecting")
        c.page.add_patch(FancyArrowPatch(points[-2], points[-1], arrowstyle="-|>,head_length=4.5,head_width=2.6",
                                         shrinkA=0, shrinkB=0, color=MUTED, linewidth=1.5 * PT, mutation_scale=1))

    archives = len({r["archive"] for r in ledger})
    box(16, 12, 248, 64, "Play-by-play", f"NBA CDN feed, {archives} archives")
    box(276, 12, 248, 64, "Referee assignments", "official pre-game crews")
    box(536, 12, 248, 64, "Team schedules", "ESPN, independent cross-check")
    for x in (140, 400, 660):
        arrow((x, 76), (x, 106))
    box(16, 106, 768, 86, "Outcome-free game metadata and referee crews", f"{games:,} games, 2020-21 to 2025-26",
        f"three-official crew known for {known:,}: {crews['assignments']:,} from assignments, {crews['pbp']:,} from "
        "play-by-play")
    arrow((middle, 192), (middle, 222))
    box(16, 222, 484, 66, f"Possession reconstruction, parser {D['parser'].removeprefix('canonical_candidate_')}",
        f"{possessions:,} possessions in {games - len(status['failed']):,} games")
    arrow((middle, 288), (middle, 318))
    box(16, 318, 484, 66, "Whole-game quality filter", f"kept: {counts(size(status['included']))}")
    arrow((500, 351), (536, 351))
    box(536, 308, 248, 86, "Left out as whole games", f"{len(status['excluded']):,} excluded by the filter",
        f"{len(status['failed'])} failed reconstruction", dashed=True)
    arrow((middle, 384), (middle, 414))
    box(16, 414, 484, 66, "Possession-start features",
        f"main model: {len(foul_features.MAIN_TREE_FEATURES)} columns in {len(foul_features.MAIN_GROUPS)} groups")
    arrow((middle, 480), (middle, 536))
    arrow((500, 447), (right, 447), (right, 536))
    c.text(middle + 14, 513, "Training seasons, 2020-21 to 2023-24", weight="bold")
    c.text(right + 14, 513, "Test seasons", weight="bold")
    box(16, 536, 484, 108, f"Tuning: {configs} tree configurations, {networks} networks",
        f"fit on 2020-21 to 2022-23: {counts(fit)}", f"compared on {tuning}: {counts(held)}",
        "choice of model, iterations and calibration")
    box(536, 536, 248, 108, "Held out", *[f"{s}: {n[0]:,} games" for s, n in zip(SEASONS, tests, strict=True)],
        "outcomes locked until the freeze", dashed=True)
    arrow((middle, 644), (middle, 674))
    box(16, 674, 484, 66, "Final fit on all four training seasons", counts(training))
    arrow((middle, 740), (middle, 770))
    box(16, 770, 484, 86, "Freeze", "specification, code and models fixed",
        f"under the tag {R['bundle']['freeze']['tag']}")
    arrow((right, 644), (right, 886))
    arrow((middle, 856), (middle, 886))
    box(16, 886, 768, 102, f"One-time test, each season scored once ({scored.pop()} UTC)",
        *[f"{s}: {counts(n)}" for s, n in zip(SEASONS, tests, strict=True)])
    return c.save(1, "Study flow")


def figure_2(D) -> Path:
    """Precision-recall curves on the tuning fold (tuning_preview.json, pr_curves)."""
    curves = D["preview"]["pr_curves"]
    c = Canvas(424)
    precision = {k: number(v["average_precision"], 3) for k, v in curves.items()}
    c.legend(66, 22, [("line", MODEL, f"Main model (tuning refit), average precision {precision['main_tuning_refit_raw']}"),
                      ("line", REFERENCE, f"Reference, average precision {precision['reference']}")])
    ax = c.axes(66, 44, 640, 320, xlim=(0, 1), ylim=(0, 0.5), xticks=[0, 0.2, 0.4, 0.6, 0.8, 1],
                yticks=[0, 0.1, 0.2, 0.3, 0.4, 0.5], xfmt=lambda v: number(v, 1), yfmt=lambda v: number(v, 1),
                xlabel="Recall (share of possessions with a called foul that are flagged)", ylabel="Precision")
    prevalence = {curves[k]["prevalence"] for k in ("main_tuning_refit_raw", "reference")}
    check(len(prevalence) == 1, "the two curves have different prevalence")
    prevalence = prevalence.pop()
    line(ax, [0, 1], [prevalence] * 2, MUTED, width=1.5, dashed=True, zorder=2)
    for key, color in (("reference", REFERENCE), ("main_tuning_refit_raw", MODEL)):
        points = curves[key]["points"][:-1]    # the last threshold is the largest prediction: one possession
        line(ax, [p["recall"] for p in points], [p["precision"] for p in points], color)
    c.text(712, 258, "Prevalence", color=MUTED)
    c.text(712, 277, number(prevalence, 3), color=MUTED)
    return c.save(2, "Precision-recall curves on the tuning fold")


def figure_3(D) -> Path:
    """The bar: paired log-loss difference with its intervals, and McFadden skill (bundle: bar, bundle.primary)."""
    R = D["R"]
    rows = by_season(R["bar"]["seasons"])
    c = Canvas(450)
    left, width, pos = 92, 660, [1, 0]
    common = {"ylim": (-0.6, 1.6), "yticks": pos, "yfmt": lambda v: SEASONS[1 - v], "grid": "x"}
    c.title(left, 20, "Log loss, main model minus reference")
    c.legend(left, 46, [("dot", MODEL, "Estimate"), ("wide interval", MODEL, "95% interval"),
                        ("interval", MODEL, "99.5% interval")])
    ax = c.axes(left, 60, width, 100, xlim=(-0.007, 0.0005), xticks=[k / 1000 for k in range(-7, 1)],
                xfmt=lambda v: number(v, 3), xlabel="Difference per possession (below zero favours the main model)",
                **common)
    line(ax, [0, 0], [-0.6, 1.6], INK, width=1.5, zorder=2)
    for y, row in zip(pos, rows, strict=True):
        wide = R["bundle"]["primary"][row["season"]]["delta_interval_99_5"]
        ax.plot(wide, [y, y], color=MODEL, linewidth=2 * PT, solid_capstyle="butt", zorder=3)
        ax.plot(row["delta_logloss_ci95"], [y, y], color=MODEL, linewidth=6 * PT, solid_capstyle="butt", zorder=3)
        dot(ax, [row["delta_logloss"]], [y], MODEL, size=12)
        tag(ax, wide[1] + 0.00008, y, number(row["delta_logloss"], 5))
    c.title(left, 250, "McFadden skill")
    c.legend(left, 276, [("dot", MODEL, "Main model"), ("square", REFERENCE, "Reference"),
                         ("dashed", MUTED, f"Pre-registered bar, {BAR}")])
    ax = c.axes(left, 290, width, 100, xlim=(0, 0.0225), xticks=[k / 1000 for k in range(0, 21, 5)],
                xfmt=lambda v: number(v, 3), xlabel="McFadden skill against the training base rate", **common)
    line(ax, [BAR, BAR], [-0.6, 1.6], MUTED, width=1.5, dashed=True, zorder=2)
    for y, row in zip(pos, rows, strict=True):
        for key, color, marker in (("mcfadden_reference", REFERENCE, "s"), ("mcfadden", MODEL, "o")):
            dot(ax, [row[key]], [y], color, marker=marker, size=11)
            tag(ax, row[key] - 0.0003, y, number(row[key], 4), ha="right")
    return c.save(3, "Primary result by test season")


def figure_4(D) -> Path:
    """Reliability diagrams (bundle: calibration.reliability; slope and intercept from bar.seasons)."""
    R = D["R"]
    c = Canvas(448)
    c.legend(66, 22, [("line dot", MODEL, "Main model, 10 equal-count bins"), ("dashed", MUTED, "Perfect calibration")])
    ticks = [0.05, 0.1, 0.15, 0.2, 0.25]
    for i, (rel, row) in enumerate(zip(by_season(R["calibration"]["reliability"]), by_season(R["bar"]["seasons"]),
                                       strict=True)):
        x = 66 + i * 384
        c.title(x, 56, rel["season"], f"Slope {number(row['calibration_slope'], 3)}, "
                f"intercept {number(row['calibration_intercept'], 3)}")
        ax = c.axes(x, 90, 316, 300, xlim=(0.05, 0.27), ylim=(0.05, 0.27), xticks=ticks[1:], yticks=ticks,
                    xfmt=lambda v: number(v, 2), yfmt=lambda v: number(v, 2), grid="both",
                    xlabel="Mean predicted probability", ylabel="Share with a called foul" if i == 0 else None)
        check(len(rel["bins"]) == 10, "ten bins expected")
        line(ax, [0.05, 0.27], [0.05, 0.27], MUTED, width=1.5, dashed=True, zorder=2)
        xs, ys = [b["mean_pred"] for b in rel["bins"]], [b["observed"] for b in rel["bins"]]
        line(ax, xs, ys, MODEL)
        dot(ax, xs, ys, MODEL)
    return c.save(4, "Reliability diagrams by test season")


def operating_points(rel, report) -> tuple[list, list]:
    """The main model's exact operating points when the k highest of the 10 equal-count bins are flagged (k = 1-9).

    The bins are consecutive blocks of the possessions sorted by prediction, so their counts are cumulative sums of the
    ROC and precision-recall curves. Returns ([(false-positive rate, recall)], [(recall, precision)]).
    """
    bins = [(b["n"], round(b["observed"] * b["n"])) for b in rel["bins"]]
    check(all(abs(b["observed"] * b["n"] - k) < 1e-6 for b, (_, k) in zip(rel["bins"], bins, strict=True)),
          "a bin's observed rate is not a whole count")
    n, positives = (sum(v) for v in zip(*bins, strict=True))
    check(positives == report["tp"] + report["fn"] and n - positives == report["fp"] + report["tn"],
          "the reliability bins and the classification report hold different counts")
    roc, pr, flagged, hits = [], [], 0, 0
    for size, k in reversed(bins[1:]):
        flagged, hits = flagged + size, hits + k
        roc.append(((flagged - hits) / (n - positives), hits / positives))
        pr.append((hits / positives, hits / flagged))
    return roc, pr


def figure_5(D) -> Path:
    """ROC and precision-recall operating points of the main model (bundle: calibration.reliability and .classification)."""
    R = D["R"]
    c = Canvas(778)
    threshold = R["calibration"]["classification"]["threshold"]
    c.legend(66, 22, [("dot", MODEL, "Main model, top 10% to 90% of possessions flagged"),
                      ("ring", MODEL, f"Main model at the study threshold {number(threshold, 3)}")])
    c.legend(66, 46, [("dashed", MUTED, "No information (ROC diagonal; season prevalence)")])
    reports = by_season([r for r in R["calibration"]["classification"]["rows"] if r["subset"] == "overall"])
    share = [0, 0.2, 0.4, 0.6, 0.8, 1]
    for i, (rel, report, row) in enumerate(zip(by_season(R["calibration"]["reliability"]), reports,
                                               by_season(R["bar"]["seasons"]), strict=True)):
        x, primary = 66 + i * 384, R["bundle"]["primary"][rel["season"]]
        roc, pr = operating_points(rel, report)
        c.title(x, 82, f"{rel['season']}, ROC",
                f"ROC AUC: main {number(row['auc'], 3)}, reference {number(row['auc_reference'], 3)}")
        ax = c.axes(x, 114, 316, 250, xlim=(0, 1), ylim=(0, 1), xticks=share, yticks=share,
                    xfmt=lambda v: number(v, 1), yfmt=lambda v: number(v, 1), grid="both",
                    xlabel="False-positive rate", ylabel="Recall (true-positive rate)" if i == 0 else None)
        line(ax, [0, 1], [0, 1], MUTED, width=1.5, dashed=True, zorder=2)
        xs, ys = zip((0, 0), *roc, (1, 1), strict=True)
        line(ax, xs, ys, MODEL, width=1.25)
        dot(ax, *zip(*roc, strict=True), MODEL)
        ring(ax, [report["fp"] / (report["fp"] + report["tn"])], [report["recall"]], MODEL)
        c.title(x, 444, f"{rel['season']}, precision-recall",
                f"PR AUC: main {number(row['pr_auc'], 3)}, reference {number(primary['reference_pr_auc'], 3)}")
        ax = c.axes(x, 476, 316, 244, xlim=(0, 1), ylim=(0, 0.3), xticks=share, yticks=[0, 0.1, 0.2, 0.3],
                    xfmt=lambda v: number(v, 1), yfmt=lambda v: number(v, 1), grid="both", xlabel="Recall",
                    ylabel="Precision" if i == 0 else None)
        line(ax, [0, 1], [primary["prevalence"]] * 2, MUTED, width=1.5, dashed=True, zorder=2)
        dot(ax, *zip(*pr, strict=True), MODEL)
        ring(ax, [report["recall"]], [report["precision"]], MODEL)
    return c.save(5, "ROC and precision-recall operating points by test season")


def bar_facets(c, y, rows, *, xmax, ticks, digits, tick_digits, xlabel, label_width, pitch):
    """Horizontal bars, one facet per test season, over one shared axis label. Rows are (label, value per season, SD per
    season or None)."""
    gap, right = 30, 14
    width = (WIDTH - label_width - gap - right) / 2
    height = pitch * len(rows)
    for i, season in enumerate(SEASONS):
        x = label_width + i * (width + gap)
        c.title(x, y - 12, season)
        ax = c.axes(x, y, width, height, xlim=(0, xmax), ylim=(len(rows) - 0.5, -0.5), xticks=ticks,
                    yticks=range(len(rows)), xfmt=lambda v: number(v, tick_digits), yfmt=lambda k: rows[k][0],
                    grid="x", ylabels=i == 0)
        ax.barh(range(len(rows)), [r[1][i] for r in rows], height=12 / pitch, color=MODEL, zorder=3)
        for k, (_, values, sds) in enumerate(rows):
            end = values[i]
            if sds is not None:
                ax.plot([values[i] - sds[i], values[i] + sds[i]], [k, k], color=INK, linewidth=1.5 * PT, zorder=4,
                        solid_capstyle="butt")
                end += sds[i]
            tag(ax, end + xmax * 0.015, k, number(values[i], digits))
        line(ax, [0, 0], [len(rows) - 0.5, -0.5], MUTED, width=1, zorder=4)
    if xlabel:
        c.text(label_width + width + gap / 2, y + height + 42, xlabel, color=MUTED, ha="center")


def figure_6(D) -> Path:
    """Grouped permutation importance (bundle: permutation.rows)."""
    rows = []
    for r in D["R"]["permutation"]["rows"]:
        seasons = by_season(r["per_season"])
        rows.append((r["group"], [s["mean"] for s in seasons], [s["sd"] for s in seasons]))
    check(len(rows) == len(foul_features.MAIN_GROUPS), "one row per main feature group expected")
    rows.sort(key=lambda r: -sum(r[1]))
    c = Canvas(432)
    bar_facets(c, 44, rows, xmax=0.0089, ticks=[0, 0.002, 0.004, 0.006, 0.008], digits=5, tick_digits=3, label_width=156,
               pitch=28, xlabel="Mean increase in log loss")
    c.text(156, 422, "Bar: mean of 5 repeats. Line: one standard deviation over the repeats either way.", color=MUTED)
    return c.save(6, "Grouped permutation importance by test season (descriptive)")


def figure_7(D) -> Path:
    """Mean absolute SHAP values and interactions (bundle: shap.features, interactions.pairs)."""
    R = D["R"]

    def rows(entries, label):
        out = [(label(e), [s["mean_abs"] for s in by_season(e["per_season"])], None) for e in entries]
        return sorted(out, key=lambda r: -sum(r[1]))

    def pair(e):
        return f" {TIMES} ".join(e["pair"])

    pairs = R["interactions"]["pairs"]
    c = Canvas(852)
    c.title(16, 20, "Features: the ten largest")
    bar_facets(c, 60, rows(R["shap"]["features"], lambda e: e["feature"]), xmax=0.11, ticks=[0, 0.02, 0.04, 0.06, 0.08, 0.1],
               digits=4, tick_digits=2, label_width=300, xlabel="Mean absolute SHAP value (log-odds)", pitch=26)
    shared = {"xmax": 0.0228, "ticks": [0, 0.01, 0.02], "digits": 4, "tick_digits": 2, "label_width": 300, "pitch": 26}
    c.title(16, 402, "Interactions: the five declared pairs")
    bar_facets(c, 442, rows([p for p in pairs if p["declared"]], pair), xlabel=None, **shared)
    c.title(16, 628, "Interactions: the five largest other pairs")
    bar_facets(c, 668, rows([p for p in pairs if not p["declared"]], pair), xlabel="Mean absolute total interaction (log-odds)",
               **shared)
    return c.save(7, "SHAP attributions and interactions by test season")


def dependence(ax, curve, *, joined=True):
    """Partial dependence with the centred ICE percentiles anchored at the curve's first grid value (as in the artifact)."""
    x, pd = curve["x"], curve["pd"]
    low, mid, high = ([pd[0] + v for v in curve[f"ice_centred_{q}"]] for q in ("p10", "p50", "p90"))
    check(len(x) == len(pd) == len(low) == len(mid) == len(high), "curve arrays differ in length")
    lo, hi = ax.get_ylim()
    check(all(lo <= v <= hi for v in (*pd, *low, *mid, *high)), "a dependence value falls outside the drawn range")
    if joined:
        ax.fill_between(x, low, high, color=MODEL, alpha=0.18, linewidth=0, zorder=2)
        line(ax, x, mid, INK, width=1.25, dashed=True)
        line(ax, x, pd, MODEL)
    else:
        for k in range(len(x)):
            ax.plot([x[k], x[k]], [low[k], high[k]], color=MODEL, alpha=0.3, linewidth=6 * PT, zorder=2,
                    solid_capstyle="butt")
        ax.plot(x, mid, linestyle="none", marker="_", markersize=18 * PT, markeredgewidth=1.5 * PT, color=INK, zorder=3)
        dot(ax, x, pd, MODEL)


def dependence_pair(c, x, y, w, h, curves, *, title, xlabel, ylim, yticks, xticks, xfmt, gap=10, joined=True,
                    ylabels=True, ylabel=None, notes=None, subtitle=None):
    """Two facets (2024-25, 2025-26) for one feature on common axes, with the missing-value prediction beside the curve."""
    curves = by_season(curves)
    c.title(x, y, title, subtitle)
    top = y + (49 if subtitle else 30) + (19 if notes else 0)
    xs = [v for curve in curves for v in curve["x"]]
    span = max(xs) - min(xs)
    missing = [curve.get("pd_missing") for curve in curves]
    pad = 0.04 if joined else 0.4
    xlim = (min(xs) - pad * span, max(xs) + (0.17 if any(m is not None for m in missing) else 0) * span + pad * span)
    if not joined:
        xlim = (-0.4, 1.95)
    for i, curve in enumerate(curves):
        left = x + i * (w + gap)
        c.text(left, y + (39 if subtitle else 20), curve["season"], color=INK)
        if notes:
            c.text(left, y + (58 if subtitle else 39), notes[i], color=MUTED)
        ax = c.axes(left, top, w, h, xlim=xlim, ylim=ylim, xticks=xticks, yticks=yticks, xfmt=xfmt,
                    yfmt=lambda v: number(v, 2), ylabels=ylabels and i == 0, ylabel=ylabel if i == 0 else None)
        dependence(ax, curve, joined=joined)
        if missing[i] is not None:
            check(ylim[0] <= missing[i] <= ylim[1], "a missing-value prediction falls outside the drawn range")
            hollow(ax, [max(xs) + 0.13 * span if joined else 1.65], [missing[i]], INK, marker="D", size=7)
    c.text(x + w + gap / 2, top + h + 42, xlabel, color=MUTED, ha="center")


DEPENDENCE_LEGEND = [("line", MODEL, "Partial dependence"), ("band", MODEL, "ICE, 10th to 90th percentile"),
                     ("thin dashed", INK, "ICE median"), ("diamond", INK, "Feature missing")]


def figure_8(D) -> Path:
    """Partial dependence of the top eight features (bundle: pdp.features)."""
    features = {f["feature"]: f for f in D["R"]["pdp"]["features"]}
    rank = {name: k for k, name in enumerate(features, 1)}
    whole = {"xfmt": lambda v: number(v, 0)}
    layout = [
        ("game_seconds_left", "Regulation seconds left", [500, 1500, 2500], whole),
        ("offense_margin", "Offense's lead (points)", [-15, 0, 15], whole),
        ("off_lineup_draw_sum", "Fouls drawn per possession, lineup sum", [0.14, 0.18, 0.22],
         {"xfmt": lambda v: number(v, 2)}),
        ("def_lineup_commit_sum", "Fouls committed per possession, lineup sum", [0.15, 0.18, 0.21],
         {"xfmt": lambda v: number(v, 2)}),
        ("clock", "Seconds left in the period", [200, 400, 600], whole),
        ("off_committed_so_far", "Fouls committed by the offense so far", [0, 6, 12, 18], whole),
    ]
    check(set(features) == {n for n, *_ in layout} | {"prev_end", "era_2024b"}, "the bundle's top eight features changed")
    c = Canvas(1214)
    c.legend(16, 22, DEPENDENCE_LEGEND)
    limits, ticks = (0.10, 0.19), [0.10, 0.12, 0.14, 0.16, 0.18]
    for k, (name, xlabel, xticks, fmt) in enumerate(layout):
        row, column = divmod(k, 2)
        dependence_pair(c, 66 + column * 388, 62 + row * 232, 158, 124, features[name]["curves"],
                        title=f"{rank[name]}. {name}", xlabel=xlabel, ylim=limits, yticks=ticks, xticks=xticks,
                        ylabel="Predicted probability" if column == 0 else None, **fmt)

    previous, era = features["prev_end"], features["era_2024b"]
    order = sorted(range(len(previous["categories"])), key=lambda j: -by_season(previous["curves"])[0]["pd"][j])
    check(all(curve["x"] == [1.0] for curve in era["curves"]), "era_2024b is no longer constant on the test rows")
    blocks = [(rank["prev_end"], "prev_end", previous, [previous["categories"][j] for j in order], order, 764, 24),
              (rank["era_2024b"], "era_2024b", era, ["era_2024b = 1"], [0], 1122, 28)]
    for position, name, feature, labels, index, y, pitch in blocks:
        c.title(16, y, f"{position}. {name}")
        for i, curve in enumerate(by_season(feature["curves"])):
            x, height = 136 + i * 332, pitch * len(labels)
            c.text(x, y if name == "era_2024b" else y + 20, curve["season"], color=INK)
            ax = c.axes(x, y + (9 if name == "era_2024b" else 30), 316, height, xlim=limits,
                        ylim=(len(labels) - 0.5, -0.5), xticks=ticks, yticks=range(len(labels)),
                        xfmt=lambda v: number(v, 2), yfmt=lambda j, labels=labels: labels[j], grid="x", ylabels=i == 0,
                        xlabel="Predicted probability")
            start = curve["pd"][0]
            for row, j in enumerate(index):
                low, mid, high = (start + curve[f"ice_centred_{q}"][j] for q in ("p10", "p50", "p90"))
                check(limits[0] <= low <= high <= limits[1], "a dependence value falls outside the drawn range")
                ax.plot([low, high], [row, row], color=MODEL, alpha=0.3, linewidth=6 * PT, solid_capstyle="butt", zorder=2)
                ax.plot([mid], [row], linestyle="none", marker="|", markersize=17 * PT, markeredgewidth=1.5 * PT,
                        color=INK, zorder=3)
                dot(ax, [curve["pd"][j]], [row], MODEL)
    return c.save(8, "Partial dependence of the top eight features by test season (descriptive)")


def figure_9(D) -> Path:
    """The declared lineup reads (bundle: players.reads; the interaction from interactions.pairs)."""
    R = D["R"]
    reads = {(r["read"], r["feature"]): by_season(r["per_season"]) for r in R["players"]["reads"]}
    check(len(reads) == 9, "nine declared reads expected")
    pair = next(p for p in R["interactions"]["pairs"] if set(p["pair"]) == {"off_lineup_ft_pct_min", "endgame_window"})
    check(all(s["mean_abs"] == 0 for s in by_season(pair["per_season"])), "the endgame_window interaction is no longer 0")
    c = Canvas(1130)
    c.legend(16, 22, DEPENDENCE_LEGEND)
    normal = {"ylim": (0.140, 0.176), "yticks": [0.14, 0.15, 0.16, 0.17]}
    late = {"ylim": (0.185, 0.221), "yticks": [0.19, 0.20, 0.21, 0.22]}
    two = {"xfmt": lambda v: number(v, 2)}

    def draw(read, feature, x, y, *, w=158, h=124, limits=normal, shap=True, **kw):
        curves = reads.pop((read, feature))
        notes = [f"|SHAP| {number(s['mean_abs_shap'], 4)}" for s in curves] if shap else None
        dependence_pair(c, x, y, w, h, curves, title=feature, notes=notes, **limits, **kw)

    def heading(y, s):
        c.text(16, y, s, size=HEAD, color=MUTED)

    axis = {"ylabel": "Predicted probability"}
    heading(58, "Bigs")
    draw("bigs", "def_lineup_reb_share_max", 66, 86, xlabel="Highest prior rebound rate, defense", xticks=[0.06, 0.08],
         **two, **axis)
    draw("bigs", "off_lineup_reb_share_max", 454, 86, xlabel="Highest prior rebound rate, offense", xticks=[0.06, 0.08],
         **two)
    draw("bigs", "off_lineup_rim_share_max", 66, 340, xlabel="Highest prior share of shots at the rim",
         xticks=[0.35, 0.5, 0.65], **two, **axis)
    draw("bigs", "off_lineup_rim_share_mean", 454, 340, xlabel="Mean prior share of shots at the rim",
         xticks=[0.25, 0.35], **two)
    heading(594, "Hack-a-player")
    draw("hack_a_player", "off_lineup_ft_pct_min", 66, 622, shap=False, xlabel="Lowest prior FT% (share made)",
         xticks=[0.6, 0.67, 0.74], subtitle="Rows with more than 2 min left in the period", **two, **axis)
    c.text(404, 594, "Intentional fouling: end-game rows, own scale", size=HEAD, color=MUTED)
    draw("intentional_fouling_when_trailing", "off_lineup_ft_pct_min", 454, 622, shap=False, limits=late,
         xlabel="Lowest prior FT% (share made)", xticks=[0.6, 0.67, 0.74],
         subtitle="SHAP interaction with endgame_window: 0", **two)
    heading(874, "Stars and usage")
    star = {"w": 110, "joined": False, "xticks": [0, 1], "xfmt": lambda v: "yes" if v else "no", "gap": 6}
    draw("star_usage", "off_star", 66, 902, xlabel="Star on offense", **star, **axis)
    draw("star_usage", "def_star", 312, 902, xlabel="Star on defense", ylabels=False, **star)
    draw("star_usage", "off_lineup_usage_max", 558, 902, w=110, gap=6, xlabel="Highest prior usage", xticks=[0.25, 0.35],
         ylabels=False, **two)
    check(not reads, "a declared read was not drawn")
    return c.save(9, "Lineup-profile, free-throw and star reads by test season (descriptive)")


def figure_10(D) -> Path:
    """Learning curves (preview: M_learning_curve; bundle: learning_curve)."""
    LC, M = D["R"]["learning_curve"], D["preview"]["M_learning_curve"]
    fold = []
    for mean in M["fraction_means"]:
        skills = [p["skill"] for p in M["points"] if p["fraction"] == mean["fraction"]]
        fold.append((mean["n"], mean["skill"], min(skills), max(skills)))
    law = M["power_law"]
    panels = [("2023-24 (tuning fold)", fold, (law["a"], law["b"], law["c"], fold[-1][0]),
               [(m, M["extrapolation"][f"{m}x"]["skill"], M["extrapolation"][f"{m}x"]["interval_95"]) for m in (2, 5)])]
    for season in SEASONS:
        points = [(p["n_possessions"], p["skill_mean"], p["skill_min"], p["skill_max"]) for p in LC["points"]
                  if p["eval_set"] == season]
        fit = next(f for f in LC["fit"] if f["eval_set"] == season)
        extra = [(x["multiple"], x["skill"], x["ci95"]) for x in LC["extrapolation"] if x["eval_set"] == season]
        panels.append((f"{season} (test)", points, (fit["a"], fit["b"], fit["c"], fit["n_scale"]), extra))
    c = Canvas(428)
    c.legend(72, 22, [("dot", MODEL, "Mean of 3 seeds, with their range"), ("line", MODEL, "Fitted a − b·(n / full n)^(−c)")])
    c.legend(72, 46, [("dashed", MODEL, "Curve beyond the data"),
                      ("circle", MODEL, "Extrapolation to 2× and 5×, 95% interval (seeds only)")])
    c.legend(72, 70, [("thin dashed", MUTED, f"Pre-registered bar for the test seasons, {BAR}")])
    limits, y_limits, width = (38_000, 3_800_000), (0.010, 0.025), 228
    for i, (title, points, (a, b, power, scale), extra) in enumerate(panels):
        x = 72 + i * (width + 14)
        c.title(x, 104, title)
        ax = c.axes(x, 118, width, 250, xlim=limits, ylim=y_limits, yticks=[0.010, 0.015, 0.020, 0.025],
                    yfmt=lambda v: number(v, 3), ylabel="McFadden skill" if i == 0 else None, ylabel_x=12, ylabels=i == 0,
                    xlabel="Training possessions (log scale)")
        ax.set_xscale("log")
        ax.set_xlim(limits)
        ax.set_xticks([50_000, 200_000, 1_000_000, 3_000_000], ["50K", "200K", "1M", "3M"])
        ax.minorticks_off()

        def skill(n, a=a, b=b, power=power, scale=scale):
            return a - b * (n / scale) ** (-power)

        check(max(abs(skill(m * scale) - s) for m, s, _ in extra) < 1e-6, f"{title}: the fit and its extrapolation differ")
        start, end = points[0][0], extra[-1][0] * scale
        if "test" in title:
            line(ax, limits, [BAR, BAR], MUTED, width=1.25, dashed=True, zorder=2)
        for lo, hi, dashed in ((start, points[-1][0], False), (points[-1][0], end, True)):
            grid = [lo * (hi / lo) ** (k / 40) for k in range(41)]
            line(ax, grid, [skill(n) for n in grid], MODEL, dashed=dashed)
        for n, mean, low, high in points:
            ax.plot([n, n], [low, high], color=MODEL, linewidth=1.5 * PT, zorder=3, solid_capstyle="butt")
            dot(ax, [n], [mean], MODEL)
        for m, value, (low, high) in extra:
            check(y_limits[0] <= low <= high <= y_limits[1], "an extrapolation interval falls outside the drawn range")
            ax.plot([m * scale] * 2, [low, high], color=MODEL, linewidth=1.5 * PT, zorder=3, solid_capstyle="butt")
            hollow(ax, [m * scale], [value], MODEL)
    return c.save(10, "Skill against the number of training possessions (descriptive)")


FIGURES = (figure_1, figure_2, figure_3, figure_4, figure_5, figure_6, figure_7, figure_8, figure_9, figure_10)


def main() -> int:
    foul_guard.install()
    data = load_inputs()
    OUT.mkdir(parents=True, exist_ok=True)
    with matplotlib.rc_context(RC):
        for draw in FIGURES:
            path = draw(data)
            print(f"wrote {path.relative_to(REPO)} (sha256 {hashlib.sha256(path.read_bytes()).hexdigest()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
