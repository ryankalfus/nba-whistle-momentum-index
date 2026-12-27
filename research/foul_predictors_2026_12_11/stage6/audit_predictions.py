"""Read-only arithmetic audit of foul-predictor-v1.1. Never invokes a predictor or the scoring runner.

Run from the repository root with the original operator files. See the Stage 6 README.
"""
from __future__ import annotations

import hashlib
import io
import json

import numpy as np
import pandas as pd
from scipy.special import logit
from sklearn.metrics import average_precision_score, roc_auc_score
from statsmodels.stats.multitest import multipletests

from research.foul_predictors_2026_12_11.stage6 import ingest_results as ingest
from whistle_research import foul_freeze, foul_guard, foul_lock, foul_spec

ROOT = ingest.REPO
STUDY = ingest.HERE.parent
OUTPUT = ROOT / "output/foul-study"
SOURCES = ROOT / "research/foul_sources_2026_12_11"
KEY = ["game_id", "possession_number"]
PURPOSE = "Read-only paper audit of archived predictions, folds and within-game history"
PREVIEW_SHA = "9cd9cbc06a950ce4e5aa553723160947da65657b2764825a0127bc4fa9ec468d"
COHORT_SHA = "d4473ee2602d72caa3df8b1792b5cc5916fdf1ffbd1ff07da1d62e6844e29aa0"


def checked(path, digest):
    """Check the bytes actually consumed, including before deserializing any predictions."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"hash mismatch for {path.name}")
    return data


def require(condition, message):
    if not condition:
        raise ValueError(message)


def close(actual, expected, label):
    np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-12, equal_nan=False, err_msg=label)


def inventory(found, expected, label):
    keys = list(found)
    require(len(keys) == len(expected) and set(keys) == set(expected), f"{label} missing, extra or duplicate entry")


def check_season_inventory(results):
    family = results["analysis_F"]
    for block in ("models", "vs_reference"):
        inventory(family[block], ingest.FAMILY_IDS.values(), f"F {block}")
    inventory(family["pairs"], ingest.PAIRED.values(), "F pairs")
    inventory((r["target"] for r in results["analysis_H"]["table"]), {"y_shooting", "y_nonshooting"}, "H")
    grid = {(f, i) for f in foul_spec.LC_FRACTIONS for i in range(foul_spec.LC_SEEDS)}
    inventory(((r["fraction"], r["seed"]) for r in results["analysis_M"]["points"]), grid, "M")


def check_dates(targets, metadata):
    require(metadata.game_id.notna().all() and metadata.game_id.is_unique, "invalid metadata game id")
    dates = metadata.set_index("game_id").date
    expected = targets.game_id.map(dates)
    require(expected.notna().all() and targets.date.astype(str).eq(expected).all(), "wrong game date")


def clipped(p):
    require(np.isfinite(p).all() and ((p >= 0) & (p <= 1)).all(), "invalid probability")
    return np.clip(p, 1e-6, 1 - 1e-6)


def align(rows, other):
    """Reject deleted, duplicated, extra or relabelled possessions before any comparison."""
    for frame in (rows, other):
        require(not frame[KEY].isna().any().any(), "missing possession key")
    extra = [c for c in ("season", "game_type", "date") if c in other and c in rows]
    right = other.copy()
    for col in extra:
        right[col] = right[col].astype(str)
    joined = rows.merge(right, how="outer", on=KEY, validate="1:1", indicator=True, suffixes=("", "_other"))
    require(joined["_merge"].eq("both").all(), "unpaired possessions")
    for col in extra:
        require(joined[col].astype(str).eq(joined[col + "_other"]).all(), f"inconsistent {col}")
    return joined.drop(columns=["_merge", *(col + "_other" for col in extra)]).sort_values(KEY).reset_index(drop=True)


def check_history(frame):
    """Compare missingness too. A lag cannot carry over from the preceding game."""
    group = frame.groupby("game_id", sort=False)
    require(frame["possession_number"].eq(group.cumcount() + 1).all(), "non-contiguous possession numbers")
    for j in range(1, 11):
        lag = group["y_any"].shift(j)
        np.testing.assert_array_equal(frame[f"lag_{j}"].to_numpy(float), lag.to_numpy(float), err_msg=f"lag {j}")
    a, b = frame["lag_1"], frame["lag_2"]
    recent = np.select([(a == 1) | (b == 1), (a == 0) & (b == 0)], [1., 0.], default=np.nan)
    np.testing.assert_array_equal(frame["recent_foul"].to_numpy(float), recent, err_msg="recent foul")
    require(frame["endgame_window"].eq((frame["period"] >= 4) & (frame["clock"] <= 180)).all(),
            "endgame mask mismatch")


def threshold_check(frame, expected):
    ids = np.random.default_rng([20261211, 12]).permutation(sorted(frame.game_id.unique()))
    mapping = dict(zip(ids, np.arange(len(ids)) % 5, strict=True))
    require(frame.game_id.map(mapping).eq(frame.oof_fold).all(), "wrong whole-game fold")
    require(frame["main"].eq(frame["main@calibrated"]).all(), "unexpected recalibration")
    p = clipped(frame["main@calibrated"].to_numpy(float))
    # Sort high to low. A tied probability block must enter as a whole (p >= t).
    order = np.argsort(-p)
    y = frame.y_any.to_numpy(float)[order]
    ends = np.flatnonzero(np.r_[np.diff(p[order]) != 0, True])
    f1 = 2 * np.cumsum(y)[ends] / (ends + 1 + y.sum())
    best = np.flatnonzero(f1 == f1.max())[-1]
    require(p[order][ends[best]] == expected["threshold"], "wrong threshold")
    close(f1[best], expected["f1"], "training F1")


def paired(draws, codes, difference):
    """Percentile intervals of a possession-weighted mean using one shared whole-game draw matrix."""
    sums = np.bincount(codes, weights=difference)
    sizes = np.bincount(codes)
    d = sums[draws].sum(axis=1) / sizes[draws].sum(axis=1)
    p = min(1., 2 * (1 + min((d <= 0).sum(), (d >= 0).sum())) / (len(d) + 1))
    return difference.mean(), np.quantile(d, [.025, .975]), np.quantile(d, [.0025, .9975]), p


def loss(y, p):
    require(np.isin(y, (0, 1)).all(), "invalid target")
    p = clipped(p)
    return -np.where(y == 1, np.log(p), np.log1p(-p))


def tuning_check(frame, preview, rate):
    """Tables 11c and 11d use the earlier training rate and a separate game bootstrap stream."""
    source = preview["provenance"]
    expected = set(ingest.FAMILY_IDS.values()) - {"logistic_all"}
    expected.update({"reference", "main@calibrated", *(f"logistic:C={c:g}" for c in foul_spec.LOGISTIC_C_GRID)})
    inventory(preview["family_comparison"]["rows"], expected, "tuning families")
    inventory((r["group"] for r in preview["A_drop_group_refits"]["table"]), ingest.MAIN_GROUPS, "tuning A")
    for name, record in source["network_tuning"].items():
        path = ROOT / record["dir"] / "tuning_predictions.pkl"
        data = pd.read_pickle(io.BytesIO(checked(path, record["tuning_predictions_sha256"])))
        frame = align(frame, data[KEY + [name]])
    raw = checked(STUDY / "models/tuning_predictions.pkl", source["fit_all_previews"]["tuning_predictions_sha256"])
    drops = pd.read_pickle(io.BytesIO(raw))
    frame = align(frame, drops[KEY + [f"drop:{g}" for g in ingest.MAIN_GROUPS]])
    games, codes = np.unique(frame.game_id, return_inverse=True)
    draws = np.random.default_rng([20261211, 0, 9000]).integers(len(games), size=(2000, len(games)))
    y = frame.y_any.to_numpy(float)
    base = loss(y, rate).mean()
    close([rate, base, y.mean()], [preview["fold"][k] for k in (
        "base_rate_tuning_train", "base_log_loss_2023_24", "tune_eval_positive_rate")], "tuning base")
    ref = loss(y, frame.reference.to_numpy(float))
    for name, row in preview["family_comparison"]["rows"].items():
        prob = clipped(frame["main" if name == "main@calibrated" else name].to_numpy(float))
        losses = loss(y, prob)
        estimate, limits, _, _ = paired(draws, codes, losses - ref)
        close([losses.mean(), 1 - losses.mean() / base, roc_auc_score(y, prob),
               average_precision_score(y, prob), estimate, *limits],
              [row["log_loss"], row["mcfadden"], row["roc_auc"], row["pr_auc"],
               row["delta_log_loss_vs_reference"], *row["delta_interval_95"]], name)
    main = loss(y, frame["main@raw"].to_numpy(float))
    table = preview["A_drop_group_refits"]["table"]
    raw_p = []
    for row in table:
        delta = loss(y, frame["drop:" + row["group"]].to_numpy(float)) - main
        estimate, limits, wide, prob = paired(draws, codes, delta)
        close([estimate, *limits, *wide, prob], [row["mean_delta_log_loss"], *row["interval_95"],
                                               *row["interval_99_5"], row["p_value"]], row["group"])
        raw_p.append(prob)
    close(multipletests(raw_p, method="holm")[1], [r["p_holm"] for r in table], "tuning Holm")


def season_check(frame, k, results, train_rates, threshold):
    check_season_inventory(results)
    games, codes = np.unique(frame.game_id, return_inverse=True)
    draws = np.random.default_rng([20261211, k]).integers(len(games), size=(2000, len(games)))
    y = frame.y_any.to_numpy(float)
    base = loss(y, train_rates["y_any"]).mean()
    require(frame["p_main"].eq(frame["p_main@raw"]).all(), "unexpected test recalibration")
    masses = {name[2:]: loss(y, frame[name].to_numpy(float)) for name in frame if name.startswith("p_")}
    bar = results["primary"]["bar"]
    main, ref = masses["main"], masses["reference"]
    d, ci, wide, p = paired(draws, codes, main - ref)
    close([len(frame), len(games), base, main.mean(), ref.mean(), 1 - main.mean() / base, d, *ci, *wide, p],
          [bar["rows"], bar["games"], bar["ll_base"], bar["ll_model"], bar["ll_reference"], bar["skill"],
           bar["delta_mean_log_loss"], *bar["delta_interval_95"], *bar["delta_interval_99_5"], bar["p_value"]],
          "primary")
    require((ci[1] < 0) == bar["statistical"] and (1 - main.mean() / base >= .02) == bar["practical"],
            "primary decision flags")
    secondary = results["secondary_metrics"]
    require(threshold == secondary["threshold"], "classification threshold changed")
    for name, pred in (("model", "p_main"), ("reference", "p_reference")):
        for subset, mask in (("all", np.ones(len(y), bool)), ("endgame", frame.endgame_window.eq(1)),
                             ("other", frame.endgame_window.eq(0))):
            part = (secondary if subset == "all" else secondary[subset])[name]
            prob, actual = clipped(frame.loc[mask, pred].to_numpy(float)), y[mask]
            # Frame already ordered by game and possession. Stable ties give the registered bin order.
            bins = np.array_split(np.argsort(prob, kind="stable"), 10)
            for idx, row in zip(bins, part["reliability"]["equal_count"], strict=True):
                close([len(idx), prob[idx].mean(), actual[idx].sum(), actual[idx].mean()],
                      [row["count"], row["mean_predicted"], row["positives"], row["observed_rate"]], "reliability")
            labels = 2 * actual.astype(int) + (prob >= threshold)
            close(np.bincount(labels, minlength=4), np.ravel(part["classification"]["confusion_matrix"]), "confusion")
            # Check the score equations for calibration-in-the-large and the separate two-parameter fit.
            x = logit(prob)
            cal = part["calibration"]
            offset = actual - 1 / (1 + np.exp(-cal["intercept"] - x))
            resid = actual - 1 / (1 + np.exp(-cal["slope_fit_intercept"] - cal["slope"] * x))
            close([offset.mean(), resid.mean(), (x * resid).mean()], [0, 0, 0], "calibration")

    main_groups = set(ingest.MAIN_GROUPS)
    additions = main_groups.difference(ingest.CONTEXT_GROUPS)
    for key, prefix, baseline, expected in (("analysis_A", "drop:", "main@raw", main_groups),
                                             ("analysis_B", "addone:", "addone:context", additions)):
        table = results[key]["table"]
        groups = [row["group"] for row in table]
        available = {x.removeprefix(prefix) for x in masses if x.startswith(prefix) and x != baseline}
        require(len(table) == len(expected) and set(groups) == available == expected, f"{key} group mismatch")
        raw = []
        for row in table:
            delta = masses[prefix + row["group"]] - masses[baseline]
            value, lohi, interval, prob = paired(draws, codes, delta)
            close([value, *lohi, prob], [row["mean_delta_log_loss"], *row["interval_95"], row["p_value"]], key)
            if key == "analysis_A":
                close(interval, row["interval_99_5"], "A wide interval")
            raw.append(prob)
        if key == "analysis_A":
            require(groups == results[key]["holm_family"], "different Holm family")
            close(multipletests(raw, method="holm")[1], [r["p_holm"] for r in table], "Holm")
        else:
            require(results[key]["holm_family"] is None, "unexpected adjustment for B")

    def contrast(a, b, record):
        estimate, limits, _, _ = paired(draws, codes, masses[a] - masses[b])
        close([estimate, *limits], [record["estimate"], *record["interval_95"]], f"{a} minus {b}")

    families = results["analysis_F"]
    for name, model in families["models"].items():
        prob = clipped(frame["p_" + name].to_numpy(float))
        close([masses[name].mean(), 1 - masses[name].mean() / base, roc_auc_score(y, prob),
               average_precision_score(y, prob)], [model[x] for x in ("log_loss", "mcfadden", "roc_auc", "pr_auc")], name)
        contrast(name, "reference", families["vs_reference"][name])
    for label, record in families["pairs"].items():
        contrast(*label.split(" - "), record)
    contrast("crew_pbp", "main@raw", results["analysis_J"]["pbp_crew_sensitivity"])
    contrast("history_added", "main@raw", results["analysis_L"]["history_added"])
    for row in results["analysis_H"]["table"]:
        target = row["target"]
        actual = frame[target].to_numpy(float)
        prob = clipped(frame["p_" + target].to_numpy(float))
        value = loss(actual, prob).mean()
        close([train_rates[target], value, 1 - value / loss(actual, train_rates[target]).mean(), roc_auc_score(actual, prob)],
              [row[x] for x in ("base_rate", "log_loss", "mcfadden", "roc_auc")], target)
    for point in results["analysis_M"]["points"]:
        name = f"lc:{float(point['fraction'])}:{int(point['seed'])}"
        close(1 - masses[name].mean() / base, point["skill"], name)
    return {"games": len(games), "possessions": len(y), "skill": 1 - main.mean() / base,
            "delta": d, "interval": ci.tolist()}


def main():
    foul_guard.install()
    declared = ingest.default_declared()
    test_dirs = {s: OUTPUT / "stage5" / s for s in declared.test}
    verified, _ = ingest.verify_inputs(
        ledger=STUDY / "results/scoring_ledger.json", manifest=STUDY / "freeze/freeze_manifest.json",
        seasons=test_dirs, decision=OUTPUT / "stage5/decision", replays={s: OUTPUT / "replay" / s for s in declared.test},
        metadata=SOURCES / "game_metadata.csv")
    require(all(run["receipt"] and run["receipt"]["status"] == "completed" for run in verified.runs.values()),
            "audit requires complete runs")
    frozen = verified.manifest
    paths = frozen["models"]["files"]
    expected = json.loads(checked(STUDY / "models/threshold.json", paths["threshold.json"]["sha256"]))
    oof = checked(STUDY / "models/oof_predictions.pkl", paths["oof_predictions.pkl"]["sha256"])
    preview = json.loads(checked(STUDY / "stage4/tuning_preview.json", PREVIEW_SHA))
    tuning = preview["provenance"]["tree_tuning"]
    tune = checked(OUTPUT / "stage4/tune_trees/tune/tune_predictions.pkl", tuning["tune_predictions_sha256"])
    ledger = pd.read_csv(io.BytesIO(checked(SOURCES / "cohort_ledger.csv", COHORT_SHA)), dtype={"game_id": str})
    require(ledger.game_id.notna().all() and ledger.game_id.is_unique
            and ledger.status.isin(["included", "excluded", "failed"]).all(), "invalid ledger")
    kept = ledger[ledger.status == "included"].set_index("game_id").sort_index()
    require(kept.blocking_issues.isna().all(), "unresolved issue in included game")
    seasons = [*declared.training, *declared.test]
    directory = ROOT / frozen["features"]["dir"]
    require(foul_freeze.feature_block(directory) == frozen["features"], "unverified feature or target manifest")
    labels = ["y_any", "y_shooting", "y_nonshooting"]
    targets = foul_lock.load_targets(directory, seasons, PURPOSE)[[*KEY, "season", "game_type", "date", *labels]]
    digest = frozen["inputs"]["metadata"]["files"]["game_metadata.csv"]["sha256"]
    metadata = pd.read_csv(io.BytesIO(checked(SOURCES / "game_metadata.csv", digest)), dtype={"game_id": str})
    check_dates(targets, metadata)
    require(targets[labels].isin([0, 1]).all().all(), "unknown target")
    by_game = targets.groupby("game_id")
    require(by_game.size().index.equals(kept.index), "game selection mismatch")
    close(by_game.size(), kept.n_possessions_reconstructed, "game sizes")
    for column in ("season", "game_type"):
        require(by_game[column].nunique(dropna=False).eq(1).all() and by_game[column].first().eq(kept[column]).all(),
                f"game crosses {column} boundary or disagrees with ledger")
    dates = targets.groupby("season").date.agg(["min", "max"])
    require(all(dates.loc[a, "max"] < dates.loc[b, "min"] for a, b in zip(seasons, seasons[1:])), "season overlap")
    train = targets[targets.season.isin(declared.training)]
    threshold_check(align(train, pd.read_pickle(io.BytesIO(oof))), expected)
    print("Training games, folds, key coverage and F1 threshold agree.", flush=True)
    evaluation = align(train[train.season == declared.tuning], pd.read_pickle(io.BytesIO(tune)))
    y = evaluation.y_any.to_numpy(float)
    decision = frozen["main_model"]["calibration_decision"]
    x = logit(clipped(evaluation["main@raw"].to_numpy(float)))
    era = evaluation.date.astype(str).ge("2024-02-01").to_numpy(float)
    e = y - 1 / (1 + np.exp(-decision["a"] - decision["c"] * era - decision["b"] * x))
    close([e.mean(), (e * era).mean(), (e * x).mean()], [0, 0, 0], "tuning calibration")
    require(.9 <= decision["b"] <= 1.1 and not decision["platt"], "calibration rule")
    tuning_check(evaluation, preview, train.loc[train.season != declared.tuning, "y_any"].mean())
    print("Tuning families, group refits, calibration and Holm adjustment agree.", flush=True)
    cols = [*KEY, "season", "date", "game_type", "period", "clock", "endgame_window", "recent_foul",
            *(f"lag_{j}" for j in range(1, 11))]
    features = foul_lock.load_locked_frame(directory, "features", seasons, PURPOSE)[cols]
    full = align(targets, features)
    check_history(full)
    rates = train[labels].mean()
    for k, season in enumerate(declared.test, 1):
        run = verified.runs[season]
        digest = verified.scoring[season]["completed"]["output_files"]["predictions.pkl"]
        pred = pd.read_pickle(io.BytesIO(checked(test_dirs[season] / "predictions.pkl", digest)))
        rows = full.loc[full.season == season, [*KEY, "season", "game_type", "date", *labels, "endgame_window"]]
        result = season_check(align(rows, pred), k, run["results"], rates, expected["threshold"])
        print(season, json.dumps(result), flush=True)
    print("Within-game lags, recent-foul missingness and end-game masks agree on all rows.")


if __name__ == "__main__":
    main()
