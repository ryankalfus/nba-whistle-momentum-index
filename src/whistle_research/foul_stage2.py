"""Stage 2 integration report and development-season sanity fit (`foul-stage2-report-v4`).

Two commands, both outcome-lock phase 1 safe:

``report``
    Joins the four Stage 2 builds (``foul_state``, ``foul_features``, ``foul_sequences``,
    ``foul_crowd``) to the Stage 1 cohort and fails closed unless every selected possession has
    exactly one feature row, one target row (in the file of its own season) and one sequence
    index, and the per season x game type game and possession counts equal the cohort ledger.
    It writes outcome-free tables: ``alignment.json`` (counts only), ``lineup_audit.csv``
    (lineup coverage and agreement rates with game/possession counts, never foul counts; evidence from
    the prefix lineups only; the fouler/drawer rates, whose denominators count fouls, are rounded to
    ``PROTECTED_AUDIT_DECIMALS`` for 2022-23 to 2025-26 so the foul count cannot be solved for) and
    ``feature_coverage.csv`` (non-missing share per feature x season x game
    type, computed by the feature builder; columns whose missingness depends on recorded calls are left
    out: ``foul_state.MISSINGNESS_NOT_REPORTED`` for every season and
    ``foul_features.MISSINGNESS_NOT_REPORTED_PROTECTED`` outside 2020-21 and 2021-22). The selected rows
    are read through ``foul_lock.cohort_identity_rows`` (identity fields only), target and feature keys
    through ``foul_lock.target_keys`` / ``foul_lock.locked_keys`` (keys only, every file sha256-checked),
    the sequence index through ``SequenceStore.load_index``; no outcome-bearing value is loaded. The
    output directory must not exist.

``dev-sanity``
    A pipeline sanity check on the development seasons only (never evidence): the Stage 0 tree
    parameters fitted on the 2020-21 regular season with ``MAIN_TREE_FEATURES`` and evaluated on
    the 2021-22 regular season, next to the Stage 5 context logistic (C = 0.1) refitted on the
    same rows. Early stopping uses a whole-game hold-out of the training games (Stage 0 bug #9
    used a random row split). Targets come only from ``foul_lock.load_targets`` for 2020-21 and
    2021-22, which never consults the lock for other seasons because none is requested; the feature rows
    come from ``foul_lock.load_locked_frame`` for the same two seasons, and the design matrix passes
    ``foul_guard.assert_no_forbidden_predictors``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path

import numpy as np
import pandas as pd

from whistle_research import (foul_archives, foul_crowd, foul_features, foul_guard, foul_lock, foul_sequences,
                               plan_stage5)

# v4 (Stage 3 review LL-1, 2026-12-11): the fouler/drawer rates of the protected seasons are rounded to
# PROTECTED_AUDIT_DECIMALS in lineup_audit.csv.
SCHEMA = "foul-stage2-report-v4"
SANITY_SCHEMA = "foul-stage2-dev-sanity-v3"
KEYS = ("game_id", "possession_number")
GROUP = ("season", "game_type")
TRAIN = ("2020-21", "regular_season")
EVALUATE = ("2021-22", "regular_season")
DEV_SEASONS = (TRAIN[0], EVALUATE[0])
# Stage 0 tree parameters (research/foul_predictors_2026_12_11/explore_models.py), except that early
# stopping validates on whole held-out training games instead of a random 10% of rows.
HGB_PARAMS = {"learning_rate": 0.05, "max_iter": 600, "max_leaf_nodes": 31, "min_samples_leaf": 200,
              "l2_regularization": 1.0, "early_stopping": True, "n_iter_no_change": 30,
              "random_state": 20261211}
VALIDATION_GAME_SHARE = 0.1
SPLIT_SEED = 20261211
REFERENCE_C = 0.1
BOOTSTRAP_RESAMPLES = 1000
BOOTSTRAP_SEED = 137
ENDGAME_SECONDS = 180.0
STAGE0 = {"best_trees": {"mcfadden": 0.0202, "roc_auc": 0.5855,
                         "label": "Trees, all features - team identity + literature features"},
          "context_logistic": {"mcfadden": 0.0056, "roc_auc": 0.554},
          "audit_2021_22": {"fouler_in_def_lineup": 0.993, "drawer_in_off_lineup": 0.995,
                            "sample": "150 sampled 2021-22 games"}}


class Stage2Error(RuntimeError):
    """The Stage 2 builds do not fit together; nothing is reported."""


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _receipt(directory: Path, name: str = "receipt.json") -> dict:
    receipt = json.loads((Path(directory) / name).read_text(encoding="utf-8"))
    if receipt.get("ok") is not True:
        raise Stage2Error(f"{directory} receipt is not ok")
    return receipt


# --- alignment ----------------------------------------------------------------------------------

def selected_keys(cohort: Path) -> pd.DataFrame:
    """(game_id, possession_number, season, game_type) of ``rows.selected.jsonl`` in file order.

    The file's sha256 must equal the cohort receipt's. Only the key fields are kept.
    """
    receipt = _receipt(cohort)
    path = Path(cohort) / "rows.selected.jsonl"
    # foul_guard refuses the file (it holds every season's targets): hash and identity fields through foul_lock.
    if foul_lock.cohort_file_sha256(path) != receipt.get("rows_selected_file_sha256"):
        raise Stage2Error("rows.selected.jsonl differs from the cohort receipt")
    rows = [(str(row["game_id"]), int(row["possession_number"]), row["season"], row["game_type"])
            for row in foul_lock.cohort_identity_rows(path, (*KEYS, *GROUP))]
    return pd.DataFrame(rows, columns=[*KEYS, *GROUP])


def included_games(cohort: Path) -> pd.DataFrame:
    receipt = _receipt(cohort)
    path = Path(cohort) / "cohort_ledger.csv"
    if _sha(path) != receipt.get("ledger_file_sha256"):
        raise Stage2Error("cohort_ledger.csv differs from the cohort receipt")
    ledger = pd.read_csv(path, dtype=str, keep_default_na=False)
    ledger = ledger[ledger["status"] == "included"].copy()
    ledger["n_possessions_reconstructed"] = ledger["n_possessions_reconstructed"].astype(int)
    return ledger[["game_id", *GROUP, "n_possessions_reconstructed"]]


def _normalize(frame: pd.DataFrame, columns=(*KEYS, *GROUP)) -> pd.DataFrame:
    out = frame.loc[:, list(columns)].copy()
    out["game_id"] = out["game_id"].astype(str)
    out["possession_number"] = out["possession_number"].astype(np.int64)
    for column in GROUP:
        if column in out:
            out[column] = out[column].astype(str)
    return out.reset_index(drop=True)


def check_alignment(selected: pd.DataFrame, ledger: pd.DataFrame, feature_keys: pd.DataFrame,
                    target_keys: pd.DataFrame, sequence_keys: pd.DataFrame) -> dict:
    """Fail closed unless each selected possession has exactly one row in every table.

    ``sequence_keys`` must also be in the selected rows' file order (the sequence index is
    positional). ``target_keys`` carries the season of the file each row is stored in. Returns
    counts only.
    """
    selected = _normalize(selected)
    if selected.duplicated(list(KEYS)).any():
        raise Stage2Error("selected rows repeat a key")
    problems = []
    tables = {"features": _normalize(feature_keys), "targets": _normalize(target_keys),
              "sequences": _normalize(sequence_keys)}
    for name, frame in tables.items():
        if len(frame) != len(selected):
            problems.append(f"{name}: {len(frame)} rows, selected {len(selected)}")
        if frame.duplicated(list(KEYS)).any():
            problems.append(f"{name}: repeated keys")
        merged = selected.merge(frame, on=list(KEYS), how="outer", indicator=True, suffixes=("", f"_{name}"))
        unmatched = int((merged["_merge"] != "both").sum())
        if unmatched:
            problems.append(f"{name}: {unmatched} keys not matched one-to-one")
        both = merged[merged["_merge"] == "both"]
        for column in GROUP:
            if (both[column] != both[f"{column}_{name}"]).any():
                problems.append(f"{name}: {column} disagrees with the selected rows")
    if not tables["sequences"][list(KEYS)].equals(selected[list(KEYS)]):
        problems.append("sequences: index order differs from rows.selected.jsonl")
    ledger = ledger.copy()
    ledger["game_id"] = ledger["game_id"].astype(str)
    expected = ledger.groupby(list(GROUP)).agg(games=("game_id", "nunique"),
                                               possessions=("n_possessions_reconstructed", "sum"))
    groups = {}
    for name, frame in {"selected": selected, **tables}.items():
        counts = frame.groupby(list(GROUP)).agg(games=("game_id", "nunique"), possessions=("game_id", "size"))
        if not counts.sort_index().equals(expected.sort_index().astype(counts.dtypes.to_dict())):
            problems.append(f"{name}: games/possessions per season x game type differ from the ledger")
        groups[name] = counts
    if set(selected["game_id"]) != set(ledger["game_id"]):
        problems.append("selected games differ from the ledger's included games")
    if problems:
        raise Stage2Error("; ".join(problems))
    per_group = [{"season": s, "game_type": g, "ledger_games": int(row["games"]),
                  "ledger_possessions": int(row["possessions"]),
                  **{f"{name}_rows": int(groups[name].loc[(s, g), "possessions"]) for name in tables},
                  "selected_rows": int(groups["selected"].loc[(s, g), "possessions"])}
                 for (s, g), row in expected.sort_index().iterrows()]
    return {"ok": True, "selected_rows": int(len(selected)), "included_games": int(ledger["game_id"].nunique()),
            "feature_rows": int(len(tables["features"])), "target_rows": int(len(tables["targets"])),
            "sequence_rows": int(len(tables["sequences"])), "per_season_game_type": per_group}


# --- outcome-free tables ------------------------------------------------------------------------

# Evidence columns only. The retrospective fouler/drawer agreement holds by construction (the foul is
# evidence the retrospective lineup is built from), so it stays in the B1 receipt as a consistency check.
AUDIT_EVIDENCE = (
    "prefix_fouler_in_def_lineup_rate", "prefix_drawer_in_off_lineup_rate",
    "prefix_fouler_in_def_lineup_or_subbed_in_rate", "prefix_drawer_in_off_lineup_or_subbed_in_rate",
    "prefix_window_sides_checked", "prefix_window_check_agreement_rate", "prefix_window_side_consistent_rate",
    "prefix_window_members_confirmed_rate", "retro_def_lineup_known_rate", "retro_off_lineup_known_rate")
LINEUP_AUDIT_COLUMNS = (
    "season", "game_type", "games", "possessions",
    "prefix_def_lineup_known_rate", "prefix_off_lineup_known_rate", "prefix_both_lineups_known_rate",
    *AUDIT_EVIDENCE)
# Rates whose denominator is a foul count (counted defensive fouls with a known prefix lineup and a recorded
# fouler or drawer), with the known-lineup rate of the side they condition on. Stage 3 review LL-1 (2026-12-11): at
# 6 decimals, a playoff row's rate identified its denominator by integer search, i.e. the known-lineup foul count
# of a protected season's playoffs. For 2022-23 to 2025-26 they are published at PROTECTED_AUDIT_DECIMALS, where
# hundreds of integer denominators fit every row (tests/v2/test_foul_stage2.py checks the committed table).
AUDIT_FOUL_DENOMINATOR = {"prefix_fouler_in_def_lineup_rate": "prefix_def_lineup_known_rate",
                          "prefix_fouler_in_def_lineup_or_subbed_in_rate": "prefix_def_lineup_known_rate",
                          "prefix_drawer_in_off_lineup_rate": "prefix_off_lineup_known_rate",
                          "prefix_drawer_in_off_lineup_or_subbed_in_rate": "prefix_off_lineup_known_rate"}
PROTECTED_AUDIT_DECIMALS = 3
# foul-predictor-v1.1: the prospective season's receipt rates are coarsened the same way (protected until phase 3).
PROTECTED_AUDIT_SEASONS = (*foul_archives.PROTECTED_PHASE1, foul_guard.PROSPECTIVE_SEASON)


def lineup_audit_table(state_receipt: dict) -> pd.DataFrame:
    """Lineup coverage and agreement rates plus game/possession counts (never foul counts)."""
    coverage = {(c["season"], c["game_type"]): c for c in state_receipt["coverage"]}
    audit = {(a["season"], a["game_type"]): a for a in state_receipt["lineup_audit"]}
    if set(coverage) != set(audit):
        raise Stage2Error("B1 coverage and lineup audit cover different season x game type cells")
    rows = []
    for key in sorted(coverage):
        c, a = coverage[key], audit[key]
        evidence = {k: a[k] for k in AUDIT_EVIDENCE}
        if key[0] in PROTECTED_AUDIT_SEASONS:  # foul-count denominators: coarse precision (LL-1)
            evidence.update({k: None if evidence[k] is None else round(float(evidence[k]), PROTECTED_AUDIT_DECIMALS)
                             for k in AUDIT_FOUL_DENOMINATOR})
        rows.append({"season": key[0], "game_type": key[1], "games": c["games"], "possessions": c["possessions"],
                     "prefix_def_lineup_known_rate": c["def_lineup_known_rate"],
                     "prefix_off_lineup_known_rate": c["off_lineup_known_rate"],
                     "prefix_both_lineups_known_rate": c["lineup_known_rate"],
                     **evidence})
    return pd.DataFrame(rows, columns=list(LINEUP_AUDIT_COLUMNS))


def coverage_table(features_receipt: dict) -> pd.DataFrame:
    """Long table: feature, group, season, game_type, rows, non_missing_share (no outcome-based column)."""
    group_of = {c: g for g, cols in foul_features.FEATURE_GROUPS.items() for c in cols}
    rows = []
    for cell, entry in sorted(features_receipt["coverage"].items()):
        season, game_type = cell.split("/")
        hidden = set(entry["non_missing_share"]) - set(foul_features.coverage_columns(season))
        if hidden:
            raise Stage2Error(f"coverage reports outcome-dependent missingness for {season}: {sorted(hidden)}")
        for feature, share in entry["non_missing_share"].items():
            rows.append({"feature": feature, "group": group_of[feature], "season": season, "game_type": game_type,
                         "rows": entry["rows"], "non_missing_share": share})
    return pd.DataFrame(rows, columns=["feature", "group", "season", "game_type", "rows", "non_missing_share"])


def _write_new(path: Path, text: str) -> None:
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def report(cohort: Path, state: Path, features: Path, sequences: Path, crowd: Path, output: Path) -> dict:
    """Alignment, lineup audit and coverage tables, written to a new directory ``output``."""
    output = Path(output)
    if output.exists():
        raise FileExistsError("output already exists; choose a new directory")
    state_receipt, features_receipt = _receipt(state), _receipt(features)
    for name, sha in features_receipt["inputs"]["state_dir_files_sha256"].items():
        if _sha(Path(state) / name) != sha:
            raise Stage2Error(f"features were built from a different {name}")
    store = foul_sequences.SequenceStore.load_index(sequences, verify=True)
    sequence_receipt = _receipt(sequences)
    if sequence_receipt["inputs"]["rows_selected_file_sha256"] != _receipt(cohort)["rows_selected_file_sha256"]:
        raise Stage2Error("sequence store was built from a different cohort")
    crowd_report = json.loads((Path(crowd) / "crowd_report.json").read_text(encoding="utf-8"))
    crowd_table = foul_crowd.CROWD_TABLE
    if foul_lock.locked_manifest_sha256(crowd, crowd_table) != crowd_report["outputs"][crowd_table]["manifest_sha256"]:
        raise Stage2Error("the crowd table differs from its report")
    crowd_ids = foul_lock.locked_keys(crowd, crowd_table, ("game_id",))["game_id"].astype(str)
    if crowd_ids.duplicated().any() or len(crowd_ids) != crowd_report["inputs"]["metadata_rows"] or not set(
            included_games(cohort)["game_id"].astype(str)) <= set(crowd_ids):
        raise Stage2Error("the crowd table does not hold exactly one row per metadata game")
    if crowd_report["inputs"]["metadata_sha256"] != _receipt(cohort)["metadata_sha256"]:
        raise Stage2Error("crowd table was built from different metadata than the cohort")
    table = foul_features.FEATURE_TABLE
    if foul_lock.locked_manifest_sha256(features, table) != features_receipt["features_manifest_sha256"]:
        raise Stage2Error("the feature table differs from its receipt")
    feature_keys = foul_lock.locked_keys(features, table, (*KEYS, *GROUP))  # every file sha256-checked
    index = store.index
    sequence_keys = pd.DataFrame({"game_id": index["game_id"].astype(str),
                                  "possession_number": index["possession_number"].astype(np.int64),
                                  "season": index["season"].astype(str), "game_type": index["game_type"].astype(str)})
    alignment = check_alignment(selected_keys(cohort), included_games(cohort), feature_keys,
                                foul_lock.target_keys(features, keys=(*KEYS, *GROUP)), sequence_keys)
    alignment["inputs"] = {
        "cohort_receipt_sha256": _sha(Path(cohort) / "receipt.json"),
        "state_receipt_sha256": _sha(Path(state) / "receipt.json"),
        "features_receipt_sha256": _sha(Path(features) / "receipt.json"),
        "features_manifest_sha256": foul_lock.locked_manifest_sha256(features, table),
        "features_targets_manifest_sha256": _sha(Path(features) / "targets" / "manifest.json"),
        "sequences_receipt_sha256": _sha(Path(sequences) / "receipt.json"),
        "crowd_report_sha256": _sha(Path(crowd) / "crowd_report.json")}
    alignment["schema"] = SCHEMA
    output.mkdir(parents=True, exist_ok=False)
    audit, coverage = lineup_audit_table(state_receipt), coverage_table(features_receipt)
    _write_new(output / "lineup_audit.csv", audit.to_csv(index=False, lineterminator="\n"))
    _write_new(output / "feature_coverage.csv", coverage.to_csv(index=False, lineterminator="\n"))
    _write_new(output / "alignment.json", json.dumps(alignment, indent=2, sort_keys=True) + "\n")
    return {"alignment": alignment, "lineup_audit": audit, "coverage": coverage}


# --- development-season sanity fit --------------------------------------------------------------

def split_games(games, share: float = VALIDATION_GAME_SHARE, seed: int = SPLIT_SEED) -> tuple[set, set]:
    """Whole-game split of the training games: (fit games, early-stopping games)."""
    ordered = sorted(set(map(str, games)))
    if len(ordered) < 2:
        raise Stage2Error("need at least two training games for a game-level split")
    count = max(1, int(round(share * len(ordered))))
    held = set(np.random.default_rng(seed).choice(ordered, size=count, replace=False).tolist())
    return set(ordered) - held, held


def _metrics(y, p, base_rate):
    from sklearn.metrics import average_precision_score, roc_auc_score

    y = np.asarray(y, dtype=float)
    p, _ = plan_stage5.clip(p)
    loss = -(y * np.log(p) + (1 - y) * np.log(1 - p))
    base = -(y * np.log(base_rate) + (1 - y) * np.log(1 - base_rate))
    brier, brier_base = np.mean((p - y) ** 2), np.mean((base_rate - y) ** 2)
    return {"rows": int(len(y)), "log_loss": float(loss.mean()), "mcfadden": float(1 - loss.mean() / base.mean()),
            "roc_auc": float(roc_auc_score(y, p)), "pr_auc": float(average_precision_score(y, p)),
            "brier_skill": float(1 - brier / brier_base),
            "calibration_slope": plan_stage5.calibration_slope(y, p)[1]}


def _paired_bootstrap(games, loss_a, loss_b, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED):
    """Whole-game percentile interval of the mean per-possession log-loss difference (b - a)."""
    frame = pd.DataFrame({"game": games, "d": loss_b - loss_a})
    sums = frame.groupby("game")["d"].agg(["sum", "size"])
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(sums), size=(resamples, len(sums)))
    stats = sums["sum"].to_numpy()[draws].sum(axis=1) / sums["size"].to_numpy()[draws].sum(axis=1)
    return {"mean": float(frame["d"].mean()), "ci95": [float(np.quantile(stats, 0.025)),
                                                       float(np.quantile(stats, 0.975))],
            "resamples": resamples, "games": int(len(sums))}


def _per_row_loss(y, p):
    p, _ = plan_stage5.clip(p)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def _context_design(frame: pd.DataFrame) -> np.ndarray:
    numeric = frame.loc[:, list(plan_stage5.NUMERIC)].to_numpy(dtype=float)
    teams = frame.loc[:, list(plan_stage5.CATEGORICAL)].astype("float64").fillna(-1.0).to_numpy()
    index = np.arange(len(frame))
    return plan_stage5._design(numeric, teams, np.zeros(len(frame)), index, with_history=False)


def dev_sanity(features: Path, output: Path, *, params: dict | None = None) -> dict:
    """Fit the Stage 0 trees and the Stage 5 context logistic on 2020-21 RS; score 2021-22 RS."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    output = Path(output)
    if output.exists():
        raise FileExistsError("output already exists; choose a new directory")
    receipt = _receipt(features)
    table = foul_features.FEATURE_TABLE
    if foul_lock.locked_manifest_sha256(features, table) != receipt["features_manifest_sha256"]:
        raise Stage2Error("the feature table differs from its receipt")
    purpose = "stage 2 development-season sanity fit"
    frame = foul_lock.load_locked_frame(features, table, list(DEV_SEASONS), purpose=purpose)
    access = frame.attrs.get("foul_lock")
    frame = frame[frame["season"].isin(DEV_SEASONS) & (frame["game_type"] == "regular_season")]
    foul_lock.summarize_guard(sorted(set(frame["season"])))
    targets = foul_lock.load_targets(features, list(DEV_SEASONS), purpose=purpose)
    data = frame.merge(targets[[*KEYS, "y_any"]], on=list(KEYS), how="left", validate="1:1")
    if data["y_any"].isna().any():
        raise Stage2Error("development rows without a target")
    train = data[(data["season"] == TRAIN[0]) & (data["game_type"] == TRAIN[1])]
    test = data[(data["season"] == EVALUATE[0]) & (data["game_type"] == EVALUATE[1])]
    # scikit-learn 1.9 cannot bin a column with no observed value (e.g. playoff_game_number on regular-season
    # rows); such a column carries no information for this fit, so it is dropped and recorded.
    all_missing = [c for c in foul_features.MAIN_TREE_FEATURES if train[c].isna().all()]
    features_used = [c for c in foul_features.MAIN_TREE_FEATURES if c not in all_missing]
    foul_guard.assert_no_forbidden_predictors(features_used)  # no target, crew-status or call-derived crew column
    fit_games, stop_games = split_games(train["game_id"])
    fit_rows, stop_rows = train[train["game_id"].isin(fit_games)], train[train["game_id"].isin(stop_games)]
    hgb = HistGradientBoostingClassifier(**(params or HGB_PARAMS), categorical_features="from_dtype")
    hgb.fit(fit_rows[features_used], fit_rows["y_any"].astype(int),
            X_val=stop_rows[features_used], y_val=stop_rows["y_any"].astype(int))
    y_train, y_test = train["y_any"].to_numpy(float), test["y_any"].to_numpy(float)
    base_rate = float(y_train.mean())
    p_trees = hgb.predict_proba(test[features_used])[:, 1]
    reference = plan_stage5._fit_one("context_a", _context_design(train), y_train.astype(int), REFERENCE_C)
    p_reference = reference.predict_proba(_context_design(test))[:, 1]
    endgame = ((test["period"] >= 4) & (test["clock"] <= ENDGAME_SECONDS)).to_numpy()
    results = {"trees_main": _metrics(y_test, p_trees, base_rate),
               "stage5_context_logistic": _metrics(y_test, p_reference, base_rate)}
    subsets = {}
    for name, mask in (("endgame", endgame), ("other", ~endgame)):
        subsets[name] = {"trees_main": _metrics(y_test[mask], p_trees[mask], base_rate),
                         "stage5_context_logistic": _metrics(y_test[mask], p_reference[mask], base_rate)}
    paired = _paired_bootstrap(test["game_id"].to_numpy(), _per_row_loss(y_test, p_reference),
                               _per_row_loss(y_test, p_trees))
    out = {
        "schema": SANITY_SCHEMA, "ok": True,
        "label": "PIPELINE SANITY CHECK ON DEVELOPMENT SEASONS ONLY; NOT EVIDENCE",
        "train": {"season": TRAIN[0], "game_type": TRAIN[1], "rows": int(len(train)),
                  "games": int(train["game_id"].nunique()), "fit_games": len(fit_games),
                  "early_stopping_games": len(stop_games), "base_rate": base_rate},
        "evaluate": {"season": EVALUATE[0], "game_type": EVALUATE[1], "rows": int(len(test)),
                     "games": int(test["game_id"].nunique()), "endgame_rows": int(endgame.sum())},
        "features": features_used, "feature_count": len(features_used),
        "features_dropped_all_missing_in_training": all_missing,
        "hgb_params": params or HGB_PARAMS, "hgb_iterations": int(hgb.n_iter_),
        "early_stopping": "validation on whole held-out training games (X_val/y_val), not a random row split",
        "reference": {"model": "plan_stage5 context logistic", "C": REFERENCE_C, "numeric": list(plan_stage5.NUMERIC),
                      "categorical": list(plan_stage5.CATEGORICAL)},
        "metrics": results, "subsets": subsets,
        "paired_log_loss_trees_minus_reference": paired,
        "stage0_for_comparison": STAGE0,
        "inputs": {"features_receipt_sha256": _sha(Path(features) / "receipt.json"),
                   "features_access": access, "targets_access": targets.attrs.get("foul_lock")},
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                        "sklearn": __import__("sklearn").__version__},
    }
    output.mkdir(parents=True, exist_ok=False)
    _write_new(output / "result.json", json.dumps(out, indent=2, sort_keys=True) + "\n")
    return out


# --- data dictionary ----------------------------------------------------------------------------

DICTIONARY_START = "<!-- data-dictionary:start (generated by `python -m whistle_research.foul_stage2 dictionary`) -->"
DICTIONARY_END = "<!-- data-dictionary:end -->"


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_dictionary(entries=None) -> str:
    """Markdown data dictionary (``foul_features.data_dictionary()``), one table per group."""
    entries = foul_features.data_dictionary() if entries is None else entries
    groups: dict[str, list] = {}
    for entry in entries:
        groups.setdefault(entry["group"], []).append(entry)
    lines = [DICTIONARY_START, ""]
    for group, rows in groups.items():
        role = ("keys (never predictors)" if group == "key"
                else "main tree model" if group in foul_features.MAIN_GROUPS else "not in the main tree model")
        lines += [f"#### `{group}`: {role}", "",
                  "| Column | Type | Definition | Availability | Missing rule |", "|---|---|---|---|---|"]
        lines += [f"| `{e['column']}` | {e['dtype']} | {_cell(e['definition'])} | {_cell(e['availability'])} | "
                  f"{_cell(e['missing_rule'])} |" for e in rows]
        lines.append("")
    lines.append(DICTIONARY_END)
    return "\n".join(lines) + "\n"


# --- CLI ----------------------------------------------------------------------------------------

def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    rep = commands.add_parser("report", help="alignment, lineup audit and coverage tables")
    for name in ("cohort", "state", "features", "sequences", "crowd", "output"):
        rep.add_argument(f"--{name}", type=Path, required=True)
    dev = commands.add_parser("dev-sanity", help="development-season sanity fit (2020-21 -> 2021-22)")
    dev.add_argument("--features", type=Path, required=True)
    dev.add_argument("--output", type=Path, required=True)
    commands.add_parser("dictionary", help="print the Markdown data dictionary for docs/FOUL_FEATURES.md")
    args = parser.parse_args(argv)
    if args.command == "dictionary":
        print(render_dictionary(), end="")
        return 0
    if args.command == "report":
        out = report(args.cohort, args.state, args.features, args.sequences, args.crowd, args.output)
        print(json.dumps({k: v for k, v in out["alignment"].items() if k != "inputs"}, indent=2, sort_keys=True))
        return 0
    out = dev_sanity(args.features, args.output)
    # Development seasons only (2020-21, 2021-22): free to explore under phase 1.
    print(json.dumps({"label": out["label"], "hgb_iterations": out["hgb_iterations"], "metrics": out["metrics"],
                      "paired": out["paired_log_loss_trees_minus_reference"], "train": out["train"],
                      "evaluate": out["evaluate"]}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
