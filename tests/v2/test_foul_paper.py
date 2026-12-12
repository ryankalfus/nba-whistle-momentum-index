"""The paper draft's methods must match the pre-registration (foul-predictor-v1) and the feature contract.

Offline: reads only committed text files and module constants (never ``foul_spec.specification()``, which
hashes bound data).
"""

import re
from pathlib import Path

from whistle_research import foul_features, foul_spec

ROOT = Path(__file__).resolve().parents[2]
PAPER = ROOT / "docs" / "paper" / "FOUL_PAPER.md"
BAR = ROOT / "research" / "foul_predictors_2026_12_11" / "PROPOSED_BAR.md"


def _paper() -> str:
    return PAPER.read_text(encoding="utf-8")


def _section(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end)]


def test_bar_is_quoted_verbatim():
    text = _paper()
    begin, finish = "<!-- BAR-VERBATIM-START -->\n", "<!-- BAR-VERBATIM-END -->"
    block = text[text.index(begin) + len(begin):text.index(finish)]
    unquoted = [line[2:] if line.startswith("> ") else line.removeprefix(">") for line in block.splitlines()]
    assert "\n".join(unquoted) + "\n" == BAR.read_text(encoding="utf-8")


def test_feature_table_matches_declared_groups():
    table = _section(_paper(), "**Table 5. Possession-start feature groups", "**Groups outside the main model.**")
    rows = {}
    for line in table.splitlines():
        match = re.match(r"^\| `([a-z_0-9]+)` \| (yes|no) \| ([^|]+) \|", line)
        if match:
            rows[match.group(1)] = (match.group(2) == "yes", re.findall(r"`([a-z_0-9]+)`", match.group(3)))
    assert list(rows) == list(foul_features.FEATURE_GROUPS)
    for group, (main, columns) in rows.items():
        assert main == (group in foul_features.MAIN_GROUPS), group
        assert tuple(columns) == tuple(foul_features.FEATURE_GROUPS[group]), group
    assert tuple(foul_spec.MAIN_GROUPS) == tuple(foul_features.MAIN_GROUPS)
    assert f"the {len(foul_features.MAIN_TREE_FEATURES)}\ncolumns of the 11 main groups" in _paper()


def test_secondary_analyses_table_lists_exactly_a_to_p():
    table = _section(_paper(), "**Table 7. Pre-declared secondary analyses", "### 4.10 Independent replay")
    ids = re.findall(r"^\| ([A-P]) \|", table, flags=re.M)
    assert ids == list(foul_spec.secondary_analyses())


def test_declared_constants_appear_in_methods():
    methods = _section(_paper(), "## 3. Data", "## 5. The completed recent-foul-history study")
    for needle in (
        f"SEED = {foul_spec.SEED}",
        "Exact ties go to HGB",
        "Slope b inside [0.9, 1.1]",
        "15 of the 7,712 metadata games",
        "assignments.csv` has a row for the game",
        "CLE–DET is missing 4 games, MIN–SAS 3, LAL–OKC 1 and NYK–PHI 1",
        "conference finals (OKC–SAS, CLE–NYK) and the Finals (NYK–SAS) are missing",
        "It ends on\n2026-05-09",
        "cut by date, not by outcome",
        *(f"`{subset}`" for subset in ("era_2020_21", "era_2021_22", "era_2022_23_to_shift", "era_post_shift")),
        *(f"`{net}`" for net in ("seq_only_gru", "seq_only_transformer", "nn_features", "nn_fused_gru",
                                 "nn_fused_transformer")),
    ):
        assert needle in methods, needle
    for category in ("useful", "real but below the bar", "unsupported", "inconclusive", "withheld"):
        assert f"*{category}*" in methods, category


def test_paper_avoids_banned_wording():
    text = _paper().lower()
    for phrase in ("awaiting validation", "residual wmi", "empty arena ×", "binomialbayesmixedglm` with random"):
        assert phrase not in text, phrase


def test_methods_state_the_amended_spec_and_the_stage4_choices():
    """The spec hash, the chosen learner, n*, the calibration decision and the logistic C come from committed sources."""
    import json

    text = _paper()
    spec = (ROOT / "docs" / "FOUL_PREDICTOR_SPEC.md").read_text(encoding="utf-8")
    line = next(x for x in spec.splitlines() if x.startswith("spec_sha256"))
    assert line.split(":", 1)[1].strip() in text
    preview = json.loads((ROOT / "research" / "foul_predictors_2026_12_11" / "stage4" / "tuning_preview.json")
                         .read_text(encoding="utf-8"))
    winner, best = preview["selection_table"]["winner"], preview["selection_table"]["family_best"]
    cal = preview["calibration_decision"]
    methods = _section(text, "## 4. Methods", "## 5. The completed recent-foul-history study")
    assert f"`{winner['config_id']}`" in methods and f"n* = {winner['n_star']}" in methods
    assert f"`{best['hgb']['config_id']}`" in methods and f"n* = {best['hgb']['n_star']}" in methods
    assert f"b = {cal['b']:.5f}" in methods and cal["platt"] is False and "**no recalibration**" in methods
    assert f"C = {preview['selection_table']['logistic_c_selected']['C']}" in methods
    tuning = _section(text, "### 6.2 Model selection on the tuning fold", "### 6.3 Primary result")
    assert "Tuning-fold results, not held-out evidence." in tuning


def test_results_tables_are_generated_blocks_only():
    """Every test-season table of Section 6 sits inside a render-paper block (filled from the verified bundle)."""
    text = _paper()
    results = _section(text, "### 6.3 Primary result", "## 7. Discussion")
    outside = re.sub(r"<!-- BEGIN GENERATED: (\w+) .*?<!-- END GENERATED: \1 -->", "", results, flags=re.S)
    assert not re.search(r"^\|", outside, flags=re.M)
    assert results.count("<!-- BEGIN GENERATED:") == 16   # one per test-season table group
