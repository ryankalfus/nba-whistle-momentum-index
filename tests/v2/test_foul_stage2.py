"""Offline tests for the Stage 2 integration report and development sanity fit (`foul-stage2-report-v4`).

Synthetic frames only: no archive, cohort or real target file is read.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from whistle_research import foul_features, foul_lock, foul_stage2, foul_state


def _keys(games=(("0022000001", "2020-21", "regular_season", 3), ("0042000001", "2020-21", "playoffs", 2),
                 ("0022300001", "2023-24", "regular_season", 4))):
    rows = [(g, p, s, t) for g, s, t, n in games for p in range(1, n + 1)]
    return pd.DataFrame(rows, columns=["game_id", "possession_number", "season", "game_type"])


def _ledger(selected):
    counts = selected.groupby(["game_id", "season", "game_type"]).size().rename("n_possessions_reconstructed")
    return counts.reset_index()


def test_alignment_passes_and_counts_by_season_and_type():
    selected = _keys()
    out = foul_stage2.check_alignment(selected, _ledger(selected), selected.sample(frac=1, random_state=1),
                                      selected.iloc[::-1], selected)
    assert out["ok"] and out["selected_rows"] == out["feature_rows"] == out["target_rows"] == 9
    assert {(r["season"], r["game_type"]): r["ledger_possessions"] for r in out["per_season_game_type"]} == {
        ("2020-21", "playoffs"): 2, ("2020-21", "regular_season"): 3, ("2023-24", "regular_season"): 4}


@pytest.mark.parametrize("case", ["missing_feature", "duplicate_target", "target_other_season", "sequence_order",
                                  "sequence_extra", "ledger_games"])
def test_alignment_fails_closed(case):
    selected = _keys()
    ledger, features, targets, sequences = _ledger(selected), selected.copy(), selected.copy(), selected.copy()
    if case == "missing_feature":
        features = features.iloc[1:]
    elif case == "duplicate_target":
        targets = pd.concat([targets.iloc[1:], targets.iloc[:1], targets.iloc[:1]])
    elif case == "target_other_season":
        targets.loc[0, "season"] = "2021-22"
    elif case == "sequence_order":
        sequences = sequences.iloc[::-1]
    elif case == "sequence_extra":
        sequences = pd.concat([sequences, sequences.iloc[:1].assign(possession_number=99)])
    elif case == "ledger_games":
        ledger.loc[0, "n_possessions_reconstructed"] += 1
    with pytest.raises(foul_stage2.Stage2Error):
        foul_stage2.check_alignment(selected, ledger, features, targets, sequences)


def test_tables_hold_rates_and_counts_only():
    rates = {f"{k}_{f}": 0.99 for k in ("prefix", "retro_consistency") for f in (
        "fouler_in_def_lineup_rate", "drawer_in_off_lineup_rate", "fouler_in_def_lineup_or_subbed_in_rate",
        "drawer_in_off_lineup_or_subbed_in_rate")}
    rates.update(prefix_window_sides_checked=12, prefix_window_check_agreement_rate=1.0,
                 prefix_window_side_consistent_rate=1.0, prefix_window_members_confirmed_rate=0.8)
    receipt = {"coverage": [{"season": "2020-21", "game_type": "regular_season", "games": 2, "possessions": 10,
                             "def_lineup_known_rate": 0.8, "off_lineup_known_rate": 0.79,
                             "lineup_known_rate": 0.75}],
               "lineup_audit": [{"season": "2020-21", "game_type": "regular_season",
                                 "retro_def_lineup_known_rate": 0.999, "retro_off_lineup_known_rate": 0.999,
                                 **rates}]}
    table = foul_stage2.lineup_audit_table(receipt)
    assert list(table.columns) == list(foul_stage2.LINEUP_AUDIT_COLUMNS) and len(table) == 1
    assert not [c for c in table.columns if "foul" in c and not c.endswith("_rate")]
    # The retrospective fouler/drawer agreement holds by construction: never reported as evidence (review F3).
    assert not [c for c in table.columns if c.startswith("retro_") and ("fouler" in c or "drawer" in c)]
    assert "prefix_window_check_agreement_rate" in table.columns
    coverage = {"2020-21/regular_season": {"rows": 10, "games": 2, "non_missing_share": {"clock": 1.0, "lag_1": 0.9}}}
    long = foul_stage2.coverage_table({"coverage": coverage})
    assert set(long["feature"]) == {"clock", "lag_1"} and set(long["group"]) == {"game_clock_score", "history_lags"}
    coverage["2020-21/regular_season"]["non_missing_share"]["recent_foul"] = 0.8
    with pytest.raises(foul_stage2.Stage2Error, match="outcome-dependent"):
        foul_stage2.coverage_table({"coverage": coverage})


def _audit_receipt(seasons, rate=0.98765432):
    rates = {f"prefix_{f}": rate for f in (
        "fouler_in_def_lineup_rate", "drawer_in_off_lineup_rate", "fouler_in_def_lineup_or_subbed_in_rate",
        "drawer_in_off_lineup_or_subbed_in_rate")}
    rates.update(prefix_window_sides_checked=12, prefix_window_check_agreement_rate=0.987654,
                 prefix_window_side_consistent_rate=1.0, prefix_window_members_confirmed_rate=0.812345,
                 retro_def_lineup_known_rate=0.999, retro_off_lineup_known_rate=0.999)
    return {"coverage": [{"season": s, "game_type": "playoffs", "games": 2, "possessions": 10,
                          "def_lineup_known_rate": 0.8, "off_lineup_known_rate": 0.79, "lineup_known_rate": 0.75}
                         for s in seasons],
            "lineup_audit": [{"season": s, "game_type": "playoffs", **rates} for s in seasons]}


def test_protected_fouler_drawer_rates_are_coarse():
    """Stage 3 review LL-1: rates over a foul count are rounded for 2022-23..2025-26 and (amendment
    foul-predictor-v1.1) the prospective 2026-27 only; nothing else changes."""
    seasons = ("2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26", "2026-27")
    table = foul_stage2.lineup_audit_table(_audit_receipt(seasons)).set_index("season")
    assert set(foul_stage2.PROTECTED_AUDIT_SEASONS) == {"2022-23", "2023-24", "2024-25", "2025-26", "2026-27"}
    for column in foul_stage2.AUDIT_FOUL_DENOMINATOR:
        assert table.loc[["2020-21", "2021-22"], column].tolist() == [0.98765432, 0.98765432]
        assert set(table.loc[list(foul_stage2.PROTECTED_AUDIT_SEASONS), column]) == {0.988}
    # Rates over possessions or possession sides keep their precision in every season.
    assert set(table["prefix_window_check_agreement_rate"]) == {0.987654}
    assert set(table["prefix_window_members_confirmed_rate"]) == {0.812345}


# Prior range of a foul-count denominator: 12% to 24% of the possessions with a known lineup on that side
# (counted defensive fouls per possession are about 0.2). The narrow range makes the check strict.
_PRIOR = (0.12, 0.24)
_MIN_CANDIDATES = 100


def _decimals(text: str) -> int:
    return len(text.split(".", 1)[1]) if "." in text else 0


def _candidates(rate: float, decimals: int, low: int, high: int) -> list[int]:
    """Integer denominators b in [low, high] with an integer a <= b such that a / b rounds to ``rate``."""
    half = 0.5 * 10.0 ** -decimals + 1e-12
    out = []
    for b in range(max(1, low), high + 1):
        centre = rate * b
        if any(0 <= a <= b and abs(a / b - rate) <= half for a in (int(centre) - 1, int(centre), int(centre) + 1)):
            out.append(b)
    return out


def _identifiability_problems(rows, rate_text, known_of) -> list[str]:
    """Counts only: (season, type, column, candidates, span share). Never a rate, a candidate or a count of fouls."""
    problems = []
    for row in rows:
        if row["season"] not in foul_stage2.PROTECTED_AUDIT_SEASONS:
            continue
        for column, known_column in foul_stage2.AUDIT_FOUL_DENOMINATOR.items():
            text = rate_text(row, column)
            if text is None:
                continue
            decimals = _decimals(text)
            if decimals > foul_stage2.PROTECTED_AUDIT_DECIMALS:
                problems.append(f"{row['season']} {row['game_type']} {column}: {decimals} decimals")
                continue
            base = int(row["possessions"]) * known_of(row, known_column)
            low, high = int(_PRIOR[0] * base), int(_PRIOR[1] * base) + 1
            # The declared precision, not the printed digits (0.990 prints as 0.99): the stricter reading.
            found = _candidates(float(text), foul_stage2.PROTECTED_AUDIT_DECIMALS, low, high)
            span = (max(found) - min(found)) / (high - low) if found else 0.0
            if len(found) < _MIN_CANDIDATES or span < 0.5:
                problems.append(f"{row['season']} {row['game_type']} {column}: {len(found)} candidates, "
                                f"span {span:.2f}")
    return problems


def test_committed_lineup_audit_does_not_identify_protected_foul_counts():
    """Stage 3 review LL-1 (regression): in the committed lineup_audit.csv and the README table, every rate whose
    denominator counts fouls in a protected season is published at a precision where at least 100 integer
    denominators, spread over at least half of a narrow prior range, fit it. Prints counts only."""
    import csv
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "research" / "foul_predictors_2026_12_11" / "stage2"
    rows = list(csv.DictReader((root / "lineup_audit.csv").open(encoding="utf-8")))
    # Every protected archived season has rows; 2026-27 (also coarsened, amendment foul-predictor-v1.1) has none yet.
    assert {r["season"] for r in rows} >= set(foul_stage2.PROTECTED_AUDIT_SEASONS) - {"2026-27"}
    assert "2026-27" not in {r["season"] for r in rows}
    assert list(rows[0]) == list(foul_stage2.LINEUP_AUDIT_COLUMNS)
    problems = _identifiability_problems(rows, lambda row, column: row[column] or None,
                                         lambda row, column: float(row[column]))
    assert not problems, problems
    # README table: percentages; the fouler and drawer columns of protected rows carry at most one decimal.
    known = {(r["season"], r["game_type"]): r for r in rows}
    readme = (root / "README.md").read_text(encoding="utf-8")
    header = "| Season | Type | Games | Possessions | Def known | Off known | Both known | Fouler in def | Drawer in off |"
    table = readme[readme.index(header):].split("\n\n", 1)[0].splitlines()[2:]
    cells = [[c.strip() for c in line.strip("|").split("|")] for line in table]
    assert len(cells) == len(rows)
    kinds = {"PO": "playoffs", "RS": "regular_season"}
    readme_rows = [{"season": c[0], "game_type": kinds[c[1]], "possessions": c[3].replace(",", ""),
                    "prefix_fouler_in_def_lineup_rate": c[7], "prefix_drawer_in_off_lineup_rate": c[8]} for c in cells]

    def percent(row, column):
        if column not in row:
            return None
        whole, _, frac = row[column].partition(".")
        value = int(whole + frac) / 10 ** (len(frac) + 2)        # exact decimal shift, no float noise in the text
        return f"{value:.{len(frac) + 2}f}"

    problems = _identifiability_problems(readme_rows, percent,
                                         lambda row, column: float(known[(row["season"], row["game_type"])][column]))
    assert not problems, problems


def test_game_split_is_whole_game_and_deterministic():
    games = [f"00220000{i:02d}" for i in range(40)] * 3
    fit, held = foul_stage2.split_games(games)
    assert fit.isdisjoint(held) and fit | held == set(games) and len(held) == 4
    assert foul_stage2.split_games(list(reversed(games))) == (fit, held)


def _dev_world(tmp_path, n_games=24, per_game=40):
    rng = np.random.default_rng(0)
    rows = []
    for season, prefix in (("2020-21", "00220"), ("2021-22", "00221"), ("2023-24", "00223")):
        for g in range(n_games):
            for p in range(1, per_game + 1):
                rows.append({"game_id": f"{prefix}{g:05d}", "possession_number": p, "season": season,
                             "game_type": "regular_season", "date": f"{season[:4]}-12-{(g % 28) + 1:02d}",
                             "archive": "x"})
    frame = pd.DataFrame(rows)
    for column in foul_features.FEATURE_COLUMNS:
        frame[column] = rng.normal(size=len(frame))
    frame["prev_end"] = pd.Categorical(rng.choice(list(foul_state.PREV_END), size=len(frame)),
                                       categories=list(foul_state.PREV_END))
    frame["offense_team_id"] = rng.integers(1, 5, size=len(frame))
    frame["defense_team_id"] = rng.integers(1, 5, size=len(frame))
    frame["playoff_game_number"] = np.nan
    frame["period"] = rng.integers(1, 5, size=len(frame)).astype(float)
    frame["clock"] = rng.uniform(0, 720, size=len(frame))
    features_dir = tmp_path / "features"
    features_dir.mkdir()
    foul_lock.write_locked_frame(frame, features_dir, foul_features.FEATURE_TABLE)
    logit = 0.8 * frame["clock_squared"] - 1.5
    targets = frame[list(foul_lock.KEY_COLUMNS)].assign(y_any=(rng.uniform(size=len(frame)) < 1 / (1 + np.exp(-logit)))
                                                        .astype(int))
    foul_lock.write_targets(targets, features_dir)
    manifest = foul_lock.locked_manifest_sha256(features_dir, foul_features.FEATURE_TABLE)
    (features_dir / "receipt.json").write_text(json.dumps({"ok": True, "features_manifest_sha256": manifest,
                                                           "features_content_sha256": foul_features.content_digest(frame)}))
    return features_dir


def test_dev_sanity_uses_development_targets_only(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise AssertionError("the development fit must never consult the lock for other seasons")
    monkeypatch.setattr(foul_lock, "_git", no_git)
    features_dir = _dev_world(tmp_path)
    (features_dir / "locked" / "features" / "2023-24.pkl").unlink()  # a locked season's rows are never read
    params = {**foul_stage2.HGB_PARAMS, "max_iter": 30, "min_samples_leaf": 20, "n_iter_no_change": 5}
    out = foul_stage2.dev_sanity(features_dir, tmp_path / "sanity", params=params)
    assert out["ok"] and out["label"].startswith("PIPELINE SANITY CHECK")
    assert out["train"]["rows"] == out["evaluate"]["rows"] == 24 * 40
    assert out["train"]["fit_games"] + out["train"]["early_stopping_games"] == 24
    assert out["features_dropped_all_missing_in_training"] == ["playoff_game_number"]
    assert out["inputs"]["targets_access"]["seasons"] == ["2020-21", "2021-22"]
    assert out["inputs"]["features_access"]["seasons"] == ["2020-21", "2021-22"]
    assert out["metrics"]["trees_main"]["mcfadden"] > 0  # the planted signal is found
    assert json.loads((tmp_path / "sanity" / "result.json").read_text())["schema"] == foul_stage2.SANITY_SCHEMA
    with pytest.raises(FileExistsError):
        foul_stage2.dev_sanity(features_dir, tmp_path / "sanity", params=params)


def test_dev_sanity_refuses_a_tampered_feature_table(tmp_path):
    features_dir = _dev_world(tmp_path, n_games=4, per_game=5)
    path = features_dir / "locked" / "features" / "2020-21.pkl"
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(foul_lock.TargetsError, match="sha256"):
        foul_stage2.dev_sanity(features_dir, tmp_path / "sanity")
    manifest = features_dir / "locked" / "features" / "manifest.json"
    manifest.write_text(manifest.read_text() + " ")
    with pytest.raises(foul_stage2.Stage2Error, match="differs"):
        foul_stage2.dev_sanity(features_dir, tmp_path / "sanity2")


def test_committed_data_dictionary_matches_the_code():
    from pathlib import Path

    rendered = foul_stage2.render_dictionary()
    assert rendered.count("\n| `") == len(foul_features.data_dictionary())
    doc = Path(__file__).resolve().parents[2] / "docs" / "FOUL_FEATURES.md"
    assert rendered in doc.read_text(encoding="utf-8"), "regenerate with `python -m whistle_research.foul_stage2 dictionary`"


def test_report_refuses_an_existing_output_directory(tmp_path):
    """Second review nit: a report goes to a new directory, checked before any input is read."""
    (tmp_path / "report").mkdir()
    missing = tmp_path / "absent"
    with pytest.raises(FileExistsError):
        foul_stage2.report(missing, missing, missing, missing, missing, tmp_path / "report")


def test_selected_keys_read_identity_fields_through_foul_lock_under_the_guard(tmp_path):
    """Second review L1/spec-F1: rows.selected.jsonl holds every season's targets; the guard refuses it."""
    import hashlib

    from whistle_research import foul_guard
    cohort = tmp_path / "cohort"
    cohort.mkdir()
    rows = [{"game_id": "0022300001", "possession_number": p, "season": "2023-24", "game_type": "regular_season",
             "outcome": p % 2, "defense_counted_fouls": p % 2} for p in (1, 2)]
    data = "".join(json.dumps(r) + "\n" for r in rows).encode()
    (cohort / "rows.selected.jsonl").write_bytes(data)
    (cohort / "receipt.json").write_text(json.dumps({"ok": True,
                                                    "rows_selected_file_sha256": hashlib.sha256(data).hexdigest()}))
    foul_guard.uninstall()
    foul_guard.reset_violations()
    foul_guard.install()
    try:
        keys = foul_stage2.selected_keys(cohort)
        assert list(keys.columns) == ["game_id", "possession_number", "season", "game_type"] and len(keys) == 2
        assert foul_guard.violations() == []
        with pytest.raises(foul_guard.CohortFileAccess):
            pd.read_json(cohort / "rows.selected.jsonl", lines=True)
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()
