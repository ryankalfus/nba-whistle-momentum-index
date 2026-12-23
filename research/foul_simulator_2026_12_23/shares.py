"""Who commits and who draws a foul, given that one is called: a five-way conditional logit on prior rates.

utility = a * log(shrunk prior rate) + b[personal fouls so far]. Fitted on development seasons with 2023-24 held out,
then compared with equal shares (log 5 = 1.6094). Uses the first counted foul of each possession.
"""

from __future__ import annotations

import harness as h
import numpy as np
import pandas as pd
import personal_fouls
from scipy.optimize import minimize


def rates_by_date(player_game, players, dates, numerator, denominator, k=300.0):
    """The shrunk rate of each (row, slot) player from strictly earlier dates (``foul_features`` definition)."""
    pg = player_game.sort_values("date")
    days = np.unique(np.concatenate([pg["date"].astype(str).unique(), np.unique(dates)]))
    d = np.searchsorted(days, pg["date"].astype(str))
    league_n, league_d = (np.concatenate([[0], np.cumsum(np.bincount(d, pg[c], len(days)))]) for c in (numerator, denominator))
    person = pg["person_id"].to_numpy(np.int64)
    order = np.lexsort((d, person))
    key = person[order] * 10**5 + d[order]
    num, den = (np.concatenate([[0], np.cumsum(pg[c].to_numpy(float)[order])]) for c in (numerator, denominator))
    row_day = np.searchsorted(days, dates)[:, None]
    hi, lo = np.searchsorted(key, players * 10**5 + row_day, "left"), np.searchsorted(key, players * 10**5, "left")
    league = (league_n / np.maximum(league_d, 1))[row_day]
    return (num[hi] - num[lo] + k * league) / (den[hi] - den[lo] + k)


def fit(rate, pf, pick):
    """(a, b[0..5]) by maximum likelihood; b[0] = 0."""
    log_rate, pf = np.log(rate), np.minimum(pf, 5)

    def loss(w):
        u = w[0] * log_rate + np.concatenate([[0], w[1:]])[pf]
        u -= u.max(1, keepdims=True)
        p = np.exp(u)
        p /= p.sum(1, keepdims=True)
        return -np.log(p[np.arange(len(pick)), pick]).mean()
    return minimize(loss, np.r_[1.0, np.zeros(5)], method="BFGS").x, loss


def data(seasons, side, allow_test=False):
    state = h.load_table(h.STATE_DIR, "state", seasons, allow_test=allow_test)
    from whistle_research import foul_lock
    targets = foul_lock.load_targets(h.STATE_DIR, list(seasons), h.PURPOSE)
    if not (state[["game_id", "possession_number"]].to_numpy() == targets[["game_id", "possession_number"]].to_numpy()).all():
        raise RuntimeError("state and targets are not aligned")
    who = targets["fouler_ids" if side == "def" else "drawer_ids"]
    keep = (state[f"{side}_lineup_known"] == 1).to_numpy() & (targets["n_counted"] > 0).to_numpy()
    state, first = state[keep], who[keep].map(lambda ids: ids[0] or -1).to_numpy(np.int64)
    players = np.array(state[f"{side}_players"].tolist(), np.int64)
    hit = players == first[:, None]
    on = hit.any(1)
    return state[on], players[on], hit[on].argmax(1), personal_fouls.before(state[on], players[on], allow_test=allow_test)


def weights(seasons=h.DEV_SEASONS) -> dict:
    """The page's weights, fitted on development seasons after the first (which has no earlier rates)."""
    pg, out = h.load_table(h.STATE_DIR, "player_game", seasons), {}
    for name, side, num, den in (("commit", "def", "fouls_committed", "def_poss"), ("draw", "off", "fouls_drawn", "off_poss")):
        state, players, pick, pf = data(seasons, side)
        rate = rates_by_date(pg, players, state["date"].astype(str).to_numpy(), num, den)
        keep = (state["season"] != seasons[0]).to_numpy()
        w, _ = fit(rate[keep], pf[keep], pick[keep])
        out[name] = {"log_rate": round(float(w[0]), 4), "pf": [0.0, *(round(float(v), 4) for v in w[1:])]}
    return out


def main():
    seasons = h.DEV_SEASONS
    pg = h.load_table(h.STATE_DIR, "player_game", seasons)
    for side, num, den in (("def", "fouls_committed", "def_poss"), ("off", "fouls_drawn", "off_poss")):
        state, players, pick, pf = data(seasons, side)
        rate = rates_by_date(pg, players, state["date"].astype(str).to_numpy(), num, den)
        held = (state["season"] == "2023-24").to_numpy()
        first = (state["season"] == "2020-21").to_numpy()
        w, _ = fit(rate[~held & ~first], pf[~held & ~first], pick[~held & ~first])
        _, loss = fit(rate[held], pf[held], pick[held])
        u = w[0] * np.log(rate[held]) + np.r_[0, w[1:]][np.minimum(pf[held], 5)]
        order = np.argsort(-u, 1)
        p = np.exp(u - u.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        table = pd.DataFrame({"p": p.ravel(), "y": (np.arange(5) == pick[held][:, None]).ravel()})
        print(side, "weights", w.round(3), f"held-out log loss {loss(w):.4f} vs equal {np.log(5):.4f}; rate only "
              f"{loss(np.r_[1, np.zeros(5)]):.4f}; first choice right {(order[:, 0] == pick[held]).mean():.3f}, rows {held.sum()}")
        print(table.groupby(pd.qcut(table.p, 8))[["p", "y"]].mean().round(3).to_string())


if __name__ == "__main__":
    main()
