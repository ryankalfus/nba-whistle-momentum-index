"""Player, team and crew foul effects for `foul-predictor-v2` (family "players").

One additive model explains whether a possession has a counted defensive foul from its context, its ten
players, its two teams and its three officials: a ridge regression, solved again before every played date
from possessions of strictly earlier dates, with older possessions down-weighted (half-life 365 days).

* History: every reconstructed possession of every game in the raw archives, including the ~40% of games the
  study's whole-game quality filter excludes (single flagged possessions are dropped). ``write_history``
  parses the archives once and stores the rows through ``foul_lock``.
* Every effect is relative to average and shrunk: defenders, teams and officials toward 0; an offensive player
  toward half of his own shrunk rate of fouls drawn per on-court possession minus the league's rate. A player,
  team or official without history has effect 0.

``build(frame, seasons)`` returns, in foul probability per possession relative to average:

======================  =================================================================================
matchup_effect          Sum of all effects below that apply to the possession: both lineups (the team's
                        typical-lineup effect where a lineup is unknown), both teams, the crew (0 when
                        unknown). Never missing. The recommended feature, with a +1 monotone constraint.
def_lineup_effect       Sum of the five defenders' effects; NaN when the defensive lineup is unknown.
off_lineup_effect       Sum of the five offensive players' effects; NaN when that lineup is unknown.
def_team_effect         Defending team's effect beyond its players.
off_team_effect         Offense's team effect beyond its players.
crew_effect             Sum of the three officials' effects; NaN when the crew is unknown.
def_typical_effect      Defense's average lineup effect: its players' effects weighted by their share of the
                        team's possessions in earlier games (half-life 20 days).
off_typical_effect      The same for the offense.
======================  =================================================================================

Availability: lineups are the study's prefix lineups (events before the possession's start event); teams and
crew are known before tip-off; every effect uses only possessions of strictly earlier dates, so same-date
games never see each other and no value depends on the row's own game.

Simulator: the user picks players, teams and officials; ``effect_tables`` gives each one's latest effect and
the features are sums of them. No lineup typed: the team's typical effect. No crew typed: 0.
"""

from __future__ import annotations

import csv
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [p for p in (str(ROOT / "src"), str(Path(__file__).resolve().parent)) if p not in sys.path]

import harness as h  # noqa: E402  (installs foul_guard first)
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import scipy.linalg  # noqa: E402
import scipy.sparse as sp  # noqa: E402

from whistle_research import foul_archives, foul_guard, foul_lock, foul_parser, foul_state, reconcile  # noqa: E402

METADATA = ROOT / "output/foul-study/stage1/metadata_v2/games.csv"
HISTORY_DIR = ROOT / "output/foul-study/v2/players/history_v1"
FEATURES = ("matchup_effect", "def_lineup_effect", "off_lineup_effect", "def_team_effect", "off_team_effect", "crew_effect",
            "def_typical_effect", "off_typical_effect")
HALF_LIFE = 365.0                                   # days, for the ridge and for the own drawn-foul rates
PAD_PER_ROW = 512                                   # bytes per stored row (foul_lock pads files to a fixed size)
TYPICAL_HALF_LIFE = 20.0                            # days, for the players' shares of their team's possessions
RIDGE = {"context": 10.0, "player": 3000.0, "team": 3000.0, "official": 10000.0}   # possessions
K_OWN = 150.0                                       # drawn-rate pseudo-count, on-court possessions
OWN_WEIGHT = 0.5                                    # offensive prior mean = OWN_WEIGHT x (own drawn rate - league's)
DEF, OFF = [f"d{i}" for i in range(5)], [f"o{i}" for i in range(5)]
COLUMNS = ["game_id", "season", "date", "possession_number", "playoff", "period", "clock", "margin", "team_fouls",
           "def_team", "off_team", "home_defense", *DEF, *OFF, "flagged", "n_fouls",
           "drawer1", "drawer2"]


# --- history: one row per possession of every archive game ---------------------------------------------------

def _metadata(seasons) -> dict:
    with open(METADATA, encoding="utf-8-sig") as stream:
        return {r["game_id"]: r for r in csv.DictReader(stream) if r["season"] in seasons}


def _game_rows(gid, actions, meta) -> list[tuple]:
    home, away = int(meta["home_team_id"]), int(meta["away_team_id"])
    game = foul_parser.reconstruct_game(foul_state.PARSER, actions, gid, {"home": meta["home_tricode"],
                                        "away": meta["away_tricode"]}, meta["archive_sha256"])
    position = {e.action_number: i for i, e in enumerate(game.events)}
    anchors = [foul_state.Anchor(p.possession_number, position[p.start_action_number], p.period, p.offense_team_id,
                                 p.defense_team_id) for p in game.possessions]
    rows = []
    for p, lineup in zip(game.possessions, foul_state.retrospective_lineups(game.events, anchors, home, away)):
        s, unknown = p.start_state, (-1,) * 5
        margin = None if s.home_score is None or s.away_score is None else (
            (s.home_score - s.away_score) * (1 if p.offense_team_id == home else -1))
        drawers = [foul_state._person(json.loads(game.events[position[a]].raw_json).get("foulDrawnPersonId")) or -1
                   for a in p.counted_foul_action_numbers[:2]]
        rows.append((gid, meta["season"], meta["date"], p.possession_number, int(meta["game_type"] == "playoffs"),
                     p.period, s.clock, margin, s.defense_counted_fouls, p.defense_team_id, p.offense_team_id,
                     int(p.defense_team_id == home), *(lineup[p.defense_team_id] or unknown),
                     *(lineup[p.offense_team_id] or unknown), p.foul_indicator is None,
                     len(p.counted_foul_action_numbers), *(drawers + [-1] * 2)[:2]))
    return rows


def _archive_rows(archive: str) -> tuple[list, list]:
    entry = foul_archives.ARCHIVES[archive]
    source = next(e for e in json.loads((ROOT / entry["manifest"]).read_text()) if e["file"] == archive)
    meta, rows, failed = _metadata((entry["season"],)), [], []
    with reconcile.verified_snapshot(ROOT / entry["cache"] / archive, source["bytes"], source["sha256"]) as stream:
        for gid, actions, _, _ in reconcile.archive_games(stream):
            try:
                rows += _game_rows(gid, actions, meta[gid])
            except (KeyError, TypeError, ValueError) as exc:   # not reconstructable: no history from this game
                failed.append((gid, f"{type(exc).__name__}: {exc}"))
    return rows, failed


def _tables(seasons) -> dict:
    """{table: its seasons}: development and test seasons are stored (and unlocked) separately."""
    split = {"possessions_dev": h.DEV_SEASONS, "possessions_test": h.TEST_SEASONS}
    return {t: tuple(s for s in group if s in seasons) for t, group in split.items() if set(group) & set(seasons)}


def write_history(seasons=h.DEV_SEASONS, *, allow_test=False, workers=4) -> None:
    """Parse the archives of ``seasons`` once and store their possessions through ``foul_lock`` (about 1 minute)."""
    h._check(seasons, allow_test)
    for table, group in _tables(seasons).items():
        names = [n for n, e in foul_archives.ARCHIVES.items() if e["season"] in group]
        with ProcessPoolExecutor(workers, initializer=foul_guard.install) as pool:
            parts = list(pool.map(_archive_rows, names))
        rows = pd.DataFrame([r for part, _ in parts for r in part], columns=COLUMNS)
        foul_lock.write_locked_frame(rows, HISTORY_DIR, table, pad_per_row=PAD_PER_ROW)
        failed = sorted(g for _, part in parts for g, _ in part)
        print(table, rows["game_id"].nunique(), "games,", len(rows), "possessions; games not reconstructable:", failed)


def load_history(seasons, *, allow_test=False) -> pd.DataFrame:
    parts = [h.load_table(HISTORY_DIR, t, group, allow_test=allow_test) for t, group in _tables(seasons).items()]
    return pd.concat(parts, ignore_index=True).sort_values(["date", "game_id", "possession_number"], kind="stable",
                                                           ignore_index=True)


# --- the ridge -----------------------------------------------------------------------------------------------

def _context(p: pd.DataFrame) -> np.ndarray:
    """Coarse possession-start context, so that closers or bench units are not credited with their situations."""
    period, clock = p["period"].clip(upper=5).to_numpy(), p["clock"].fillna(360).to_numpy(float)
    margin, fouls = p["margin"].fillna(0).to_numpy(float), p["team_fouls"].fillna(0).clip(upper=8).to_numpy(int)
    late = (period >= 4) & (clock <= 180)
    columns = [np.ones(len(p)), *(period == k for k in (2, 3, 4, 5)), *(fouls == k for k in range(1, 9)),
               (clock <= 120) & (fouls >= 2), *(clock <= b for b in (24, 60, 120, 180, 360))]
    for b in (24, 60, 120, 180):                    # defense trailing late: intentional fouls
        columns += [late & (clock <= b) & (margin > 0) & (margin <= 6), late & (clock <= b) & (margin > 6) & (margin <= 12)]
    columns += [late & (np.abs(margin) > 12), np.abs(margin) > 20, margin.clip(-25, 25) / 10, p["playoff"],
                p["home_defense"]]
    return np.column_stack([np.asarray(c, float) for c in columns])


def _index(ids, known) -> np.ndarray:
    """Positions of ``ids`` in the sorted array ``known``; -1 where missing or not there."""
    ids = np.asarray(ids, dtype=np.int64)
    at = np.searchsorted(known, ids).clip(0, len(known) - 1)
    return np.where((ids > 0) & (known[at] == ids), at, -1)


def _indicator(index, n) -> sp.csr_matrix:
    keep = index.ravel() >= 0
    rows = np.repeat(np.arange(len(index)), index.shape[1])[keep]
    return sp.csr_matrix((np.ones(keep.sum()), (rows, index.ravel()[keep])), shape=(len(index), n))


def _crews(game_ids, crews) -> np.ndarray:
    codes, unique = pd.factorize(np.asarray(game_ids))
    return np.array([crews.get(g, (-1, -1, -1)) for g in unique], dtype=np.int64)[codes]


def effects(history: pd.DataFrame, dates, crews: dict) -> tuple[np.ndarray, dict]:
    """Effects before each of ``dates`` (sorted ISO strings): (array [date, parameter], {block: (offset, ids)})."""
    p = history[~history["flagged"].astype(bool) & (history["d0"] > 0) & (history["o0"] > 0)].reset_index(drop=True)
    officials = _crews(p["game_id"], crews)
    players, teams = np.unique(p[DEF + OFF]), np.unique(p[["def_team", "off_team"]])
    refs = np.unique(officials[officials > 0])
    d, o = _index(p[DEF], players), _index(p[OFF], players)
    context = _context(p)
    x = sp.hstack([sp.csr_matrix(context), _indicator(d, len(players)), _indicator(o, len(players)),
                   _indicator(_index(p[["def_team"]], teams), len(teams)),
                   _indicator(_index(p[["off_team"]], teams), len(teams)), _indicator(_index(officials, refs), len(refs))],
                  format="csr")
    y = (p["n_fouls"] > 0).to_numpy(float)
    sizes = [context.shape[1], len(players), len(players), len(teams), len(teams), len(refs)]
    start = np.cumsum([0, *sizes])
    penalty = np.repeat([RIDGE[k] for k in ("context", "player", "player", "team", "team", "official")], sizes)
    drawn = sum(_indicator(np.where(o == _index(p[c], players)[:, None], o, -1), len(players))
                for c in ("drawer1", "drawer2"))             # fouls drawn by on-court offensive players
    n, off = x.shape[1], slice(start[2], start[3])
    gram, xy, own = np.zeros((n, n)), np.zeros(n), np.zeros(len(players))
    out = np.zeros((len(dates), n), dtype=np.float32)
    played, row_date = np.unique(p["date"].astype(str)), p["date"].astype(str).to_numpy()
    first, last = np.searchsorted(row_date, played), np.searchsorted(row_date, played, side="right")
    todo, now = 0, None
    for day in sorted(set(played) | set(dates)):
        ordinal = pd.Timestamp(day).toordinal()
        if now is not None:
            decay = 0.5 ** ((ordinal - now) / HALF_LIFE)
            gram, xy, own = gram * decay, xy * decay, own * decay
        now = ordinal
        if todo < len(dates) and dates[todo] == day:             # solved before this date's games are added
            seen = np.flatnonzero(np.diag(gram) > 0)
            if len(seen):
                mean, on = np.zeros(n), np.diag(gram)[off]       # on: decayed offensive possessions on court
                league = own.sum() / on.sum()
                mean[off] = OWN_WEIGHT * ((own + K_OWN * league) / (on + K_OWN) - league)
                a = gram[np.ix_(seen, seen)]
                b = xy[seen] - a @ mean[seen]
                a[np.diag_indices(len(seen))] += penalty[seen]
                out[todo, seen] = mean[seen] + scipy.linalg.solve(a, b, assume_a="pos", overwrite_a=True)
            todo += 1
        i = np.searchsorted(played, day)
        if i < len(played) and played[i] == day:
            rows = slice(first[i], last[i])
            block = x[rows]
            g = (block.T @ block).tocoo()
            gram[g.row, g.col] += g.data
            xy += block.T @ y[rows]
            own += np.asarray(drawn[rows].sum(0)).ravel()
    names = ("def_player", "off_player", "def_team", "off_team", "official")
    return out, {name: (int(start[1 + j]), ids) for j, (name, ids) in enumerate(zip(names, (players, players, teams, teams,
                                                                                           refs)))}


def typical(history: pd.DataFrame, dates, table, blocks) -> dict:
    """{"def": array [date, team], "off": ...}: average lineup effect of each team before each date."""
    p = history[~history["flagged"].astype(bool)]
    played, at = np.unique(p["date"].astype(str), return_inverse=True)
    out = {}
    for side, columns in (("def", DEF), ("off", OFF)):
        (offset, players), (_, teams) = blocks[f"{side}_player"], blocks[f"{side}_team"]
        lineup, team = _index(p[columns], players), _index(p[[f"{side}_team"]], teams)
        size, keep = len(teams) * len(players), (lineup >= 0) & (team >= 0)
        cell = (team * len(players) + lineup.clip(0))
        share, now, todo, values = np.zeros((len(teams), len(players))), None, 0, np.zeros((len(dates), len(teams)))
        for day in sorted(set(played) | set(dates)):
            ordinal = pd.Timestamp(day).toordinal()
            share *= 1.0 if now is None else 0.5 ** ((ordinal - now) / TYPICAL_HALF_LIFE)
            now = ordinal
            if todo < len(dates) and dates[todo] == day:
                effect = table[todo, offset:offset + len(players)].astype(float)
                values[todo] = 5 * (share @ effect) / np.maximum(share.sum(1), 1e-9)
                todo += 1
            i = np.searchsorted(played, day)
            if i < len(played) and played[i] == day:
                rows = slice(*np.searchsorted(at, [i, i + 1]))
                share += np.bincount(cell[rows][keep[rows]], minlength=size).reshape(share.shape)
        out[side] = values
    return out


# --- public ----------------------------------------------------------------------------------------------------

def _crew_table(seasons) -> dict:
    return {g: tuple(int(x) for x in r["crew"].split("|")) for g, r in _metadata(seasons).items() if r["crew"]}


def _seasons_through(seasons) -> tuple[str, ...]:
    return tuple(s for s in (*h.DEV_SEASONS, *h.TEST_SEASONS) if s <= max(seasons))


def build(frame: pd.DataFrame, seasons=h.DEV_SEASONS, *, allow_test=False) -> pd.DataFrame:
    """The ``FEATURES`` columns for ``frame`` (``harness.load`` rows of ``seasons``), row for row."""
    needed = _seasons_through(seasons)
    crews = _crew_table(needed)
    lineups = h.load_table(h.FEATURES_DIR, "lineups", tuple(seasons), allow_test=allow_test)
    keys = ["game_id", "possession_number"]
    lineups = frame[keys].merge(lineups, on=keys, how="left", validate="one_to_one", sort=False)
    dates, at = np.unique(frame["date"].astype(str), return_inverse=True)
    history = load_history(needed, allow_test=allow_test)
    table, blocks = effects(history, dates, crews)
    ids = {"def_player": lineups[[f"def_player_{i}" for i in range(1, 6)]].fillna(-1),
           "off_player": lineups[[f"off_player_{i}" for i in range(1, 6)]].fillna(-1),
           "def_team": frame[["defense_team_id"]], "off_team": frame[["offense_team_id"]],
           "official": _crews(frame["game_id"], crews)}
    names = {"def_player": "def_lineup_effect", "off_player": "off_lineup_effect", "def_team": "def_team_effect",
             "off_team": "off_team_effect", "official": "crew_effect"}
    out, position = {}, {}
    for block, (offset, known) in blocks.items():
        index = np.asarray(ids[block], dtype=np.int64)
        position[block] = _index(index, known)
        values = np.where(position[block] >= 0, table[at[:, None], offset + position[block].clip(0)], 0.0)
        out[names[block]] = np.where((index <= 0).any(1), np.nan, values.sum(1))
    for side, values in typical(history, dates, table, blocks).items():
        team = position[f"{side}_team"][:, 0]
        out[f"{side}_typical_effect"] = np.where(team >= 0, values[at, team.clip(0)], 0.0)
    lineup = sum(np.where(np.isnan(out[f"{s}_lineup_effect"]), out[f"{s}_typical_effect"], out[f"{s}_lineup_effect"])
                 for s in ("def", "off"))
    out["matchup_effect"] = lineup + out["def_team_effect"] + out["off_team_effect"] + np.nan_to_num(out["crew_effect"])
    return pd.DataFrame(out, index=frame.index)[list(FEATURES)].round(6)


def effect_tables(seasons=h.DEV_SEASONS, date=None, *, allow_test=False) -> dict:
    """{block: {id: effect}} before ``date`` (default: after all history) for the simulator."""
    history = load_history(seasons, allow_test=allow_test)
    if date is None:
        date = (pd.Timestamp(str(history["date"].max())) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    table, blocks = effects(history, [date], _crew_table(seasons))
    out = {b: dict(zip(ids.tolist(), table[0, at:at + len(ids)].astype(float).round(6).tolist()))
           for b, (at, ids) in blocks.items()}
    for side, values in typical(history, [date], table, blocks).items():
        out[f"{side}_typical"] = dict(zip(blocks[f"{side}_team"][1].tolist(), values[0].round(6).tolist()))
    return out


if __name__ == "__main__":
    write_history()
