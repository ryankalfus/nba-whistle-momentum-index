"""Exploratory foul-predictor models, ablations and importance (development seasons only).

EXPLORATORY_ONLY_NOT_VALIDATED. Train 2020-21, evaluate 2021-22. The
2022-23..2024-25 seasons are not read. Results guide the frozen plan; they are
not confirmatory evidence.
"""

from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, classification_report,
                             confusion_matrix, log_loss, precision_recall_curve, roc_auc_score)
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

SEED = 20261211
RESAMPLES = 1000
TRAIN, VALID = "2020-21", "2021-22"
PREV_END = ["game_start", "period_start", "def_rebound", "missed_fg", "made_fg", "made_ft", "missed_ft",
            "steal", "dead_turnover", "offensive_foul", "foul", "violation", "other"]

GROUPS = {
    "game_clock_score": ["period", "clock", "clock_sq", "offense_margin", "margin_sq", "late_close", "offense_home"],
    "team_fouls_bonus": ["defense_team_fouls", "offense_team_fouls", "defense_in_penalty", "offense_in_penalty"],
    "team_identity": ["offense_team_id", "defense_team_id"],
    "team_prior_rates": ["def_team_commit_rate", "off_team_draw_rate"],
    "possession_start": ["prev_end", "after_timeout", "prev_possession_seconds"],
    "lineup_player_rates": ["def_lineup_commit_rate", "def_lineup_commit_max", "off_lineup_draw_rate",
                            "off_lineup_draw_max"],
    "player_foul_trouble": ["def_max_pf", "def_sum_pf", "def_in_trouble", "off_max_pf"],
    "referee_crew": ["crew_foul_rate"],
    "game_flow_so_far": ["game_foul_rate_so_far", "game_possessions_so_far",
                         "def_committed_so_far", "recent_foul_l"],
    "schedule_rest": ["off_rest_days", "def_rest_days"],
}
CATEGORICAL = {"offense_team_id", "defense_team_id", "prev_end"}
CONTEXT = ["game_clock_score", "team_fouls_bonus", "team_identity"]


def prepare(df):
    df = df.copy()
    df["offense_margin"] = -df["score_difference"]
    df["offense_home"] = 1 - df["home_defense"]
    df["clock_sq"] = df["clock"] ** 2
    df["margin_sq"] = df["offense_margin"] ** 2
    df["late_close"] = ((df["period"] >= 4) & (df["clock"] <= 120) & (df["offense_margin"].abs() <= 10)).astype(float)
    df["recent_foul_l"] = ((df["previous_foul_1"] == 1) | (df["previous_foul_2"] == 1)).astype(float)
    for c in ("off_rest_days", "def_rest_days"):
        df[c] = pd.to_numeric(df[c], errors="coerce").clip(upper=7)
    for c in ("offense_team_id", "defense_team_id"):
        df[c] = df[c].astype(str)
    df["prev_end"] = pd.Categorical(df["prev_end"], categories=PREV_END).astype(str)
    return df


def columns(groups):
    return [c for g in groups for c in GROUPS[g]]


def logistic(cols):
    num = [c for c in cols if c not in CATEGORICAL]
    cat = [c for c in cols if c in CATEGORICAL]
    parts = []
    if num:
        parts.append(("num", Pipeline([("imp", SimpleImputer(strategy="median", add_indicator=True,
                                                             keep_empty_features=True)),
                                       ("sc", StandardScaler())]), num))
    if cat:
        parts.append(("cat", OneHotEncoder(handle_unknown="ignore"), cat))
    return Pipeline([("tx", ColumnTransformer(parts)),
                     ("m", LogisticRegression(C=0.1, max_iter=3000))])


def gbdt(cols):
    cat_mask = [c in CATEGORICAL for c in cols]
    return HistGradientBoostingClassifier(
        learning_rate=0.05, max_iter=600, max_leaf_nodes=31, min_samples_leaf=200, l2_regularization=1.0,
        early_stopping=True, validation_fraction=0.1, n_iter_no_change=30, random_state=SEED,
        categorical_features=cat_mask if any(cat_mask) else None)


def fit_predict(kind, cols, tr, va):
    x_tr, x_va = tr[cols].copy(), va[cols].copy()
    if kind == "gbdt":
        for c in cols:
            if c in CATEGORICAL:
                cats = sorted(tr[c].unique())
                x_tr[c] = pd.Categorical(x_tr[c], categories=cats).codes.astype(float)
                x_va[c] = pd.Categorical(x_va[c], categories=cats).codes.astype(float)
                x_tr.loc[x_tr[c] < 0, c] = np.nan
                x_va.loc[x_va[c] < 0, c] = np.nan
        model = gbdt(cols)
    else:
        model = logistic(cols)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model.fit(x_tr, tr["outcome"].to_numpy())
    return model, model.predict_proba(x_va)[:, 1], (x_tr, x_va)


def metrics(y, p, base):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    ll, br = log_loss(y, p), brier_score_loss(y, p)
    ll0 = log_loss(y, np.full_like(p, base))
    br0 = brier_score_loss(y, np.full_like(p, base))
    return {"log_loss": ll, "brier": br, "brier_skill": 1 - br / br0, "mcfadden_r2": 1 - ll / ll0,
            "roc_auc": roc_auc_score(y, p), "pr_auc": average_precision_score(y, p),
            "pr_auc_lift": average_precision_score(y, p) / y.mean()}


def game_index(games):
    codes, uniq = pd.factorize(games)
    return codes, len(uniq)


def paired_bootstrap(y, pa, pb, codes, n_games, rng):
    """Whole-game bootstrap of (B - A) log loss and ROC AUC differences on the same rows."""
    la = -(y * np.log(np.clip(pa, 1e-6, 1)) + (1 - y) * np.log(np.clip(1 - pa, 1e-6, 1)))
    lb = -(y * np.log(np.clip(pb, 1e-6, 1)) + (1 - y) * np.log(np.clip(1 - pb, 1e-6, 1)))
    d_sum = np.bincount(codes, weights=lb - la, minlength=n_games)
    n = np.bincount(codes, minlength=n_games).astype(float)
    order = np.argsort(codes, kind="stable")
    starts = np.concatenate([[0], np.cumsum(n).astype(int)])
    ll_draws, auc_draws = [], []
    for k in range(RESAMPLES):
        g = rng.integers(n_games, size=n_games)
        ll_draws.append(d_sum[g].sum() / n[g].sum())
        if k < 200:  # AUC resampling is costlier; 200 draws suffice for an exploratory interval
            rows = np.concatenate([order[starts[i]:starts[i + 1]] for i in g])
            auc_draws.append(roc_auc_score(y[rows], pb[rows]) - roc_auc_score(y[rows], pa[rows]))
    return {"delta_log_loss": float((lb - la).mean()),
            "delta_log_loss_ci": np.quantile(ll_draws, [0.025, 0.975]).tolist(),
            "delta_log_loss_ci_995": np.quantile(ll_draws, [0.0025, 0.9975]).tolist(),
            "delta_roc_auc": float(roc_auc_score(y, pb) - roc_auc_score(y, pa)),
            "delta_roc_auc_ci": np.quantile(auc_draws, [0.025, 0.975]).tolist()}


def oof_threshold(df_tr, cols):
    """Max-F1 threshold from 5-fold game-grouped out-of-fold training predictions."""
    oof = np.zeros(len(df_tr))
    for k, (a, b) in enumerate(GroupKFold(n_splits=5).split(df_tr, groups=df_tr["game_id"])):
        _, p, _ = fit_predict("gbdt", cols, df_tr.iloc[a], df_tr.iloc[b])
        oof[b] = p
    prec, rec, thr = precision_recall_curve(df_tr["outcome"], oof)
    f1 = 2 * prec * rec / np.clip(prec + rec, 1e-12, None)
    return float(thr[np.argmax(f1[:-1])])


def describe(df):
    """Descriptive foul rates by key features on the TRAINING season only."""
    tr = df[df["season"] == TRAIN]
    out = {}
    for col in ["prev_end", "after_timeout", "def_in_trouble", "defense_in_penalty", "period"]:
        g = tr.groupby(col)["outcome"].agg(["mean", "size"])
        out[col] = {str(k): {"foul_rate": float(v["mean"]), "n": int(v["size"])} for k, v in g.iterrows()}
    for col in ["def_lineup_commit_rate", "off_lineup_draw_rate", "crew_foul_rate", "game_foul_rate_so_far",
                "def_team_commit_rate", "off_team_draw_rate"]:
        q = pd.qcut(tr[col], 5, duplicates="drop")
        g = tr.groupby(q, observed=True)["outcome"].agg(["mean", "size"])
        out[col + "_quintile"] = {str(k): {"foul_rate": float(v["mean"]), "n": int(v["size"])} for k, v in g.iterrows()}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=False)
    df = prepare(pd.read_pickle(args.features))
    if set(df["season"]) - {TRAIN, VALID}:
        raise ValueError("protected test seasons present; exploratory runs use development seasons only")
    tr, va = df[df["season"] == TRAIN].reset_index(drop=True), df[df["season"] == VALID].reset_index(drop=True)
    y, base = va["outcome"].to_numpy(), tr["outcome"].mean()
    codes, n_games = game_index(va["game_id"])
    rng = np.random.default_rng(SEED)
    result = {"label": "EXPLORATORY_ONLY_NOT_VALIDATED", "train": TRAIN, "valid": VALID,
              "train_rows": len(tr), "valid_rows": len(va), "valid_games": n_games,
              "train_base_rate": base, "valid_base_rate": float(y.mean()), "descriptive_train": describe(df)}

    all_groups = list(GROUPS)
    preds, models, frames = {"base_rate": np.full(len(va), base)}, {}, {}
    specs = {"logistic_context": ("logistic", CONTEXT), "logistic_all": ("logistic", all_groups),
             "gbdt_context": ("gbdt", CONTEXT), "gbdt_all": ("gbdt", all_groups)}
    for name, (kind, groups) in specs.items():
        models[name], preds[name], frames[name] = fit_predict(kind, columns(groups), tr, va)
        print(name, "fitted", flush=True)
    result["models"] = {k: metrics(y, p, base) for k, p in preds.items()}
    result["comparisons"] = {
        "gbdt_all_vs_logistic_context": paired_bootstrap(y, preds["logistic_context"], preds["gbdt_all"], codes, n_games, rng),
        "gbdt_all_vs_gbdt_context": paired_bootstrap(y, preds["gbdt_context"], preds["gbdt_all"], codes, n_games, rng),
        "gbdt_all_vs_logistic_all": paired_bootstrap(y, preds["logistic_all"], preds["gbdt_all"], codes, n_games, rng)}

    # Drop-one-group ablation with refits, and add-one-group to the context baseline.
    full = preds["gbdt_all"]
    result["drop_group"], result["add_to_context"] = {}, {}
    for g in all_groups:
        _, p, _ = fit_predict("gbdt", columns([x for x in all_groups if x != g]), tr, va)
        result["drop_group"][g] = {**paired_bootstrap(y, full, p, codes, n_games, rng),
                                   "roc_auc": roc_auc_score(y, p), "pr_auc": average_precision_score(y, p)}
        if g not in CONTEXT:
            _, q, _ = fit_predict("gbdt", columns(CONTEXT + [g]), tr, va)
            result["add_to_context"][g] = {**paired_bootstrap(y, preds["gbdt_context"], q, codes, n_games, rng),
                                           "roc_auc": roc_auc_score(y, q)}
        print("ablation", g, flush=True)

    # Grouped permutation importance on the validation season for the full model.
    cols = columns(all_groups)
    x_va = frames["gbdt_all"][1]  # the exact encoded validation frame the full model scored
    model = models["gbdt_all"]
    if not np.allclose(model.predict_proba(x_va)[:, 1], full):
        raise ValueError("permutation frame does not reproduce the full model's predictions")
    base_ll = log_loss(y, np.clip(full, 1e-6, 1 - 1e-6))
    perm = {}
    prng = np.random.default_rng(SEED + 1)
    for g in all_groups:
        deltas = []
        for _ in range(5):
            x = x_va.copy()
            shuffle = prng.permutation(len(x))
            for c in GROUPS[g]:
                x[c] = x[c].to_numpy()[shuffle]
            p = model.predict_proba(x)[:, 1]
            deltas.append(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6)) - base_ll)
        perm[g] = {"mean_increase_log_loss": float(np.mean(deltas)), "sd": float(np.std(deltas))}
    result["grouped_permutation"] = perm

    # Classification report at a threshold chosen from training-season out-of-fold predictions only.
    thr = oof_threshold(tr, cols)
    pred = (full >= thr).astype(int)
    result["classification"] = {"threshold_from_train_oof_max_f1": thr,
                                "report": classification_report(y, pred, output_dict=True, zero_division=0),
                                "confusion": confusion_matrix(y, pred).tolist()}
    pd.DataFrame({"game_id": va["game_id"], "possession_number": va["possession_number"], "y": y,
                  **{k: v for k, v in preds.items()}}).to_pickle(out / "valid_predictions.pkl")
    (out / "results.json").write_text(json.dumps(result, indent=2, default=float))
    print(json.dumps({"models": result["models"]}, indent=1, default=float))


if __name__ == "__main__":
    main()
