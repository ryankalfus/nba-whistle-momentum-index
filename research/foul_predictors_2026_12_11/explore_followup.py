"""Follow-up exploration: literature-motivated features and the team-identity finding.

EXPLORATORY_ONLY_NOT_VALIDATED. Train 2020-21, evaluate 2021-22 only.
Adds two literature-motivated features (in-game foul differential, Anderson &
Pierce 2009 / Noecker & Roback 2012; directional end-game fouling pressure,
Rochford 2018 / Guan & Zhou 2026) and tests dropping team identity, which the
first ablation flagged as overfitting across seasons.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
from sklearn.metrics import (average_precision_score, classification_report, confusion_matrix,
                             precision_recall_curve, roc_auc_score)

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import explore_models as em  # noqa: E402

LIT = ["foul_differential", "endgame_deficit_vs_time", "defense_trailing_late"]


def add_literature_features(df):
    df = df.copy()
    df["foul_differential"] = df["def_committed_so_far"] - df["off_committed_so_far"]
    late = (df["period"] >= 4) & (df["clock"] <= 180)
    # Defense deficit in 3-point possessions minus approximate possessions left (~14 s each).
    deficit = np.ceil(df["offense_margin"].clip(lower=0) / 3) - df["clock"] / 14.0
    df["endgame_deficit_vs_time"] = np.where(late, deficit, np.nan)
    df["defense_trailing_late"] = (late & (df["offense_margin"] > 0)).astype(float)
    return df


def calibration(y, p):
    from whistle_research.plan_stage5 import calibration_intercept, calibration_slope
    return {"intercept": calibration_intercept(y, p), "slope": calibration_slope(y, p)[1]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=False)
    df = add_literature_features(em.prepare(pd.read_pickle(args.features)))
    if set(df["season"]) - {em.TRAIN, em.VALID}:
        raise ValueError("protected test seasons present")
    em.GROUPS["literature_additions"] = LIT
    tr = df[df["season"] == em.TRAIN].reset_index(drop=True)
    va = df[df["season"] == em.VALID].reset_index(drop=True)
    y, base = va["outcome"].to_numpy(), tr["outcome"].mean()
    codes, n_games = em.game_index(va["game_id"])
    rng = np.random.default_rng(em.SEED + 7)
    first = [g for g in em.GROUPS if g != "literature_additions"]
    no_team = [g for g in first if g != "team_identity"]
    specs = {"logistic_context": ("logistic", em.CONTEXT),
             "gbdt_all": ("gbdt", first),
             "gbdt_all_no_team_id": ("gbdt", no_team),
             "gbdt_all_no_team_id_plus_lit": ("gbdt", no_team + ["literature_additions"])}
    preds = {}
    for name, (kind, groups) in specs.items():
        _, preds[name], _ = em.fit_predict(kind, em.columns(groups), tr, va)
        print(name, flush=True)
    result = {"label": "EXPLORATORY_ONLY_NOT_VALIDATED",
              "models": {k: {**em.metrics(y, p, base), "calibration": calibration(y, p)} for k, p in preds.items()},
              "comparisons": {
                  "no_team_id_vs_all": em.paired_bootstrap(y, preds["gbdt_all"], preds["gbdt_all_no_team_id"], codes, n_games, rng),
                  "plus_lit_vs_no_team_id": em.paired_bootstrap(y, preds["gbdt_all_no_team_id"], preds["gbdt_all_no_team_id_plus_lit"], codes, n_games, rng),
                  "best_vs_logistic_context": em.paired_bootstrap(y, preds["logistic_context"], preds["gbdt_all_no_team_id_plus_lit"], codes, n_games, rng)}}
    # Descriptive: foul rate by foul differential and end-game state, training season only.
    t = tr.copy()
    t["fd_bin"] = t["foul_differential"].clip(-4, 4)
    result["train_foul_rate_by_foul_differential"] = {
        str(int(k)): {"foul_rate": float(v["mean"]), "n": int(v["size"])}
        for k, v in t.groupby("fd_bin")["outcome"].agg(["mean", "size"]).iterrows()}
    late = t[(t["period"] >= 4) & (t["clock"] <= 180)]
    result["train_late_game"] = {
        name: {"foul_rate": float(g["outcome"].mean()), "n": int(len(g))}
        for name, g in [("defense_trailing", late[late["offense_margin"] > 0]),
                        ("tied", late[late["offense_margin"] == 0]),
                        ("defense_leading", late[late["offense_margin"] < 0]),
                        ("defense_trailing_by_4_to_9", late[late["offense_margin"].between(4, 9)])]}
    # Classification report for the best model at a training-only threshold.
    best = "gbdt_all_no_team_id_plus_lit"
    thr = em.oof_threshold(tr, em.columns(specs[best][1]))
    pred = (preds[best] >= thr).astype(int)
    result["classification"] = {"model": best, "threshold_from_train_oof_max_f1": thr,
                                "report": classification_report(y, pred, output_dict=True, zero_division=0),
                                "confusion": confusion_matrix(y, pred).tolist()}
    # Precision-recall curves.
    fig, ax = plt.subplots(figsize=(6, 4.2))
    for name in ("logistic_context", "gbdt_all", best):
        prec, rec, _ = precision_recall_curve(y, preds[name])
        ax.plot(rec, prec, label=f"{name} (AP {average_precision_score(y, preds[name]):.3f}, "
                                 f"AUC {roc_auc_score(y, preds[name]):.3f})")
    ax.axhline(y.mean(), color="grey", ls="--", label=f"base rate {y.mean():.3f}")
    ax.set_xlabel("Recall (share of fouls caught)")
    ax.set_ylabel("Precision (share of foul predictions correct)")
    ax.set_title("2021-22 validation season (exploratory)")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(out / "pr_curves.png", dpi=160)
    (out / "results.json").write_text(json.dumps(result, indent=2, default=float))
    print(json.dumps({k: {m: round(v, 4) for m, v in r.items() if isinstance(v, float)}
                      for k, r in result["models"].items()}, indent=1))


if __name__ == "__main__":
    main()
