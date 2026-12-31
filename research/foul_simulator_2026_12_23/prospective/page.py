"""Read-only adapter from the verified study tables to the shipped forecast engine.

Keep the study's possession-start context. Apply only the three changes in
FOUL_FORECAST §2: the turnover recode, the page's lineup view and fixed ratings.
"""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

from whistle_research import foul_features, foul_parser, foul_state, reconcile

from .comparison import KEY, aligned, probabilities, require

ROOT = Path(__file__).resolve().parents[3]
RELEASE = "34b404b0eb52899348e770281a0d30136a26cc33"
ASSETS = {
    "forecast/data/model.json": "9b50d1a44d6c8d2d8723d4c835d477b746f8fe8daa173dc0061b3c555f1b83ed",
    "forecast/data/priors.json": "755e478e33be85019a44b2be2327de563caadcac6f6ade8be17c756b1f835f99",
    "forecast/engine.js": "262fb1cba1ea12e8305cd9048c9d560d1046010509bd0738e1e170426765843e",
    "forecast/trees.js": "22955350cc44584e54f4e809341826e64ebf4bad3d67cab271d20899be18e718",
}
DECISIVE = ("2pt|", "3pt|", "freethrow|", "turnover|", "foul|", "jumpball|", "period|start", "<UNK>")
LIVE = ("turnover|bad pass", "turnover|lost ball")
SIDES = ("def", "off")


def checked_bytes(path, digest):
    require(path.is_file() and not path.is_symlink(), f"missing or linked {path.name}")
    data = path.read_bytes()
    require(sha256(data).hexdigest() == digest, f"sha256 mismatch for {path.name}")
    return data


def check_assets(directory):
    for name, digest in ASSETS.items():
        checked_bytes(directory / name, digest)


def previous_end(rows, store):
    """Same last decisive *earlier* token rule as event_history._archive, within the game."""
    decisive = np.array([token.startswith(DECISIVE) for token in store.vocabulary])
    live = np.array([token.startswith(LIVE) for token in store.vocabulary])
    ix, parts = store.index, []
    for name, events in store.events.items():
        selected = np.flatnonzero(ix["archive"] == store.archives.index(name))
        start, first = ix["start_event_index"][selected], ix["game_event_start"][selected]
        token = events["token"]
        require(((start > first) & (first >= 0) & (start < len(token))).all(), "invalid sequence start")
        last = np.maximum.accumulate(np.where(decisive[token], np.arange(len(token)), -1))[start - 1]
        parts.append(pd.DataFrame({**{c: ix[c][selected] for c in KEY},
                                   "live": (last >= first) & live[token[last.clip(min=0)]]}))
    flags = aligned(rows, pd.concat(parts), "event histories").live
    require(rows.prev_end.isin(foul_state.PREV_END).all(), "invalid previous ending")
    recode = rows.prev_end.isin(["turnover_live", "turnover_dead"]) & flags
    return np.where(recode, "turnover_live", rows.prev_end)


def _game_fives(game, meta):
    """Replicate players._game_rows and personal_fouls.before without writing a second event store."""
    home, away = int(meta.home_team_id), int(meta.away_team_id)
    require((game.home_team_id, game.away_team_id) == (home, away), "team ids differ from metadata")
    positions = {e.action_number: i for i, e in enumerate(game.events)}
    require(len(positions) == len(game.events), "duplicate action numbers")
    anchors = [foul_state.Anchor(p.possession_number, positions[p.start_action_number], p.period,
                                 p.offense_team_id, p.defense_team_id) for p in game.possessions]
    lineups = foul_state.retrospective_lineups(game.events, anchors, home, away)
    count, totals, cursor = Counter(), {}, 0
    for a, lineup in zip(anchors, lineups, strict=True):
        require(cursor <= a.index, "unordered possession starts")
        # Count eligible personal foul events, as in personal_fouls.py. Exclude the start event.
        while cursor < a.index:
            event = game.events[cursor]
            cursor += 1
            if event.kind == "foul":
                who = foul_state.update_personal_fouls(totals, event, json.loads(event.raw_json))
                if who is not None:
                    count[who] += 1
        row = {"game_id": meta.game_id, "possession_number": a.possession_number,
               "offense_team_id": a.offense_team_id, "defense_team_id": a.defense_team_id, "period": a.period}
        for side, team in zip(SIDES, (a.defense_team_id, a.offense_team_id)):
            players = lineup[team]
            row[side] = players
            if players is not None:
                pf = [count[p] for p in players]
                row[f"{side}_max_pf"] = max(pf)
                row[f"{side}_in_trouble"] = sum(n >= foul_state.TROUBLE.get(a.period, foul_state.TROUBLE_LATE)
                                                 for n in pf)
                if side == "def":
                    row["def_sum_pf"] = sum(pf)
        yield row


def reconstruct(rows, metadata, sources):
    """Consume only registered, hash-verified snapshots. No game can silently drop out."""
    by_game = {r.game_id: r for r in metadata.itertuples()}
    needed = set(rows.game_id)
    found, records = set(), []
    for name, (path, entry) in sources.items():
        with reconcile.verified_snapshot(path, entry["bytes"], entry["sha256"]) as stream:
            for gid, actions, _, _ in reconcile.archive_games(stream):
                if gid not in needed:
                    continue
                meta = by_game[gid]
                require(gid not in found and meta.archive == name and meta.archive_sha256 == entry["sha256"],
                        "duplicate game or source mismatch")
                found.add(gid)
                game = foul_parser.reconstruct_game(foul_state.PARSER, actions, gid, {
                    "home": meta.home_tricode, "away": meta.away_tricode}, meta.archive_sha256)
                records.extend(_game_fives(game, meta))
    require(found == needed, "missing game in source archives")
    return aligned(rows, pd.DataFrame(records), "reconstructed lineups")


def prepare(features, lineups, store, metadata, sources):
    """One row per scored possession. Never replace a known side with the hindsight reconstruction."""
    foul_features.assert_feature_table(features)
    rows = features.reset_index(drop=True).copy()
    prefix = aligned(rows, lineups, "prefix lineups")
    meta = foul_features.prepare_metadata(metadata)
    crew = foul_features.metadata_crews(meta)
    meta = metadata.set_index("game_id").loc[rows.game_id].reset_index()
    for col in ("season", "date", "game_type", "archive"):
        require((rows[col] == prefix[col]).all() and (rows[col] == meta[col]).all(), f"inconsistent {col}")
    rows["officials"] = rows.game_id.map(lambda g: tuple(int(r) for r in (crew[g] or ())))
    summary = {"unknown_crew_games": int(rows.loc[rows.officials.map(len) == 0, "game_id"].nunique())}
    ending = previous_end(rows, store)
    summary["recoded_endings"] = int((rows.prev_end != ending).sum())
    rows["prev_end"] = ending
    full = reconstruct(rows, metadata, sources)
    for col in ("offense_team_id", "defense_team_id", "period"):
        require((full[col] == rows[col]).all(), f"reconstruction differs on {col}")
    home = rows.offense_team_id == meta.home_team_id.astype(int)
    require((home == rows.offense_home).all(), "home team mismatch")
    for side in SIDES:
        ids = prefix[[f"{side}_player_{n}" for n in range(1, 6)]]
        known = ids.notna().all(axis=1)
        require((known | ids.isna().all(axis=1)).all(), "incomplete prefix lineup")
        players = [tuple(int(i) for i in five) if k else restored
                   for k, five, restored in zip(known, ids.itertuples(index=False, name=None), full[side], strict=True)]
        require(all(p is None or (len(p) == len(set(p)) == 5 and min(p) > 0) for p in players), "invalid five")
        rows[f"{side}_ids"] = players
        rows[f"{side}_team"] = np.where(home if side == "off" else ~home, meta.home_tricode, meta.away_tricode)
        filled = rows[f"{side}_ids"].notna()
        summary[side] = {"prefix": int(known.sum()), "restored": int((~known & filled).sum()),
                         "unknown": int((~filled).sum())}
        for col in (f"{side}_max_pf", f"{side}_in_trouble", *(["def_sum_pf"] if side == "def" else [])):
            require((rows[col].notna() == known).all(), f"prefix foul trouble disagrees on {col}")
            if col in full:
                rows[col] = rows[col].fillna(full[col])
            require((rows[col].notna() == filled).all(), f"missing restored foul trouble for {col}")
    return rows, summary


def predict(rows, directory):
    """Send only the frozen model inputs to Node. The page computes the matchup and tree probabilities."""
    check_assets(directory)
    model = json.loads(checked_bytes(directory / "forecast/data/model.json", ASSETS["forecast/data/model.json"]))
    names = model["heads"]["any"]["features"]
    require(names[-1] == "matchup_effect", "unexpected model layout")
    x = pd.DataFrame({name: (rows.prev_end == name.split("=", 1)[1]).astype(float)
                      if name.startswith("prev_end=") else rows[name].astype(float) for name in names[:-1]})
    require(not np.isinf(x.to_numpy()).any(), "infinite model input")
    context = rows[["def_team", "off_team", "def_ids", "off_ids", "officials"]]
    out = []
    for start in range(0, len(rows), 8192):
        batch = slice(start, start + 8192)
        values = x.iloc[batch].astype(object).where(x.iloc[batch].notna(), None).values.tolist()
        payload = {"assets": ASSETS, "columns": list(x.columns),
                   "rows": list(zip(values, context.iloc[batch].values.tolist(), strict=True))}
        proc = subprocess.run(["node", str(Path(__file__).with_name("predict.cjs"))], cwd=directory,
                              input=json.dumps(payload, allow_nan=False), capture_output=True, text=True)
        require(proc.returncode == 0, f"forecast engine failed: {proc.stderr[:400]}")
        predictions = json.loads(proc.stdout)
        require(len(predictions) == len(values), "engine lost rows")
        out.extend(predictions)
    return probabilities(pd.Series(out), "v2")
