"""POST HOC, NOT PRE-REGISTERED: two completions of analysis O (2025-26 playoffs alone) written after the Stage 5
outcomes were seen (2026-12-14).

Spec section 10O asks for "the primary and secondary metrics" of the final main model and the reference on the
2025-26 playoff games alone. The frozen runner's ``step_playoffs_alone`` stored the bar-rule values, the paired
delta AUC, both models' overall metrics and the main model's end-game/other calibration report, but not two items
that section 9 lists for every metric set:

1. the paired DeLong test of the AUCs (a sensitivity check only: it treats possessions as independent);
2. the end-game vs other breakdown for the reference and for the paired difference (bar-rule values: delta mean
   log loss with its interval, both skills; paired delta AUC; both models' section-9 metrics).

This script computes them exactly as the frozen ``foul_runner.step_secondary_metrics`` computes them for a full
season, by calling the frozen ``foul_eval`` functions on the stored Stage 5 predictions and the targets read through
``foul_lock.load_targets`` under ``foul_guard.install()``. Nothing frozen is modified, no model is refit and nothing
is rescored. The bootstrap streams of the end-game/other parts are a post hoc choice: the section-9 subset streams
``[SEED, 2, 1000 + j]`` (``foul_eval.subset_stream(2, name)``), as the full-season breakdown uses, applied to the
end-game and other rows of the 31 playoff games.

Before computing anything new it reproduces the stored 2025-26 ``secondary_metrics/result.json`` and
``analysis_O/result.json`` from the same inputs and functions, and refuses (exit 1) unless every stored number is
reproduced exactly; inputs must match the sha256 values the committed scoring ledger records.

The results are descriptive and are not a bar test. They are not part of the pre-registered analysis, cannot
change the decision, and carry the 2025-26 playoff coverage note (31 of the 60 archived of 85 games).

``foul_lock`` lifts the lock on 2025-26 only when ``foul_freeze.verify()`` passes in the checkout the package is
imported from, so import ``src/`` from the checkout that holds the bound inputs (its gitignored ``output/`` and the
sha256-only model files), e.g. from that checkout's root:
    PYTHONPATH=src .venv/bin/python research/foul_predictors_2026_12_11/stage5/posthoc_O.py
From another worktree, keep PYTHONPATH on that checkout's src/ and pass --data-root <that checkout>.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SEASON = "2025-26"
STUDY = Path("research/foul_predictors_2026_12_11")
LEDGER = STUDY / "results/scoring_ledger.json"
MANIFEST = STUDY / "freeze/freeze_manifest.json"
THRESHOLD = STUDY / "models/threshold.json"
STAGE5 = Path("output/foul-study/stage5") / SEASON
FEATURES_DIR = Path("output/foul-study/stage2/features_v5")
TRAINING = ("2020-21", "2021-22", "2022-23", "2023-24")
KEYS = ["game_id", "possession_number"]
LABEL = ("post hoc, NOT pre-registered: computed 2026-12-14 after the Stage 5 outcomes were seen; descriptive only; "
         "not a bar test; no bearing on the decision")
TOLERANCE = 0.0  # stored numbers must be reproduced exactly


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def differences(stored, computed, path: str = "") -> tuple[float, list[str]]:
    """Max absolute numeric difference and every structural or non-numeric mismatch."""
    if isinstance(stored, dict) and isinstance(computed, dict):
        worst, bad = 0.0, []
        for key in sorted(set(stored) | set(computed)):
            if key not in stored or key not in computed:
                bad.append(f"{path}.{key} (missing on one side)")
                continue
            w, b = differences(stored[key], computed[key], f"{path}.{key}")
            worst, bad = max(worst, w), bad + b
        return worst, bad
    if isinstance(stored, list) and isinstance(computed, (list, tuple)):
        if len(stored) != len(computed):
            return 0.0, [f"{path} (length {len(stored)} != {len(computed)})"]
        worst, bad = 0.0, []
        for i, (a, b) in enumerate(zip(stored, computed)):
            w, m = differences(a, b, f"{path}[{i}]")
            worst, bad = max(worst, w), bad + m
        return worst, bad
    if isinstance(stored, bool) or isinstance(computed, bool):
        return 0.0, [] if bool(stored) == bool(computed) and type(stored) is type(computed) else [f"{path} (bool)"]
    if isinstance(stored, (int, float)) and isinstance(computed, (int, float)):
        if math.isnan(stored) and math.isnan(computed):
            return 0.0, []
        return abs(float(stored) - float(computed)), []
    return 0.0, [] if stored == computed else [f"{path} ({stored!r} != {computed!r})"]


def jsonable(value):
    """The runner's JSON round trip (numpy scalars and tuples become plain JSON values)."""
    return json.loads(json.dumps(value, default=lambda o: o.item() if hasattr(o, "item") else list(o)))


def main(argv=None) -> int:
    from whistle_research import foul_guard

    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-root", type=Path, default=ROOT,
                        help="checkout whose output/ holds the Stage 5 outputs and Stage 2 tables (default: this one)")
    parser.add_argument("--output", type=Path, default=HERE / "posthoc_O.json",
                        help="new file to write; an existing file (such as the committed record) is never overwritten")
    args = parser.parse_args(argv)
    # Refuse before the study imports and any locked read: the committed posthoc_O.json is a record, and a rerun must
    # not replace it.
    if args.output.exists():
        raise SystemExit(f"{args.output} exists; refusing to overwrite a record (give a new --output path)")

    from whistle_research import foul_analysis, foul_eval, foul_lock

    import numpy as np
    import pandas as pd

    data = args.data_root.resolve()

    # --- inputs, each checked against the committed ledger / freeze manifest ------------------------------------
    ledger = json.loads((ROOT / LEDGER).read_text(encoding="utf-8"))
    completed = [e for e in ledger["entries"] if e["event"] == "scoring_completed" and e["season"] == SEASON]
    if len(completed) != 1 or completed[0]["status"] != "completed":
        raise SystemExit(f"expected exactly one completed {SEASON} ledger entry")
    pinned = completed[0]["output_files"]
    inputs = {}
    for rel in ("predictions.pkl", "primary/result.json", "secondary_metrics/result.json", "analysis_O/result.json"):
        digest = sha256_file(data / STAGE5 / rel)
        if digest != pinned[rel]:
            raise SystemExit(f"{STAGE5 / rel} does not match the ledger sha256")
        inputs[str(STAGE5 / rel)] = digest
    manifest = json.loads((ROOT / MANIFEST).read_text(encoding="utf-8"))
    features_manifest = "locked/features/manifest.json"
    digest = sha256_file(data / FEATURES_DIR / features_manifest)
    if digest != manifest["features"]["files"][features_manifest]["sha256"]:
        raise SystemExit("the locked features manifest does not match the freeze manifest")
    inputs[str(FEATURES_DIR / features_manifest)] = digest
    threshold_record = json.loads((ROOT / THRESHOLD).read_text(encoding="utf-8"))
    inputs[str(THRESHOLD)] = sha256_file(ROOT / THRESHOLD)
    threshold = float(threshold_record["threshold"])

    stored_primary = json.loads((data / STAGE5 / "primary/result.json").read_text(encoding="utf-8"))
    stored_secondary = json.loads((data / STAGE5 / "secondary_metrics/result.json").read_text(encoding="utf-8"))
    stored_o = json.loads((data / STAGE5 / "analysis_O/result.json").read_text(encoding="utf-8"))
    if threshold != stored_secondary["threshold"]:
        raise SystemExit("the frozen threshold differs from the stored one")

    # --- rows: features order (sorted by keys), predictions and targets aligned 1:1 ---------------------------------
    purpose = "stage5 posthoc_O (post hoc, not pre-registered): analysis O DeLong and end-game/other completions"
    features = foul_lock.load_locked_frame(data / FEATURES_DIR, "features", [SEASON], purpose)
    features = features[features["season"].astype(str) == SEASON].copy()
    features["game_id"] = features["game_id"].astype(str)
    features["possession_number"] = features["possession_number"].astype("int64")
    features = features.sort_values(KEYS, kind="mergesort").reset_index(drop=True)
    if features.duplicated(KEYS).any():
        raise SystemExit("duplicate feature keys")
    predictions = pd.read_pickle(data / STAGE5 / "predictions.pkl")[[*KEYS, "p_main", "p_reference"]]
    predictions["game_id"] = predictions["game_id"].astype(str)
    # One read for the season and the training seasons, as the runner's load_outcomes does.
    everything = foul_lock.load_targets(data / FEATURES_DIR, [SEASON, *TRAINING], purpose)
    labels = everything["season"].astype(str)
    targets = everything[(labels == SEASON).to_numpy()][[*KEYS, "game_type", "y_any"]].copy()
    training = everything[labels.isin(TRAINING).to_numpy()].reset_index(drop=True)
    targets["game_id"] = targets["game_id"].astype(str)
    targets["possession_number"] = targets["possession_number"].astype("int64")
    rows = (features[[*KEYS, "period", "clock", "game_type"]]
            .merge(predictions, on=KEYS, how="left", validate="1:1")
            .merge(targets.rename(columns={"game_type": "target_game_type"}), on=KEYS, how="left", validate="1:1"))
    if len(rows) != len(predictions) or len(rows) != len(targets) or rows[["p_main", "p_reference", "y_any"]].isna().any().any():
        raise SystemExit("features, predictions and targets do not pair 1:1")
    if not (rows["game_type"].astype(str) == rows["target_game_type"].astype(str)).all():
        raise SystemExit("game_type differs between the feature and target tables")
    base = float(training["y_any"].astype(float).mean())  # the runner's formula (load_outcomes)
    if len(training) != stored_primary["base_rate"]["rows"] or base != stored_primary["base_rate"]["rates"]["y_any"]:
        raise SystemExit("the pooled training base rate differs from the stored one")

    y = rows["y_any"].to_numpy(dtype=float)
    games = rows["game_id"].to_numpy()
    p_main, p_ref = rows["p_main"].to_numpy(dtype=float), rows["p_reference"].to_numpy(dtype=float)
    k = foul_eval.season_key(SEASON)

    def breakdown(y_, p_m, p_r, g_, period, clock) -> dict:
        """``foul_runner.step_secondary_metrics``'s end-game/other block, verbatim in logic."""
        late = foul_eval.endgame_mask(period, clock)
        out = {}
        for name, mask in (("endgame", late), ("other", ~late)):
            if mask.sum() == 0 or y_[mask].min() == y_[mask].max() or len(set(g_[mask])) < 2:
                out[name] = {"available": False, "rows": int(mask.sum())}
                continue
            sub = foul_eval.GameBootstrap(g_[mask], foul_eval.subset_stream(k, name))
            out[name] = {"available": True,
                         "bar_rule_values": foul_eval.bar_test(y_[mask], p_m[mask], p_r[mask], g_[mask], base,
                                                               sub.season_index, plan=sub),
                         "paired_auc": foul_eval.paired_auc_bootstrap(y_[mask], p_m[mask], p_r[mask], g_[mask],
                                                                      sub.season_index, plan=sub),
                         "model": foul_eval.secondary_metrics(y_[mask], p_m[mask], base, threshold=threshold),
                         "reference": foul_eval.secondary_metrics(y_[mask], p_r[mask], base, threshold=threshold)}
        return out

    # --- self-check 1: the stored full-season secondary metrics -------------------------------------------------------
    plan = foul_eval.GameBootstrap(games, foul_eval.primary_stream(SEASON))
    full = {"season": SEASON, "threshold": threshold, "coverage_note": stored_secondary["coverage_note"],
            "paired_auc": foul_eval.paired_auc_bootstrap(y, p_main, p_ref, games, k, plan=plan),
            "delong_sensitivity": foul_eval.delong_test(y, p_main, p_ref),
            "model": foul_eval.secondary_metrics(y, p_main, base, threshold=threshold),
            "reference": foul_eval.secondary_metrics(y, p_ref, base, threshold=threshold),
            **breakdown(y, p_main, p_ref, games, rows["period"], rows["clock"])}
    full_diff, full_bad = differences(stored_secondary, jsonable(full))

    # --- self-check 2: the stored analysis O ------------------------------------------------------------------------
    playoff = (rows["game_type"].astype(str) == "playoffs").to_numpy()
    po = rows[playoff].reset_index(drop=True)
    y_o, g_o = y[playoff], games[playoff]
    pm_o, pr_o = p_main[playoff], p_ref[playoff]
    stream = foul_eval.subset_stream(k, "playoffs")
    plan_o = foul_eval.GameBootstrap(g_o, stream)
    o_result = {"note": stored_o["note"], "coverage_note": stored_o["coverage_note"],
                "games": int(len(set(g_o))), "rows": int(playoff.sum()),
                "bar_rule_values": foul_eval.bar_test(y_o, pm_o, pr_o, g_o, base, stream, plan=plan_o),
                "paired_auc": foul_eval.paired_auc_bootstrap(y_o, pm_o, pr_o, g_o, stream, plan=plan_o),
                "model": foul_eval.secondary_metrics(y_o, pm_o, base, threshold=threshold),
                "reference": foul_eval.secondary_metrics(y_o, pr_o, base, threshold=threshold),
                "calibration": foul_analysis.calibration_report(SEASON, y_o, pm_o, base, po["period"], po["clock"],
                                                                threshold=threshold)}
    o_diff, o_bad = differences(stored_o, jsonable(o_result))
    reproduced = {"secondary_metrics/result.json": {"max_abs_diff": full_diff, "mismatches": full_bad},
                  "analysis_O/result.json": {"max_abs_diff": o_diff, "mismatches": o_bad}}
    if full_bad or o_bad or full_diff > TOLERANCE or o_diff > TOLERANCE:
        print(json.dumps(reproduced, indent=1))
        raise SystemExit("the stored Stage 5 results were not reproduced exactly; refusing to add post hoc numbers")

    # --- the post hoc completions on the playoff rows -------------------------------------------------------------
    parts = breakdown(y_o, pm_o, pr_o, g_o, po["period"], po["clock"])
    for name, part in parts.items():
        if part.get("available") and part["model"]["rows"] != o_result["calibration"][name]["rows"]:
            raise SystemExit(f"the {name} rows differ from analysis O's calibration report")
    result = {
        "label": LABEL,
        "analysis": "O (2025-26 playoffs alone): the section-9 items analysis O did not store",
        "season": SEASON, "games": int(len(set(g_o))), "rows": int(playoff.sum()),
        "coverage_note": stored_o["coverage_note"],
        "definitions": {
            "delong_sensitivity": "foul_eval.delong_test(y, p_main, p_reference) on the playoff rows, as "
                                  "foul_runner.step_secondary_metrics computes it for a full season (sensitivity "
                                  "only: possessions treated as independent)",
            "endgame_other": "foul_runner.step_secondary_metrics's end-game/other block on the playoff rows: "
                             "foul_eval.endgame_mask(period, clock) (period >= 4 and clock <= 180 s); bar_test, "
                             "paired_auc_bootstrap and secondary_metrics (threshold from the frozen threshold.json) "
                             "per part",
            "bootstrap_streams": "post hoc choice: foul_eval.subset_stream(2, 'endgame') = [SEED, 2, 1000] and "
                                 "subset_stream(2, 'other') = [SEED, 2, 1001], the section-9 subset streams, drawn "
                                 "over the playoff games of each part (2,000 whole-game resamples)",
            "bar_rule_flags": "the statistical/practical flags inside bar_rule_values are bar_test's output; they "
                              "are descriptive only here (a subset is never a bar test)",
            "base_rate": "pooled 2020-21 to 2023-24 y_any rate (equal to the stored primary base rate)"},
        "delong_sensitivity": jsonable(foul_eval.delong_test(y_o, pm_o, pr_o)),
        "endgame": jsonable(parts["endgame"]),
        "other": jsonable(parts["other"]),
        "self_check": {"rule": "the stored files were recomputed from the same inputs and functions first; "
                               "every number had to match exactly", "reproduced": reproduced},
        "inputs_sha256": inputs,
        "locked_reads": [{k2: r.get(k2) for k2 in ("table", "purpose", "seasons", "files_sha256", "lock_evaluated",
                                                  "phase_in_force", "locked_seasons")}
                         for r in foul_lock.access_log()],
        "environment": {"python": sys.version.split()[0], "numpy": np.__version__, "pandas": pd.__version__,
                        "scipy": __import__("scipy").__version__, "sklearn": __import__("sklearn").__version__},
        "script": str(Path(__file__).resolve().relative_to(ROOT)),
    }
    with args.output.open("x", encoding="utf-8") as handle:  # "x": fail rather than overwrite
        handle.write(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(json.dumps({"written": args.output.name, "self_check": reproduced,
                      "delong": result["delong_sensitivity"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
