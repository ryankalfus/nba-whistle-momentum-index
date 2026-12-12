"""Stage 4 tuning-fold preview (spec section 10, "Stage 4 tuning-fold previews"; ``foul_spec.stage4_previews``).

Two steps, run from the repository root with the project ``.venv`` and LightGBM's runtime variable
(``DYLD_FALLBACK_LIBRARY_PATH`` = scikit-learn's ``.dylibs``):

``compute OUT``  Runs the reviewed ``foul_model.stage4_previews`` on the canonical tuning outputs (tree tuning
                 ``output/foul-study/stage4/tune_trees/tune``; the five network searches
                 ``output/foul-study/stage4/tune_seq/<network>``) and writes ``OUT/previews/stage4_previews.json``
                 and a receipt. ``fit-all`` has not run, so A's tuning-fold drop-group refits and M's 2023-24
                 learning-curve points are not part of this run (``stage4_previews`` adds them only from fit-all).
``report OUT``   Recomputes every reported number independently from the stored prediction files, the tuning logs
                 and the 2023-24 targets (scikit-learn metrics, its own whole-game bootstrap from
                 ``stream("tuning_bootstrap")`` = [SEED, 0, 9000], its own permutation loop for C, an unpenalized
                 scikit-learn calibration fit), checks them against ``stage4_previews.json`` and writes
                 ``tuning_preview.json`` and ``tuning_preview.md`` beside this file. It fails closed on any mismatch.

Every number is a tuning-fold result: trained on 2020-21..2022-23, evaluated on 2023-24 (regular season + playoffs).
2023-24 is a training season of the final model, so none of it is held-out evidence. Only seasons readable under
lock phase 2 are touched (2020-21..2023-24); every target read goes through ``foul_lock`` loaders.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from whistle_research import foul_guard

foul_guard.install()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from whistle_research import foul_lock, foul_model, foul_spec  # noqa: E402

FEATURES = "output/foul-study/stage2/features_v5"
TUNE = Path("output/foul-study/stage4/tune_trees/tune")
TUNE_TREES = Path("output/foul-study/stage4/tune_trees")
TUNE_SEQ = Path("output/foul-study/stage4/tune_seq")
NETWORKS = ("seq_only_gru", "seq_only_transformer", "nn_features", "nn_fused_gru", "nn_fused_transformer")
HERE = Path(__file__).resolve().parent
LABEL = ("Stage 4 tuning-fold preview: train 2020-21..2022-23, evaluate 2023-24 (regular season + playoffs). "
         "Tuning-fold results select the configuration under the declared rules and preview rankings; they are not "
         "held-out evidence (2023-24 is a training season of the final model) and cannot change the A-P list, the "
         "selection rules, the calibration rule or any constant.")


def _utc() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(*args) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def _sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _git_record() -> dict:
    tracked = _git("status", "--porcelain", "--untracked-files=no")
    return {"head": _git("rev-parse", "HEAD"), "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
            "tracked_changes": tracked, "tracked_clean": tracked == ""}


def _lock_record() -> dict:
    return {k: v for k, v in foul_lock.lock_state().items()
            if k in ("phase_in_force", "locked_seasons", "readable_seasons", "repo_head")}


def _sequence_problems(source: dict) -> dict:
    """Fail-closed checks of the five network-search outputs before the reviewed preview code reads them."""
    problems = {}
    current = foul_model.module_hashes()
    for network in NETWORKS:
        directory = TUNE_SEQ / network
        receipt = _read(directory / "receipt.json")
        issues = []
        if receipt.get("ok") is not True or receipt.get("smoke") is not False or receipt.get("smoke_limit_games"):
            issues.append("not an ok, non-smoke run")
        if (receipt.get("split") or {}).get("name") != "real" or receipt.get("target") != foul_model.PRIMARY_TARGET:
            issues.append("not the real split / primary target")
        if receipt.get("networks") != [network] or network not in (receipt.get("results") or {}):
            issues.append("receipt does not hold exactly this network")
        if (receipt.get("inputs") or {}).get("features_manifest_sha256") != source["features_manifest_sha256"]:
            issues.append("another feature table")
        if _sha(directory / "tuning_predictions.pkl") != receipt.get("tuning_predictions_sha256"):
            issues.append("tuning_predictions.pkl does not match its receipt")
        changed = sorted(n for n, h in (receipt.get("module_sha256") or {}).items() if n in current and current[n] != h)
        if changed:
            issues.append(f"module hashes differ from now: {changed}")
        if issues:
            problems[network] = issues
    return problems


def compute(out: Path) -> int:
    if not foul_model.ensure_lightgbm_runtime([]):
        raise SystemExit("lightgbm is not installed")
    started, modules_before = time.perf_counter(), foul_model.module_hashes()
    target = out / "previews"
    if target.exists():
        raise SystemExit(f"{target} exists; never overwrite a run")
    git = _git_record()
    if not git["tracked_clean"]:
        raise SystemExit(f"tracked files changed: {git['tracked_changes']!r}")
    split = foul_model.SPLITS["real"]
    source = foul_model.verify_features_dir(FEATURES)
    selection, tuning = foul_model._read_tuning(TUNE, split, source)
    problems = _sequence_problems(source)
    if problems:
        raise SystemExit(f"sequence tuning outputs failed their checks: {problems}")
    info = {"purpose": LABEL, "started_utc": _utc(), "git": git, "lock": _lock_record(),
            "spec_id": foul_spec.SPEC_ID, "spec_sha256": foul_spec.specification_sha256(),
            "model_specification_sha256": foul_model.specification_sha256(), "module_sha256": modules_before,
            "environment": foul_model.library_versions(), "threads": foul_model.thread_record(),
            "thread_env": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                                                         "VECLIB_MAXIMUM_THREADS", foul_model.DYLD_VARIABLE)},
            "call": "foul_model.stage4_previews(selection, tune_log, TUNE, tuning receipt, tune_train, tune_eval, "
                    "fit_tuning_predictions=None, tuning_curve=None, sequence_tuning=[five network dirs])",
            "not_in_this_run": {"A_drop_group": "needs fit-all's tuning_predictions.pkl (fit-all not run)",
                                "M_learning_curve": "needs fit-all's tuning_curve.json (fit-all not run)"}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "run_info.json").write_text(json.dumps(info, indent=2, sort_keys=True, default=str) + "\n",
                                       encoding="utf-8")
    print(f"[{_utc()}] loading tuning-fold data", flush=True)
    tune_train = foul_model.load_data(FEATURES, None, split.part("tune_train"), targets=(foul_model.PRIMARY_TARGET,))
    tune_eval = foul_model.load_data(FEATURES, None, split.part("tune_eval"), targets=(foul_model.PRIMARY_TARGET,))
    tune_log = _read(TUNE / "tuning_log.json")
    print(f"[{_utc()}] stage4_previews", flush=True)
    previews = foul_model.stage4_previews(selection, tune_log, TUNE, tuning["receipt"], tune_train, tune_eval,
                                          None, None, sequence_tuning=[TUNE_SEQ / n for n in NETWORKS])
    target.mkdir(parents=False, exist_ok=False)
    foul_model._write_json(target / "stage4_previews.json", previews)
    receipt = foul_model._receipt("previews", split, source, started, modules_before, {
        "tuning": {k: v for k, v in tuning.items() if k != "receipt"},
        "fit_all": None, "not_in_this_run": info["not_in_this_run"],
        "sequence_tuning_receipts_sha256": {n: _sha(TUNE_SEQ / n / "receipt.json") for n in NETWORKS},
        "sequence_tuning_predictions_sha256": {n: _sha(TUNE_SEQ / n / "tuning_predictions.pkl") for n in NETWORKS},
        "git_after": _git_record(),
        "files_sha256": {"stage4_previews.json": _sha(target / "stage4_previews.json")}})
    foul_model._write_json(target / "receipt.json", receipt)
    print(f"[{_utc()}] done in {receipt['seconds']} s; sections {sorted(previews)}", flush=True)
    return 0


# --- independent recomputation and report -------------------------------------------------------------------------

def _close(a, b, tol, what, problems):
    if a is None or b is None or not np.allclose(np.asarray(a, dtype=float), np.asarray(b, dtype=float),
                                                 rtol=0, atol=tol):
        problems.append(f"{what}: {a!r} vs {b!r}")


def _clip(p):
    return np.clip(np.asarray(p, dtype=float), foul_spec.CLIP, 1 - foul_spec.CLIP)


def _ll_rows(y, p):
    q = _clip(p)
    return -(y * np.log(q) + (1 - y) * np.log1p(-q))


def _bootstrap(game_ids, resamples=2000):
    """Own whole-game plan: games sorted by game_id; one rng.integers(n_games, size=(B, n_games)) call."""
    games, codes = np.unique(np.asarray(game_ids).astype(str), return_inverse=True)
    rng = np.random.default_rng(foul_spec.stream("tuning_bootstrap"))
    draws = rng.integers(len(games), size=(resamples, len(games)))
    weights = np.zeros((resamples, len(games)))
    for r in range(resamples):
        weights[r] = np.bincount(draws[r], minlength=len(games))
    counts = np.bincount(codes, minlength=len(games)).astype(float)
    return games, codes, weights, counts


def report(out: Path) -> int:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, roc_auc_score

    from whistle_research import foul_analysis, plan_stage5

    if not foul_model.ensure_lightgbm_runtime([]):
        raise SystemExit("lightgbm is not installed")
    problems: list[str] = []
    prev_dir = out / "previews"
    rec = _read(prev_dir / "receipt.json")
    if rec.get("ok") is not True or _sha(prev_dir / "stage4_previews.json") != rec["files_sha256"]["stage4_previews.json"]:
        raise SystemExit("stage4_previews.json does not match its receipt")
    pv = _read(prev_dir / "stage4_previews.json")
    split = foul_model.SPLITS["real"]
    source = foul_model.verify_features_dir(FEATURES)
    selection, tuning = foul_model._read_tuning(TUNE, split, source)
    tune_log = _read(TUNE / "tuning_log.json")
    tuned = pd.read_pickle(TUNE / "tune_predictions.pkl")
    tuned["game_id"] = tuned["game_id"].astype(str)
    keys = tuned[["game_id", "possession_number"]]
    if not keys.equals(keys.sort_values(["game_id", "possession_number"], kind="mergesort")):
        problems.append("tree tuning predictions are not sorted by (game_id, possession_number)")

    # targets through the lock loaders only (2020-21..2023-24, readable in phase 2)
    store = foul_model.check_target_store(FEATURES, None)
    gt = list(foul_model.GAME_TYPES)
    ev = foul_lock.load_targets(store, list(split.tune_eval), purpose="stage4 tuning preview report: 2023-24 y_any")
    ev = ev.loc[ev["game_type"].isin(gt), ["game_id", "possession_number", "y_any"]].copy()
    ev["game_id"] = ev["game_id"].astype(str)
    merged = keys.merge(ev, on=["game_id", "possession_number"], how="left", validate="1:1")
    if merged["y_any"].isna().any() or len(ev) != len(keys):
        raise SystemExit("2023-24 targets are not 1:1 with the tuning predictions")
    y = merged["y_any"].to_numpy(dtype=float)
    tr = foul_lock.load_targets(store, list(split.tune_train), purpose="stage4 tuning preview report: base rate")
    tr = tr.loc[tr["game_type"].isin(gt)]
    base = float(tr["y_any"].astype(float).mean())
    base_loss = float(np.mean(_ll_rows(y, np.full(len(y), base))))
    _close(base, selection["base_rate"], 1e-15, "tuning-train base rate", problems)
    _close(base, pv["base_rate"], 1e-15, "previews base rate", problems)
    counts = {"tune_train_rows": int(len(tr)), "tune_train_games": int(tr["game_id"].astype(str).nunique()),
              "tune_eval_rows": int(len(y)), "tune_eval_games": int(keys["game_id"].nunique()),
              "tune_eval_positive_rate": float(y.mean())}

    # --- selection table ---------------------------------------------------------------------------------------
    trees = [e for e in tune_log if e["family"] in ("hgb", "lightgbm")]
    declared = {(fam, i): dict(p) for fam in ("hgb", "lightgbm")
                for i, p in enumerate(foul_spec.grid_configurations(fam))}
    logged = {(e["family"], e["grid_index"]): dict(e["params"]) for e in trees}
    if len(trees) != 108 or set(declared) != set(logged) or any(
            set(declared[k]) != set(logged[k]) or any(float(declared[k][q]) != float(logged[k][q])
                                                       for q in declared[k]) for k in declared):
        problems.append("logged tree configurations differ from foul_spec.grid_configurations")
    withheld = [e["config_id"] for e in trees if e.get("withheld")]
    tree_holdouts = {(e["early_stop"]["holdout_games"], e["early_stop"]["holdout_rows"], e["early_stop"]["fit_games"],
                      e["early_stop"]["fit_rows"]) for e in trees}
    if len(tree_holdouts) != 1:
        problems.append(f"tree configurations used different early-stopping holdouts: {tree_holdouts}")
    tree_holdout = next(iter(tree_holdouts))
    family_order = {"hgb": 0, "lightgbm": 1}
    ranked = sorted(trees, key=lambda e: (e["tune_logloss"], family_order[e["family"]], e["grid_index"]))
    winner = ranked[0]
    if winner["config_id"] != selection["main"]["config_id"] or winner["config_id"] != pv["selection_table"]["winner"]["config_id"]:
        problems.append("re-applied selection rule picks another configuration")
    best = {fam: min((e for e in trees if e["family"] == fam), key=lambda e: (e["tune_logloss"], e["grid_index"]))
            for fam in ("hgb", "lightgbm")}
    for fam in best:
        if best[fam]["config_id"] != selection[f"{fam}_best"]["config_id"]:
            problems.append(f"{fam} best differs")
    grid_values = {"hgb": foul_spec.HGB_GRID, "lightgbm": foul_spec.LIGHTGBM_GRID}[winner["family"]]
    edges = {}
    for key, values in grid_values.items():
        v = float(winner["params"][key])
        if len(values) > 1 and v == float(min(values)):
            edges[key] = "lowest"
        elif len(values) > 1 and v == float(max(values)):
            edges[key] = "highest"
    if edges != (selection["main"].get("grid_edges") or {}):
        problems.append(f"winner grid edges {edges} differ from the selection record")
    c_values = [float(c) for c in foul_spec.LOGISTIC_C_GRID]
    if c_values != [float(c) for c in selection["logistic_c_grid"]]:
        problems.append("logistic C grid differs from foul_spec.LOGISTIC_C_GRID")
    if min((e for e in tune_log if e["family"] == "logistic"), key=lambda e: e["tune_logloss"])["config_id"] \
            != selection["logistic_best"]["config_id"]:
        problems.append("re-applied logistic C rule picks another C")
    logistic_c = float(selection["logistic_best"]["params"]["C"])
    logistic_edge = "lowest" if logistic_c == min(c_values) else "highest" if logistic_c == max(c_values) else None
    pv_rows = {r["config_id"]: r for r in pv["selection_table"]["configurations"]}
    sel_rows = []
    for rank, e in enumerate(ranked, 1):
        r = pv_rows.get(e["config_id"])
        if r is None or r["best_iter"] != e["best_iter"] or r["tune_logloss"] != e["tune_logloss"] \
                or r["holdout_logloss"] != e["holdout_logloss"]:
            problems.append(f"selection row {e['config_id']} differs from previews")
        sel_rows.append({"rank": rank, "config_id": e["config_id"], "family": e["family"],
                         "grid_index": e["grid_index"], "params": e["params"], "n_star": e["best_iter"],
                         "holdout_log_loss_at_n_star": e["holdout_logloss"], "tuning_score_log_loss_2023_24":
                         e["tune_logloss"], "reached_max_iter": (e.get("early_stop") or {}).get("reached_max_iter")})
    # the tuning score of the winner is the stored main@raw prediction's log loss
    _close(np.mean(_ll_rows(y, tuned["main@raw"])), winner["tune_logloss"], 1e-12, "winner tuning score", problems)
    for fam in best:
        _close(np.mean(_ll_rows(y, tuned[f"{fam}_best"])), best[fam]["tune_logloss"], 1e-12, f"{fam} best score",
               problems)

    # --- calibration ---------------------------------------------------------------------------------------------
    frame = foul_model.load_frame(FEATURES, list(split.tune_eval), gt)
    frame["game_id"] = frame["game_id"].astype(str)
    if not frame[["game_id", "possession_number"]].reset_index(drop=True).equals(keys.reset_index(drop=True)):
        raise SystemExit("2023-24 feature rows are not aligned with the tuning predictions")
    era = frame["era_2024b"].to_numpy(dtype=float)
    era_date = (pd.to_datetime(tuned["date"]) >= pd.Timestamp("2024-02-01")).to_numpy(dtype=float)
    if not np.array_equal(era, era_date):
        problems.append("era_2024b differs from played date >= 2024-02-01")
    p_main = tuned["main@raw"].to_numpy()
    a, c, b = foul_spec.calibration_fit(y, p_main, era)
    q = _clip(p_main)
    X = np.column_stack([era, np.log(q) - np.log1p(-q)])
    lr = LogisticRegression(penalty=None, solver="lbfgs", tol=1e-12, max_iter=10000).fit(X, y)
    sk = (float(lr.intercept_[0]), float(lr.coef_[0, 0]), float(lr.coef_[0, 1]))
    cal = selection["calibration"]
    _close((a, c, b), (cal["a"], cal["c"], cal["b"]), 1e-12, "calibration (a, c, b) vs selection", problems)
    _close((a, c, b), sk, 1e-6, "calibration (a, c, b) vs scikit-learn", problems)
    platt = foul_spec.needs_platt(b)
    if platt != cal["platt"] or (cal["method"] == "none") == platt:
        problems.append("calibration decision does not re-derive")
    slope = plan_stage5.calibration_slope(y, q)
    intercept = plan_stage5.calibration_intercept(y, q)
    ps = cal["plan_stage5"]
    _close(slope, (ps["slope_fit_intercept"], ps["slope"]), 1e-9, "plan_stage5 slope", problems)
    _close(intercept, ps["intercept"], 1e-9, "plan_stage5 intercept", problems)
    if not platt and not np.array_equal(tuned["main"].to_numpy(), tuned["main@raw"].to_numpy()):
        problems.append("calibration none but calibrated main differs from raw")
    calibration = {"fit": "foul_spec.calibration_fit(y, p, era_2024b) on 2023-24 of the chosen tuning refit "
                          "(lightgbm-024, all tuning-fold training rows, n* = 447)",
                   "a": a, "c": c, "b": b, "band": list(cal["band"]), "platt": platt,
                   "method": "none" if not platt else "platt", "platt_a_b": [a, b],
                   "era_2024b_share": float(era.mean()),
                   "plan_stage5_reported_only": {"slope": ps["slope"], "slope_fit_intercept": ps["slope_fit_intercept"],
                                                 "intercept": ps["intercept"]},
                   "independent_check": {"sklearn_unpenalized": list(sk),
                                         "max_abs_diff": float(np.max(np.abs(np.subtract((a, c, b), sk))))}}

    # --- family comparison ---------------------------------------------------------------------------------------
    games, codes, weights, gcounts = _bootstrap(keys["game_id"].to_numpy())
    plan = pv["bootstrap"]
    if plan["games"] != len(games) or plan["rows"] != len(y) or plan["resamples"] != 2000 \
            or [plan["seed"], *plan["season_index"]] != foul_spec.stream("tuning_bootstrap"):
        problems.append("bootstrap plan differs")
    p_ref = tuned["reference"].to_numpy()
    ll_ref = _ll_rows(y, p_ref)
    sources = {"reference": ("tune", "reference"), "main@raw": ("tune", "main@raw"),
               "main@calibrated": ("tune", "main"), "hgb_best": ("tune", "hgb_best"),
               "lightgbm_best": ("tune", "lightgbm_best")}
    for col in tuned.columns:
        if str(col).startswith("logistic:C="):
            sources[str(col)] = ("tune", col)
    seq = {}
    for n in NETWORKS:
        s = pd.read_pickle(TUNE_SEQ / n / "tuning_predictions.pkl")
        s["game_id"] = s["game_id"].astype(str)
        m = keys.merge(s[["game_id", "possession_number", n]], on=["game_id", "possession_number"], how="left",
                       validate="1:1")
        if m[n].isna().any():
            raise SystemExit(f"{n} predictions do not cover the 2023-24 rows")
        seq[n] = m[n].to_numpy()
        sources[n] = ("seq", n)
    family = {}
    for name, (kind, col) in sources.items():
        p = tuned[col].to_numpy() if kind == "tune" else seq[col]
        ll = _ll_rows(y, p)
        diff = ll - ll_ref
        draws = (weights @ np.bincount(codes, weights=diff, minlength=len(games))) / (weights @ gcounts)
        lo, hi = np.quantile(draws, [0.025, 0.975], method="linear")
        row = {"log_loss": float(ll.mean()), "mcfadden": float(1 - ll.mean() / base_loss),
               "roc_auc": float(roc_auc_score(y, _clip(p))), "pr_auc": float(average_precision_score(y, _clip(p))),
               "delta_log_loss_vs_reference": float(diff.mean()), "delta_interval_95": [float(lo), float(hi)]}
        ref = pv["family_comparison"]["rows"].get(name)
        if ref is None:
            problems.append(f"previews lack family row {name}")
        else:
            _close(row["log_loss"], ref["log_loss"], 1e-12, f"{name} log loss", problems)
            _close(row["mcfadden"], ref["mcfadden"], 1e-10, f"{name} McFadden", problems)
            _close(row["roc_auc"], ref["roc_auc"], 1e-12, f"{name} ROC AUC", problems)
            _close(row["pr_auc"], ref["pr_auc"], 1e-12, f"{name} PR AUC", problems)
            _close(row["delta_log_loss_vs_reference"], ref["delta_vs_reference"], 1e-12, f"{name} delta", problems)
            _close(row["delta_interval_95"], ref["delta_vs_reference_interval_95"], 1e-12, f"{name} interval",
                   problems)
        family[name] = row
    # logged tuning values agree with the recomputation
    by_id = {e["config_id"]: e for e in tune_log}
    _close(family["reference"]["log_loss"], by_id["reference"]["tune_logloss"], 1e-12, "reference logged", problems)
    for e in tune_log:
        if e["family"] == "logistic":
            _close(family[f"logistic:C={e['params']['C']:g}"]["log_loss"], e["tune_logloss"], 1e-12,
                   f"{e['config_id']} logged", problems)

    # --- network search tables -------------------------------------------------------------------------------------
    networks = {}
    for n in NETWORKS:
        receipt = _read(TUNE_SEQ / n / "receipt.json")
        res = receipt["results"][n]
        fits = {}
        for line in (TUNE_SEQ / f"{n}.fits.jsonl").read_text(encoding="utf-8").splitlines():
            d = json.loads(line)
            fits[(d["step"], d["config_key"])] = d
        runs = []
        for r in res["runs"]:
            d = fits.get((r["step"], r["config"]))
            if d is None or d["tuning_log_loss"] != r["tuning_log_loss"] or d["best_epoch"] != r["best_epoch"]:
                problems.append(f"{n} {r['step']} {r['config']}: receipt and driver log disagree")
            runs.append({"step": r["step"], "config": r["config"], "train_games": r["train_games"],
                         "train_rows": r["train_rows"], "epochs_run": r["epochs_run"], "best_epoch": r["best_epoch"],
                         "best_holdout_log_loss": r["best_holdout_log_loss"],
                         "log_loss_2023_24": r["tuning_log_loss"],
                         "mcfadden_2023_24": 1 - r["tuning_log_loss"] / base_loss})
        step_b = [r for r in runs if r["step"] == "b"]
        grid = res["grid"]
        chosen_b = min(step_b, key=lambda r: (r["log_loss_2023_24"], grid.index(r["config"])))
        if chosen_b["config"] != res["chosen_key"] or chosen_b["best_epoch"] != res["epochs"]:
            problems.append(f"{n}: re-applied step-(b) rule picks another configuration or e*")
        step_a = sorted((r for r in runs if r["step"] == "a"), key=lambda r: (r["log_loss_2023_24"],
                                                                              grid.index(r["config"])))
        if step_a and sorted((r["config"] for r in step_a[:2]), key=grid.index) != list(res["step_b_candidates"]):
            problems.append(f"{n}: step-(b) candidates are not the 2 best step-(a) configurations")
        _close(family[n]["log_loss"], res["chosen_tuning_log_loss"], 1e-9, f"{n} chosen tuning log loss", problems)
        if (res["holdout"]["games"], res["holdout"]["rows"]) != tree_holdout[:2] \
                or res["holdout"]["stream"] != foul_spec.stream("early_stopping_holdout"):
            problems.append(f"{n}: early-stopping holdout differs from the trees'")
        networks[n] = {"chosen": res["chosen_key"], "e_star": res["epochs"], "grid": grid,
                       "step_b_candidates": res["step_b_candidates"], "max_epochs": res["max_epochs"],
                       "holdout": res["holdout"], "step_a_rows": res.get("step_a_rows"), "device": res.get("device"),
                       "search": runs}

    # --- C: grouped permutation importance (own loop) ------------------------------------------------------------
    pv_c = pv["C_permutation"]
    model = foul_model._tuning_model(TUNE, tuning["receipt"], "lightgbm_best")
    design = list(model.design)
    pool = foul_model.pool_matrix(frame)
    Xd = pool[:, foul_model.column_indices(design)]
    booster = model.estimator.booster_ if hasattr(model.estimator, "booster_") else model.estimator

    def predict(matrix):
        return _clip(booster.predict(matrix, num_iteration=model.n_iter, num_threads=8))

    base_p = predict(Xd)
    if np.max(np.abs(base_p - _clip(p_main))) > 1e-9:
        problems.append("lightgbm_best tuning model does not reproduce main@raw")
    base_c = float(np.mean(_ll_rows(y, base_p)))
    groups = foul_analysis.main_groups(design)
    rng = np.random.default_rng(foul_spec.stream("permutation_importance", 0))
    c_rows = []
    for group, cols in groups.items():
        idx = [design.index(col) for col in cols]
        incs = []
        for _ in range(foul_spec.PERMUTATION_REPEATS):
            perm = rng.permutation(len(y))
            shuffled = Xd.copy()
            shuffled[:, idx] = Xd[np.ix_(perm, idx)]
            incs.append(float(np.mean(_ll_rows(y, predict(shuffled))) - base_c))
        c_rows.append({"group": group, "columns": list(cols), "mean_log_loss_increase": float(np.mean(incs))})
    pv_c_rows = {r["group"]: r for r in pv_c["table"]}
    for r in c_rows:
        ref = pv_c_rows.get(r["group"])
        if ref is None or list(ref["columns"]) != r["columns"]:
            problems.append(f"C group {r['group']} differs")
        else:
            _close(r["mean_log_loss_increase"], ref["mean_increase"], 1e-12, f"C {r['group']}", problems)
    c_rows.sort(key=lambda r: -r["mean_log_loss_increase"])

    # --- PR curves -------------------------------------------------------------------------------------------------
    pr = pv["pr_curves"]
    _close(pr["main_tuning_refit_raw"]["average_precision"], family["main@raw"]["pr_auc"], 1e-12, "PR main", problems)
    _close(pr["reference"]["average_precision"], family["reference"]["pr_auc"], 1e-12, "PR reference", problems)
    _close(pr["reference"]["prevalence"], y.mean(), 1e-15, "prevalence", problems)

    tree_receipt = tuning["receipt"]
    out_json = {
        "label": LABEL,
        "spec": {"spec_id": foul_spec.SPEC_ID, "spec_sha256": foul_spec.specification_sha256(),
                 "section": "10, Stage 4 tuning-fold previews (foul_spec.stage4_previews)"},
        "provenance": {
            "git_head_of_runs": tree_receipt.get("git_head") or _read(TUNE_TREES / "run_info.json")["git"]["head"],
            "tree_tuning": {"dir": str(TUNE), "receipt_sha256": _sha(TUNE / "receipt.json"),
                            "selection_sha256": tree_receipt["selection_sha256"],
                            "tune_predictions_sha256": tree_receipt["files_sha256"]["tune_predictions.pkl"]},
            "network_tuning": {n: {"dir": str(TUNE_SEQ / n), "receipt_sha256": _sha(TUNE_SEQ / n / "receipt.json"),
                                   "tuning_predictions_sha256": _sha(TUNE_SEQ / n / "tuning_predictions.pkl")}
                               for n in NETWORKS},
            "previews_run": {"dir": str(prev_dir), "receipt_sha256": _sha(prev_dir / "receipt.json"),
                             "stage4_previews_sha256": rec["files_sha256"]["stage4_previews.json"]},
            "lock_phase_in_force": _lock_record().get("phase_in_force"),
            "seasons_read": sorted({*split.tune_train, *split.tune_eval}),
            "independent_check": {"ok": not problems, "problems": problems,
                                  "method": "metrics recomputed with scikit-learn from the stored predictions and the "
                                            "2023-24 targets (foul_lock loader); own whole-game bootstrap; selection "
                                            "and step-(b) rules re-applied to the logs; calibration refit with "
                                            "scikit-learn; C re-run with an own permutation loop on the LightGBM "
                                            "booster"}},
        "fold": {"train": list(split.tune_train), "evaluate": list(split.tune_eval), "game_types": gt, **counts,
                 "base_rate_tuning_train": base, "base_log_loss_2023_24": base_loss,
                 "early_stopping_holdout": {"games": tree_holdout[0], "rows": tree_holdout[1],
                                            "non_holdout_games": tree_holdout[2], "non_holdout_rows": tree_holdout[3],
                                            "stream": foul_spec.stream("early_stopping_holdout"),
                                            "shared_by": "all 108 tree configurations and all five networks"}},
        "selection_table": {"rule": "lowest 2023-24 tuning score over all 108; exact ties to HGB, then grid order",
                            "configurations": sel_rows, "withheld": withheld,
                            "winner": {"config_id": winner["config_id"], "family": winner["family"],
                                       "params": winner["params"], "n_star": winner["best_iter"],
                                       "grid_edges": edges},
                            "grid_points_added": 0,
                            "logistic_c_selected": {"C": logistic_c, "grid": c_values, "grid_edge": logistic_edge,
                                                    "rule": "lowest 2023-24 log loss of the all-feature logistic "
                                                            "(analysis F)"},
                            "family_best": {f: {"config_id": best[f]["config_id"], "n_star": best[f]["best_iter"],
                                                "tuning_score": best[f]["tune_logloss"]} for f in best}},
        "calibration_decision": calibration,
        "family_comparison": {
            "probabilities": "raw for every family and network; main shown raw and calibrated (calibration "
                             "none, so identical)",
            "delta": "mean[logloss(model) - logloss(reference)] on 2023-24 rows; negative favours the model",
            "bootstrap": {"stream": foul_spec.stream("tuning_bootstrap"), "resamples": 2000, "games": len(games),
                          "rows": int(len(y)), "interval": "numpy.quantile linear at 0.025 and 0.975",
                          "rng": "default_rng(stream).integers(n_games, size=(2000, n_games)), games sorted by "
                                 "game_id; per draw sum of resampled per-game difference sums / sum of resampled "
                                 "per-game possession counts"},
            "rows": family},
        "network_search": networks,
        "C_permutation_importance": {"model": "chosen tuning refit (lightgbm-024), raw", "rows": int(len(y)),
                                     "stream": foul_spec.stream("permutation_importance", 0),
                                     "repeats": foul_spec.PERMUTATION_REPEATS, "base_log_loss": base_c,
                                     "note": "descriptive: permuting correlated features creates unrealistic rows",
                                     "table": c_rows},
        "pr_curves": {k: {"average_precision": v["average_precision"], "prevalence": v["prevalence"],
                          "points": v["points"], "points_note": v["undeclared_descriptive"]["note"]}
                      for k, v in pr.items()},
        "not_in_this_preview": {
            "A_drop_group_refits": "come from foul_model fit-all (its tuning-fold drop-group refits, "
                                   "tuning_predictions.pkl), which had not run when this preview was made; "
                                   "foul_model previews adds them from the fit-all output",
            "M_learning_curve_2023_24": "come from foul_model fit-all (tuning_curve.json), which had not run when "
                                        "this preview was made; foul_model previews adds them from the fit-all "
                                        "output"},
    }
    (HERE / "tuning_preview.json").write_text(json.dumps(out_json, indent=2) + "\n", encoding="utf-8")
    (HERE / "tuning_preview.md").write_text(_markdown(out_json), encoding="utf-8")
    print(json.dumps({"ok": not problems, "problems": problems}, indent=2))
    return 0 if not problems else 1


def _f(x, d=6):
    return f"{x:.{d}f}"


def _params(p: dict) -> str:
    short = {"learning_rate": "lr", "max_leaf_nodes": "leaves", "num_leaves": "leaves", "min_samples_leaf": "msl",
             "min_child_samples": "mcs", "l2_regularization": "l2", "lambda_l2": "l2", "feature_fraction": "ff"}
    return ", ".join(f"{short.get(k, k)} {v:g}" for k, v in p.items())


def _markdown(o: dict) -> str:
    fold, sel, cal, fam = o["fold"], o["selection_table"], o["calibration_decision"], o["family_comparison"]
    L = []
    L.append("# Stage 4 tuning-fold preview (2023-24)\n")
    L.append("**Tuning fold, not held-out evidence.** Every number here is trained on 2020-21 to 2022-23 and "
             "evaluated on 2023-24 (regular season plus playoffs). 2023-24 is a training season of the final model. "
             "These results select the configuration under the declared rules and preview rankings. They cannot "
             "change the A–P list, the selection rules, the calibration rule or any constant "
             "(spec section 10, *Stage 4 tuning-fold previews*).\n")
    L.append(f"Spec `{o['spec']['spec_id']}` (`{o['spec']['spec_sha256'][:12]}…`), lock phase "
             f"{o['provenance']['lock_phase_in_force']}, runs at commit `{o['provenance']['git_head_of_runs'][:7]}`. "
             f"Independent recomputation: **{'ok' if o['provenance']['independent_check']['ok'] else 'FAILED'}** "
             "(see *Checks*). Machine-readable copy: `tuning_preview.json`.\n")
    L.append("## Fold\n")
    L.append(f"- Tuning-train: {', '.join(fold['train'])}; {fold['tune_train_rows']:,} possessions in "
             f"{fold['tune_train_games']:,} games. Pooled base rate {_f(fold['base_rate_tuning_train'])}.")
    L.append(f"- Evaluation: {', '.join(fold['evaluate'])}; {fold['tune_eval_rows']:,} possessions in "
             f"{fold['tune_eval_games']:,} games. Constant-at-base-rate log loss "
             f"{_f(fold['base_log_loss_2023_24'])} (the McFadden baseline).")
    h = fold["early_stopping_holdout"]
    L.append(f"- Early-stopping holdout: {h['games']} tuning-train games, {h['rows']:,} rows (stream {h['stream']}), "
             f"the same for all 108 tree configurations and the five networks; {h['non_holdout_games']:,} games, "
             f"{h['non_holdout_rows']:,} rows outside it.\n")

    L.append("## Family comparison on 2023-24\n")
    L.append("Raw probabilities. Δ = mean[log loss(model) − log loss(reference)] over the 2023-24 possessions; "
             "negative favours the model. 95% interval: paired whole-game bootstrap, 2,000 resamples of the "
             f"{fam['bootstrap']['games']} games, stream `tuning_bootstrap` = {fam['bootstrap']['stream']}. "
             "McFadden skill is against the 2020-21 to 2022-23 base rate.\n")
    L.append("| model | log loss | McFadden | ROC AUC | PR AUC | Δ log loss vs reference [95% CI] |")
    L.append("|---|---|---|---|---|---|")
    names = {"reference": "reference (plan-stage5 Model A, C = 0.1)",
             "main@raw": "main, raw (LightGBM lightgbm-024)",
             "main@calibrated": "main, calibrated (calibration none: same as raw)",
             "hgb_best": "best HGB (hgb-013)", "lightgbm_best": "best LightGBM (lightgbm-024)",
             "logistic:C=0.01": "all-feature logistic, C = 0.01", "logistic:C=0.1": "all-feature logistic, C = 0.1",
             "logistic:C=1": "all-feature logistic, C = 1"}
    for k, r in fam["rows"].items():
        label = names.get(k, f"network {k} ({o['network_search'][k]['chosen']}, e* {o['network_search'][k]['e_star']})"
                          if k in o["network_search"] else k)
        delta = ("0 (reference)" if k == "reference" else
                 f"{r['delta_log_loss_vs_reference']:+.6f} [{r['delta_interval_95'][0]:+.6f}, "
                 f"{r['delta_interval_95'][1]:+.6f}]")
        L.append(f"| {label} | {_f(r['log_loss'])} | {_f(r['mcfadden'], 5)} | {_f(r['roc_auc'], 5)} | "
                 f"{_f(r['pr_auc'], 5)} | {delta} |")
    L.append("")
    L.append(f"2023-24 prevalence (the PR AUC baseline): {_f(fold['tune_eval_positive_rate'])}.\n")

    L.append("## Selection table (all 108 tree configurations)\n")
    w = sel["winner"]
    L.append(f"Rule: {sel['rule']}. Winner: **{w['config_id']}** ({w['family']}; {_params(w['params'])}; "
             f"n* = {w['n_star']}). Each family's best (kept for analysis F): "
             + ", ".join(f"{f} `{b['config_id']}` (n* {b['n_star']}, {_f(b['tuning_score'])})"
                         for f, b in sel["family_best"].items())
             + f". Withheld configurations: {len(sel['withheld'])}. Configurations that reached the 3,000-iteration "
             f"cap: {sum(bool(r['reached_max_iter']) for r in sel['configurations'])}.\n")
    if w["grid_edges"]:
        L.append("The winner sits at the " + ", ".join(f"{v} declared `{k}`" for k, v in w["grid_edges"].items())
                 + f". The rules add no grid points (added: {sel['grid_points_added']}).\n")
    lc = sel["logistic_c_selected"]
    L.append(f"All-feature logistic (analysis F): C = {lc['C']:g} has the lowest 2023-24 log loss of the declared "
             f"grid {lc['grid']}" + (f" (the {lc['grid_edge']} grid value)" if lc["grid_edge"] else "") + ".\n")
    scores = [r["tuning_score_log_loss_2023_24"] for r in sel["configurations"]]
    L.append(f"Tuning scores span {_f(min(scores))} to {_f(max(scores))} (range {max(scores) - min(scores):.6f}). "
             "n* = 1 + index of the first minimum of the holdout log losses; the tuning score is the 2023-24 log "
             "loss of a refit on all tuning-train rows for exactly n* iterations.\n")
    L.append("| rank | config | family | grid index | params | n* | holdout log loss at n* | 2023-24 tuning score |")
    L.append("|---|---|---|---|---|---|---|---|")
    for r in sel["configurations"]:
        L.append(f"| {r['rank']} | {r['config_id']} | {r['family']} | {r['grid_index']} | {_params(r['params'])} | "
                 f"{r['n_star']} | {_f(r['holdout_log_loss_at_n_star'])} | {_f(r['tuning_score_log_loss_2023_24'])} |")
    L.append("")
    L.append("Abbreviations: lr learning rate; leaves `max_leaf_nodes` (HGB) or `num_leaves` (LightGBM); msl "
             "`min_samples_leaf`; mcs `min_child_samples`; l2 `l2_regularization` or `lambda_l2`; ff "
             "`feature_fraction`.\n")

    L.append("## Calibration decision\n")
    L.append(f"- {cal['fit']}: a = {cal['a']:.5f}, c = {cal['c']:.5f}, b = {cal['b']:.5f}. `era_2024b` covers "
             f"{100 * cal['era_2024b_share']:.1f}% of the 2023-24 rows.")
    L.append(f"- b is {'inside' if not cal['platt'] else 'outside'} [{cal['band'][0]}, {cal['band'][1]}]: "
             f"Platt **{'no' if not cal['platt'] else 'yes'}** (method `{cal['method']}`). (a, b) = "
             f"({cal['a']:.5f}, {cal['b']:.5f}); with no recalibration they define no map.")
    ps = cal["plan_stage5_reported_only"]
    L.append(f"- Reported only, deciding nothing: `plan_stage5` calibration slope {ps['slope']:.4f} (fit intercept "
             f"{ps['slope_fit_intercept']:.4f}), calibration intercept {ps['intercept']:.4f}.\n")

    L.append("## Network searches\n")
    L.append("Step (a): every configuration on the 50% whole-game subsample of the non-holdout tuning-train games, "
             "at most 6 epochs. Step (b): the 2 best step-(a) configurations on all non-holdout tuning-train games, "
             "at most 15 epochs (`nn_features`: step (b) only). Early stopping on the main holdout, patience 2. The "
             "lowest step-(b) 2023-24 log loss fixes the configuration and e*. Configuration keys are "
             "`<arch>_k<K>_l<layers>_h<hidden>`.\n")
    for n, s in o["network_search"].items():
        L.append(f"**{n}**: chosen `{s['chosen']}`, e* = {s['e_star']}.\n")
        L.append("| step | config | train games | epochs run | best epoch | holdout log loss | 2023-24 log loss | "
                 "McFadden |")
        L.append("|---|---|---|---|---|---|---|---|")
        for r in s["search"]:
            mark = " (chosen)" if r["step"] == "b" and r["config"] == s["chosen"] else ""
            L.append(f"| {r['step']} | {r['config']}{mark} | {r['train_games']:,} | {r['epochs_run']} | "
                     f"{r['best_epoch']} | {_f(r['best_holdout_log_loss'])} | {_f(r['log_loss_2023_24'])} | "
                     f"{_f(r['mcfadden_2023_24'], 5)} |")
        L.append("")

    cp = o["C_permutation_importance"]
    L.append("## C. Grouped permutation importance on 2023-24\n")
    L.append(f"Chosen tuning refit, raw probabilities; each main group's columns permuted jointly, "
             f"{cp['repeats']} repeats, stream `permutation_importance` k = 0 = {cp['stream']}. Mean log-loss "
             f"increase over the unpermuted {_f(cp['base_log_loss'])}. {cp['note'].capitalize()}.\n")
    L.append("| group | columns | mean log-loss increase |")
    L.append("|---|---|---|")
    for r in cp["table"]:
        L.append(f"| {r['group']} | {len(r['columns'])} | {r['mean_log_loss_increase']:.6f} |")
    L.append("")

    L.append("## Precision-recall curves on 2023-24\n")
    pr = o["pr_curves"]
    L.append(f"Average precision: chosen tuning refit {_f(pr['main_tuning_refit_raw']['average_precision'], 5)}, "
             f"reference {_f(pr['reference']['average_precision'], 5)}; prevalence "
             f"{_f(pr['reference']['prevalence'], 5)}. The full curves (101 quantile thresholds each, a fixed code "
             "choice) are in `tuning_preview.json`. Selected points:\n")
    L.append("| curve | quantile step | threshold | recall | precision |")
    L.append("|---|---|---|---|---|")
    for key, label in (("main_tuning_refit_raw", "chosen tuning refit"), ("reference", "reference")):
        pts = pr[key]["points"]
        for i in (0, 25, 50, 75, 90, 95, 99):
            if i < len(pts):
                p = pts[i]
                L.append(f"| {label} | {i} | {p['threshold']:.4f} | {p['recall']:.4f} | {p['precision']:.4f} |")
    L.append("")

    L.append("## Not in this preview\n")
    for k, v in o["not_in_this_preview"].items():
        L.append(f"- {k}: {v}.")
    L.append("")
    chk = o["provenance"]["independent_check"]
    L.append("## Checks\n")
    L.append(f"- {chk['method']}.")
    L.append(f"- Result: {'ok, no problems' if chk['ok'] else 'problems: ' + '; '.join(chk['problems'])}.")
    L.append(f"- Calibration: scikit-learn unpenalized refit differs from `foul_spec.calibration_fit` by at most "
             f"{cal['independent_check']['max_abs_diff']:.1e}.")
    L.append(f"- Inputs: tree tuning receipt `{o['provenance']['tree_tuning']['receipt_sha256'][:12]}…`; network "
             "receipts " + ", ".join(f"{n} `{v['receipt_sha256'][:12]}…`" for n, v in
                                     o["provenance"]["network_tuning"].items())
             + f"; previews run receipt `{o['provenance']['previews_run']['receipt_sha256'][:12]}…`.")
    L.append(f"- Seasons read: {', '.join(o['provenance']['seasons_read'])} only (2024-25 and 2025-26 stay "
             "locked).")
    L.append("- Regenerate: `research/foul_predictors_2026_12_11/stage4/make_tuning_preview.py compute|report "
             "output/foul-study/stage4/tuning_preview`.\n")
    return "\n".join(L)


def main() -> int:
    foul_guard.install()
    if len(sys.argv) != 3 or sys.argv[1] not in ("compute", "report"):
        raise SystemExit("usage: make_tuning_preview.py compute|report OUTDIR")
    return compute(Path(sys.argv[2])) if sys.argv[1] == "compute" else report(Path(sys.argv[2]))


if __name__ == "__main__":
    sys.exit(main())
