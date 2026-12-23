"""Post hoc check of the published study: how much of each model's result rests on the missing-stealer rows?

When a foul follows an in-bounds bad pass or lost ball at once, the feed usually names no stealer, and v1 then calls the
turnover dead. The sequence networks also see that event, and ``p_drop:possession_start`` is v1's model without that input. Those rows (``prev_end_v2 != prev_end``) hint at the coming foul,
so the stored forecasts of v1 are compared here on all rows and without them. Nothing is refitted and no study output
changes. Read-only on two seasons that were scored before.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import event_history
import harness as h
import numpy as np
import pandas as pd

from whistle_research import foul_eval

STAGE5 = h.ROOT / "output/foul-study/stage5"
PAIRS = (("p_nn_fused_gru", "p_nn_features"), ("p_nn_fused_transformer", "p_nn_features"), ("p_main@raw", "p_reference"),
         ("p_nn_fused_gru", "p_main@raw"), ("p_nn_fused_transformer", "p_main@raw"), ("p_seq_only_gru", "p_reference"),
         ("p_seq_only_transformer", "p_reference"), ("p_drop:possession_start", "p_main@raw"))
MODELS = ("p_reference", "p_main", "p_nn_features", "p_nn_fused_gru", "p_nn_fused_transformer", "p_seq_only_gru", "p_seq_only_transformer")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("this output exists; choose a new one")
    base = h.load(h.DEV_SEASONS)["y_any"].mean()
    out = []
    for season in h.TEST_SEASONS:
        table = h.load((season,), allow_test=True)
        ending = event_history.build(table, (season,), allow_test=True)["prev_end_v2"]
        stored = table[["game_id", "possession_number"]].merge(pd.read_pickle(STAGE5 / season / "predictions.pkl"),
                                                               on=["game_id", "possession_number"], how="left", validate="one_to_one")
        y, odd, games = table["y_any"].to_numpy(), (ending != table["prev_end"]).to_numpy(), table["game_id"].to_numpy()
        row = {"season": season, "possessions": int(len(y)), "rows": int(odd.sum()), "foul_rate_there": float(y[odd].mean()),
               "foul_rate": float(y.mean()), "skill": {}, "pairs": []}
        for name in MODELS:
            p = stored[name].to_numpy()
            row["skill"][name] = {k: {"skill": h.skill(y[use], p[use], base), "roc_auc": foul_eval.roc_auc(y[use], p[use]),
                                      "pr_auc": foul_eval.pr_auc(y[use], p[use])} for k, use in (("all", odd | ~odd), ("without", ~odd))}
        for new, old in PAIRS:
            a, b = stored[new].to_numpy(), stored[old].to_numpy()
            d = h.logloss(y, a) - h.logloss(y, b)
            row["pairs"].append({"model": new, "versus": old, "all": h.paired(y, a, b, games),
                                 "without": h.paired(y[~odd], a[~odd], b[~odd], games[~odd]),
                                 "share_from_these_rows": float(d[odd].sum() / d.sum())})
            print(season, new, "-", old, np.round(row["pairs"][-1]["all"], 6), "without", np.round(row["pairs"][-1]["without"], 6), flush=True)
        out.append(row)
    args.output.write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
