"""Shared synthetic Stage 2 tables for the Stage 4 tests (development seasons only; no real outcome is read).

The synthetic feature directories are not the bound Stage 2 run, so ``accept_synthetic_stage2`` replaces the
binding checks (``foul_model.check_stage2_binding``, ``foul_seqmodel.check_sequence_binding``,
``foul_runner.stage2_binding_problems``) with permissive versions that still hash the directory; the real checks are
tested on their own.
"""

import contextlib
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from whistle_research import foul_features, foul_lock, foul_state

TEAMS = tuple(range(1610612737, 1610612767))
STARTS = {"2020-21": date(2020, 12, 22), "2021-22": date(2021, 10, 19)}


def synthetic_tables(games=24, possessions=40, playoff_games=4, seed=0):
    """(features frame, targets frame) following the Stage 2 contract, dev seasons only."""
    rng = np.random.default_rng(seed)
    keys = []
    for season, start in STARTS.items():
        for game_type, count, prefix, offset in (("regular_season", games, "002", 0), ("playoffs", playoff_games,
                                                                                         "004", 180)):
            for g in range(count):
                gid = f"{prefix}{season[2:4]}{g:05d}"
                day = (start + timedelta(days=offset + g)).isoformat()
                home, away = rng.choice(TEAMS, size=2, replace=False)
                for p in range(1, possessions + 1):
                    offense, defense = (home, away) if p % 2 else (away, home)
                    keys.append({"game_id": gid, "possession_number": p, "season": season, "game_type": game_type,
                                 "date": day, "archive": f"cdnnba_{'po_' if offset else ''}{season[:4]}.tar.xz",
                                 "offense_team_id": int(offense), "defense_team_id": int(defense)})
    frame = pd.DataFrame(keys)
    n = len(frame)
    for column in foul_features.FEATURE_COLUMNS:
        if column in ("offense_team_id", "defense_team_id"):
            continue
        if column == "prev_end":
            frame[column] = np.array(foul_state.PREV_END, dtype=object)[rng.integers(0, len(foul_state.PREV_END), n)]
            continue
        values = rng.normal(size=n)
        values[rng.random(n) < 0.03] = np.nan
        frame[column] = values
    frame["defense_in_penalty"] = (rng.random(n) < 0.3).astype(float)
    frame["playoff"] = (frame["game_type"] == "playoffs").astype(float)
    frame["era_2021"] = (frame["season"] >= "2021-22").astype(float)
    frame["era_2022"] = 0.0
    frame["era_2024b"] = 0.0
    frame["period"] = 1 + (frame["possession_number"] - 1) * 4 // possessions
    frame["clock"] = 720.0 - ((frame["possession_number"] - 1) % (possessions // 4)) * (700.0 / (possessions // 4))
    frame["endgame_window"] = ((frame["period"] >= 4) & (frame["clock"] <= 180)).astype(float)
    frame = frame[[*foul_features.KEYS, *foul_features.FEATURE_COLUMNS]]
    signal = (-1.5 + 0.9 * np.nan_to_num(frame["def_lineup_commit_sum"].to_numpy())
              + 0.8 * (frame["prev_end"] == "made_ft_last").to_numpy() + 0.6 * frame["defense_in_penalty"].to_numpy())
    y_any = (rng.random(n) < 1 / (1 + np.exp(-signal))).astype(int)
    shooting = (y_any == 1) & (rng.random(n) < 0.6)
    targets = frame[["game_id", "possession_number", "season", "game_type", "date"]].copy()
    targets["y_any"], targets["y_shooting"] = y_any, shooting.astype(int)
    targets["y_nonshooting"] = ((y_any == 1) & ~shooting).astype(int)
    return frame, targets


def write_tables(directory: Path, frame, targets) -> Path:
    """Stage 2 layout: the feature table locked per season (``locked/features``) plus targets."""
    directory.mkdir(parents=True)
    foul_lock.write_locked_frame(frame, directory, foul_features.FEATURE_TABLE)
    foul_lock.write_targets(targets, directory)
    receipt = {"ok": True, "schema": foul_features.SCHEMA,
               "features_manifest_sha256": foul_lock.locked_manifest_sha256(directory, foul_features.FEATURE_TABLE),
               "feature_list_sha256": foul_features.feature_list_sha256(),
               "features_content_sha256": foul_features.content_digest(frame),
               "targets_manifest_sha256": hashlib.sha256(
                   (directory / foul_lock.TARGET_SUBDIR / foul_lock.MANIFEST).read_bytes()).hexdigest()}
    (directory / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    return directory


def binding_of(directory) -> dict:
    """The alignment hashes a bound Stage 2 run would carry for ``directory``."""
    directory = Path(directory)
    return {"features_receipt_sha256": hashlib.sha256((directory / "receipt.json").read_bytes()).hexdigest(),
            "features_manifest_sha256": foul_lock.locked_manifest_sha256(directory, foul_features.FEATURE_TABLE)}


@contextlib.contextmanager
def accept_synthetic_stage2():
    """Accept synthetic Stage 2 directories in place of the bound runs (the binding checks are tested separately)."""
    from whistle_research import foul_model

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(foul_model, "check_stage2_binding", binding_of)
        try:
            from whistle_research import foul_seqmodel
            mp.setattr(foul_seqmodel, "check_sequence_binding",
                       lambda d: hashlib.sha256((Path(d) / "receipt.json").read_bytes()).hexdigest())
        except ImportError:  # pragma: no cover
            pass
        from whistle_research import foul_runner
        mp.setattr(foul_runner, "stage2_binding_problems", lambda features_dir, inputs: [])
        yield mp


def cli_prelude() -> str:
    """Python source a CLI test runs before ``main``: accept the synthetic Stage 2 directory."""
    return ("import hashlib, json\n"
            "from pathlib import Path\n"
            "from whistle_research import foul_lock, foul_model\n"
            "def _bind(d):\n"
            "    d = Path(d)\n"
            "    return {'features_receipt_sha256': hashlib.sha256((d / 'receipt.json').read_bytes()).hexdigest(),\n"
            "            'features_manifest_sha256': foul_lock.locked_manifest_sha256(d, 'features')}\n"
            "foul_model.check_stage2_binding = _bind\n")
