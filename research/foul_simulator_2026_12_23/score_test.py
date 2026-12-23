"""The one retrospective scoring of `foul-predictor-v2` on 2024-25 and 2025-26, as declared in docs/FOUL_FORECAST.md.

    score_test.py --output research/foul_simulator_2026_12_23/scoring
    score_test.py --output DIR --rehearse       the same steps on 2022-23 and 2023-24, with a stand-in for v1's forecasts

Runs once: it refuses an existing output, uncommitted changes to the specification or the code, and a commit that is not
on ``origin``. Tables are built and models fitted first; ``started.json`` marks the moment before the first forecast of a
scored season, and from then on nothing can be run again. Both seasons were scored by v1 before, so this is a descriptive check of a model chosen on 2020-21 to
2023-24 only. No choice depends on it.

Every model is fitted on ``forecast_model.page_view`` rows. Both views are paired with v1's stored forecasts.

* ``study``: fitted on 2020-21 to 2023-24, scored on the study's own rows with ratings refreshed daily.
* ``page``: how the page works. Fitted on every earlier season, ratings frozen before the season began, lineups and
  personal fouls as a live feed shows them.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess

import forecast_model as fm
import harness as h
import numpy as np
import pandas as pd
import personal_fouls
import players
from scipy.stats import rankdata

HERE = Path(__file__).resolve().parent
BOUND = [str(HERE.relative_to(h.ROOT)), "docs/FOUL_FORECAST.md"]
V1 = h.ROOT / "output/foul-study/stage5"
BANDS = (0, .10, .15, .20, .30, .50, 1)
BINS = 10


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=h.ROOT, check=True, capture_output=True, text=True).stdout.strip()


def frozen_commit() -> str:
    """The pushed commit that holds the specification and the code, or an error."""
    if dirty := git("status", "--porcelain", "--untracked-files=all", "--", *BOUND):
        raise SystemExit(f"commit the specification and the code first:\n{dirty}")
    commit = git("rev-parse", "HEAD")
    if not git("branch", "-r", "--contains", commit):
        raise SystemExit("push the commit first")
    return commit


def auc(y, p) -> float:
    rank, positive = rankdata(p), y == 1
    return float((rank[positive].sum() - positive.sum() * (positive.sum() + 1) / 2) / (positive.sum() * (~positive).sum()))


def skill_interval(y, p, base, games, draws=2000) -> list:
    """95% whole-game bootstrap interval of the skill."""
    codes, _ = pd.factorize(np.asarray(games))
    model, flat = np.bincount(codes, h.logloss(y, p)), np.bincount(codes, h.logloss(y, np.full(len(y), base)))
    pick = np.random.default_rng(h.SEED).integers(0, len(model), (draws, len(model)))
    return [float(v) for v in np.quantile(1 - model[pick].sum(1) / flat[pick].sum(1), (.025, .975))]


def groups(y, p, labels) -> list:
    t = pd.DataFrame({"p": p, "y": y, "g": labels}).groupby("g", observed=True).agg(p=("p", "mean"), y=("y", "mean"), n=("y", "size"))
    return [{"p": round(float(r.p), 5), "y": round(float(r.y), 5), "n": int(r.n)} for r in t.itertuples()]


def report(season, y, p, base, games, old=None) -> dict:
    out = {"season": season, "possessions": int(len(y)), "games": int(pd.Series(games).nunique()), "training_base_rate": float(base),
           "foul_rate": float(y.mean()), "mean_forecast": float(p.mean()), "log_loss": float(h.logloss(y, p).mean()),
           "skill": h.skill(y, p, base), "skill_ci95": skill_interval(y, p, base, games), "auc": auc(y, p),
           "deciles": groups(y, p, pd.qcut(p, BINS, labels=False, duplicates="drop")),
           "bands": groups(y, p, np.digitize(p, BANDS[1:-1]))}
    if old is not None:
        out["v1_skill"] = h.skill(y, old, base)
        out["log_loss_minus_v1"] = dict(zip(("mean", "lo", "hi"), h.paired(y, p, old, games)))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--rehearse", action="store_true")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("scored already; the scoring runs once")
    first, last = (h.DEV_SEASONS[:2], h.DEV_SEASONS[2:]) if args.rehearse else (h.DEV_SEASONS, h.TEST_SEASONS)
    commit = "rehearsal" if args.rehearse else frozen_commit()

    # Everything that can fail for a technical reason comes before the mark.
    allow = {"allow_test": not args.rehearse}
    if not args.rehearse and not (players.HISTORY_DIR / "locked/possessions_test").exists():
        players.write_history(h.TEST_SEASONS, **allow)
    if not args.rehearse and not (personal_fouls.DIRECTORY / "locked/personal_fouls_test").exists():
        personal_fouls.write(h.TEST_SEASONS, **allow)
    seasons = (*first, *last)
    table = fm.frame(seasons, **allow)
    page = fm.page_view(table, seasons, **allow)
    dev = table["season"].isin(first).to_numpy()
    stored = {}
    for season in last:
        rows = table["season"] == season
        old = table.loc[rows, fm.KEYS].assign(p_main=.17, p_y_shooting=.1) if args.rehearse else pd.read_pickle(
            V1 / season / "predictions.pkl")
        stored[season] = table.loc[rows, fm.KEYS].merge(old, on=fm.KEYS, how="left", validate="one_to_one")
        if stored[season][["p_main", "p_y_shooting"]].isna().any().any():
            raise RuntimeError(f"{season}: v1's stored forecasts do not cover the same possessions")
    study = fm.fit(page[dev], threads=args.threads)
    latest = {last[0]: study, last[1]: fm.fit(page[(table["season"] < last[1]).to_numpy()], threads=args.threads)}

    started = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    args.output.mkdir(parents=True)
    (args.output / "started.json").write_text(json.dumps({"commit": commit, "started_at_utc": started}) + "\n")
    result = {"version": fm.VERSION, "commit": commit, "started_at_utc": started, "study": [], "page": [], "study_shooting": [],
              "page_shooting": []}
    for season in last:
        rows, train = (table["season"] == season).to_numpy(), (table["season"] < season).to_numpy()
        for name, models, x, fitted in (("study", study, table[rows], dev), ("page", latest[season], page[rows], train)):
            p, q = (fm.predict(models, x, head, threads=args.threads) for head in ("any", "shooting_given_foul"))
            for key, target, forecast, v1 in ((name, "y_any", p, "p_main"), (f"{name}_shooting", "y_shooting", p * q, "p_y_shooting")):
                y = x[target].to_numpy()
                result[key].append(report(season, y, forecast, table.loc[fitted, target].mean(), x["game_id"].to_numpy(),
                                          stored[season][v1].to_numpy()))
                r = result[key][-1]
                print(f"{key:15s} {season} skill {r['skill']:.4f} {np.round(r['skill_ci95'], 4)} v1 {r['v1_skill']:.4f} "
                      f"log loss minus v1 {r['log_loss_minus_v1']['mean']:+.6f} observed/forecast {r['foul_rate'] / r['mean_forecast']:.3f}", flush=True)
        if season == last[-1]:
            result["completed_at_utc"] = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
        (args.output / "results.json").write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
