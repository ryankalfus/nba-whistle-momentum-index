"""Personal fouls of every player as each game goes on, for lineups the study's prefix rule leaves unknown.

One row per personal foul: it counts from possession ``from_poss`` on, the first one that starts after the foul. The
archives are parsed once and stored through ``foul_lock``, development and test seasons in separate tables.
"""

from __future__ import annotations

import json
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor

import harness as h
import numpy as np
import pandas as pd
import players

from whistle_research import foul_archives, foul_guard, foul_lock, foul_parser, foul_state, reconcile

DIRECTORY = h.ROOT / "output/foul-study/v2/personal_fouls_v1"
TABLES = {"personal_fouls_dev": h.DEV_SEASONS, "personal_fouls_test": h.TEST_SEASONS}
PAD_PER_ROW = 64                                    # bytes per stored row (foul_lock pads files to a fixed size)
TROUBLE = {1: 2, 2: 3, 3: 4}                        # personal fouls that count as trouble, by period; then 5


def _archive(name: str) -> list:
    entry = foul_archives.ARCHIVES[name]
    source = next(e for e in json.loads((h.ROOT / entry["manifest"]).read_text()) if e["file"] == name)
    meta, rows = players._metadata((entry["season"],)), []
    with reconcile.verified_snapshot(h.ROOT / entry["cache"] / name, source["bytes"], source["sha256"]) as stream:
        for gid, actions, _, _ in reconcile.archive_games(stream):
            m = meta.get(gid)
            if m is None:
                continue
            try:
                game = foul_parser.reconstruct_game(foul_state.PARSER, actions, gid, {"home": m["home_tricode"],
                                                    "away": m["away_tricode"]}, m["archive_sha256"])
            except (KeyError, TypeError, ValueError):       # not reconstructable: not a study game either
                continue
            position = {e.action_number: i for i, e in enumerate(game.events)}
            starts, counts = [position[p.start_action_number] for p in game.possessions], {}
            for i, event in enumerate(game.events):
                k = bisect_right(starts, i)
                if event.kind == "foul" and k < len(starts):
                    who = foul_state.update_personal_fouls(counts, event, json.loads(event.raw_json))
                    if who is not None:
                        rows.append((gid, m["season"], who, game.possessions[k].possession_number))
    return rows


def write(seasons, *, allow_test=False, workers=2) -> None:
    h._check(seasons, allow_test)
    for table, group in TABLES.items():
        names = [n for n, e in foul_archives.ARCHIVES.items() if e["season"] in group and e["season"] in seasons]
        if names:
            with ProcessPoolExecutor(workers, initializer=foul_guard.install) as pool:
                rows = [r for part in pool.map(_archive, names) for r in part]
            foul_lock.write_locked_frame(pd.DataFrame(rows, columns=["game_id", "season", "person_id", "from_poss"]),
                                         DIRECTORY, table, pad_per_row=PAD_PER_ROW)
            print(table, len(rows), "personal fouls")


def before(frame, people, *, allow_test=False):
    """Personal fouls of each listed player (rows of five ids) before each possession of ``frame``."""
    parts = [h.load_table(DIRECTORY, t, [s for s in group if s in set(frame["season"])], allow_test=allow_test)
             for t, group in TABLES.items() if set(group) & set(frame["season"])]
    events = pd.concat(parts, ignore_index=True)
    games, _ = pd.factorize(pd.concat([frame["game_id"], events["game_id"]]).astype(str))
    here, there = games[:len(frame)].astype(np.int64), games[len(frame):].astype(np.int64)
    key = np.sort((there * 10**8 + events["person_id"].to_numpy(np.int64)) * 1000 + events["from_poss"].to_numpy(np.int64))
    base = (here[:, None] * 10**8 + people) * 1000
    upto = np.searchsorted(key, base + frame["possession_number"].to_numpy(np.int64)[:, None], "right")
    return upto - np.searchsorted(key, base, "left")


def trouble(frame, five, *, allow_test=False) -> pd.DataFrame:
    """The foul-trouble columns for given lineups (defense, offense); missing where a lineup is unknown."""
    limit, out = frame["period"].map(TROUBLE).fillna(5).to_numpy()[:, None], {}
    for side, ids in zip(("def", "off"), five):
        known, fouls = (ids > 0).all(1), before(frame, ids, allow_test=allow_test)
        out[f"{side}_max_pf"] = np.where(known, fouls.max(1), np.nan)
        out[f"{side}_in_trouble"] = np.where(known, (fouls >= limit).sum(1), np.nan)
        if side == "def":
            out["def_sum_pf"] = np.where(known, fouls.sum(1), np.nan)
    return pd.DataFrame(out, index=frame.index)


if __name__ == "__main__":
    write(h.DEV_SEASONS)
