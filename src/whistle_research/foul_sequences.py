"""Stage 2 event-history store for the foul-predictor sequence model (`foul-sequences-v3`).

Inputs for the planned PyTorch GRU/Transformer of `docs/FOUL_PREDICTOR_PLAN.html` (Section 9): the raw
play-by-play history over the last 50-200 events before each selected possession's start event.

**Build.** For every game the Stage 1 cohort included, the verified archive is streamed and the game is
prepared and reconstructed exactly as `foul_cohort.process_game` does (`foul_parser.prepare`, then
`foul_parser.reconstruct_game` under the parser the cohort receipt names). The prepared actions are sorted
in parser order, `(orderNumber, actionNumber)`, and the order is refused unless it equals the parser's own
event order action for action. Each event is encoded as integer/float fields (`EVENT_FIELDS`):

- `token`: vocabulary id of `actionType|subType|descriptor` (lowercased, whitespace collapsed; a blank
  descriptor is the empty class). A full key below `min_count` backs off to `actionType|subType|*`, and
  then to `<UNK>`. The vocabulary is built **only** from 2020-21 and 2021-22 events
  (`foul_archives.DEVELOPMENT`, regular season and playoffs) of included games; `<PAD>` = 0, `<UNK>` = 1.
- `team_side`: 0 home, 1 away, 2 no team (stored home/away; made offense-relative when sliced).
- `period`, `clock` (seconds left in the period), `seconds_since_prev` (game-clock seconds since the
  previous event in parser order; 0 for the first event).
- `score_margin_home`: home minus away **before** the event (the last scores carried by an earlier
  non-memo event; NaN until one exists).
- `is_foul_counted`: 1 if the parser counted the event as a defensive foul (history only).
- `shot_result` (0 none, 1 made, 2 missed; field goals and free throws), `shot_distance`, `x`, `y`
  (NaN when absent), `court_side` (0 left, 1 right, 2 none: the basket the event's `side` names).
- `qualifier_bits`: one bit per `QUALIFIERS` label; unknown labels are listed in the receipt.
- `possession_start`: 1 if the event starts a reconstructed possession.
- `action_number`: traceability only, never a predictor.

**Leakage.** A slice holds only events strictly before the possession's start event, from the same game:
the start event and everything after it are never read. Every possession's own events and counted fouls
are checked to lie at or after its start index, and the parser's `BeforeState` reference (the last
non-memo event before the start) must be exactly the event before the start index in this encoding.
No game id, date, season label or team id is a slice field.

**Outputs** (a new directory; an existing one is refused):
- `locked/events/<season>.<archive>.npz` (+ `manifest.json`: sha256, rows and the padding record): per
  archive, the event fields concatenated over its included games, `game_ids` and `game_offsets` (game `g`
  holds events `game_offsets[g]:game_offsets[g+1]`), and the event positions of the archive's selected
  rows (`LOCKED_POSITIONS`: `index_rows` into the index, `start_event_index` (the start event's position
  in the archive's arrays), `game_event_start`, `start_in_game`). The events carry fouls (tokens,
  `is_foul_counted`) and scores, and consecutive start positions give each possession's event count (a
  fouled possession adds the foul and its free throws), so all of it is written and read only through
  `foul_lock` (`write_locked_arrays` / `load_locked_arrays`, padded to a size fixed by the archive's
  selected possessions), and `foul_guard` refuses any other open.
- `index.npz`: one entry per row of the cohort's `rows.selected.jsonl`, in file order: `game_id`,
  `possession_number`, `season`, `game_type`, `archive` (code into `archive_names`) and `offense_side`
  (0 home, 1 away). No event position (Stage 2 second review, 2026-12-11).
- `vocabulary.json`, `receipt.json` (inputs, module hashes, files with sha256 (bytes only for the two
  unlocked files), counts and coverage rates only; history-length coverage for the development seasons
  only, because it is a function of event counts).

The npz files are written with fixed zip timestamps, so a rerun on the same inputs is byte-identical.
pyarrow is not used (not approved); `numpy.load(..., allow_pickle=False)` reads every file.

**Outcome lock.** Nothing here prints or summarizes targets, foul counts, event counts or scores. Console
output and the receipt hold game and possession counts, the sizes of the two unlocked files and coverage
rates: token backoff/UNK rates for every season, history-length coverage (a function of event counts) for
2020-21 and 2021-22 only. `rows.selected.jsonl` is read through `foul_lock.cohort_identity_rows`, which
returns identity fields only; its `outcome` never reaches this module.

**Slicing.** `SequenceStore.load(dir, seasons, purpose)` verifies the index against the receipt and loads
the events and event positions of `seasons` only after `foul_lock` has checked the outcome lock for them
(`SequenceStore.load_index(dir)` loads the index alone, for alignment); `slice_history(store,
possession, k)` and `slice_batch(store, rows, k)` return the last `k` events strictly before the start,
left-padded (oldest first, the most recent event last; `mask` marks real events), offense-relative:
`team_side` 0 offense, 1 defense, 2 none, 3 pad; `score_margin_offense`; `x`, `y` rotated so the
attacked basket is at the left (`x` small) whatever the half.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import dataclass
import functools
import io
import json
import math
from pathlib import Path
import platform
import zipfile

import numpy as np

from whistle_research import foul_archives, foul_cohort, foul_guard, foul_lock, foul_parser, foul_stage1, reconcile
from whistle_research.possessions import _integer, _tokens
from whistle_research.sources import file_digest

SEQUENCE_VERSION = "foul-sequences-v3"
EVENTS_TABLE = "events"
DEFAULT_K = 200
MIN_TOKEN_COUNT = 20
PAD, UNK = "<PAD>", "<UNK>"
PAD_ID, UNK_ID = 0, 1
BACKOFF = "*"
# Stored team side, and the offense-relative side a slice returns.
HOME, AWAY, NO_TEAM, SIDE_PAD = 0, 1, 2, 3
OFFENSE, DEFENSE = 0, 1
LEFT, RIGHT, NO_COURT_SIDE = 0, 1, 2
NO_SHOT, MADE, MISSED, SHOT_PAD = 0, 1, 2, 3
SHOT_KINDS = frozenset({"2pt", "3pt", "freethrow"})
# CDN qualifier labels observed in 2020-21 (development); bit i is QUALIFIERS[i].
QUALIFIERS = ("pointsinthepaint", "fromturnover", "team", "2ndchance", "fastbreak", "1freethrow",
              "2freethrow", "3freethrow", "startperiod", "inpenalty", "mandatory", "deadball",
              "defensivegoaltending")
QUALIFIER_BIT = {label: 1 << i for i, label in enumerate(QUALIFIERS)}
# Stored per-event fields (besides `token`) and their dtypes.
EVENT_FIELDS = {
    "action_number": np.int32, "team_side": np.int8, "period": np.int8, "clock": np.float32,
    "seconds_since_prev": np.float32, "score_margin_home": np.float32, "is_foul_counted": np.int8,
    "shot_result": np.int8, "shot_distance": np.float32, "x": np.float32, "y": np.float32,
    "court_side": np.int8, "qualifier_bits": np.int16, "possession_start": np.int8,
}
TOKEN_DTYPE = np.int16
# Slice fields: name -> (dtype, padding value). `action_number` is for tracing, never a predictor.
SLICE_FIELDS = {
    "token": (TOKEN_DTYPE, PAD_ID), "team_side": (np.int8, SIDE_PAD), "period": (np.int8, 0),
    "clock": (np.float32, 0.0), "seconds_since_prev": (np.float32, 0.0),
    "score_margin_offense": (np.float32, 0.0), "is_foul_counted": (np.int8, 0),
    "shot_result": (np.int8, SHOT_PAD), "shot_distance": (np.float32, 0.0), "x": (np.float32, 0.0),
    "y": (np.float32, 0.0), "qualifier_bits": (np.int16, 0), "possession_start": (np.int8, 0),
    "action_number": (np.int32, -1),
}
MODEL_FIELDS = tuple(name for name in SLICE_FIELDS if name != "action_number")
INDEX_FIELDS = ("game_id", "possession_number", "season", "game_type", "archive", "offense_side")
# Event positions of each archive's selected rows, stored only inside the locked event files.
LOCKED_POSITIONS = ("index_rows", "start_event_index", "game_event_start", "start_in_game")
SELECTED_KEYS = ("game_id", "possession_number", "period", "clock", "offense_team_id", "defense_team_id",
                 "start_type", "season", "game_type", "archive")
MODULES = ("foul_sequences", "foul_parser", "possessions", "features", "reconcile", "foul_cohort",
           "foul_archives", "foul_guard", "foul_stage1", "sources")
COVERAGE_K = (50, 100, 200)
HISTORY_WITHHELD = "withheld under lock phase 1 (history length is a function of event counts)"
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class SequenceError(ValueError):
    """Fail-closed refusal: inputs or an encoding that cannot be trusted."""


# ----------------------------------------------------------------------------- tokens

def _clean(value) -> str:
    return " ".join(str(value).split()).lower() if value is not None else ""


def token_key(action) -> str:
    """`actionType|subType|descriptor`, lowercased with whitespace collapsed (blank -> empty)."""
    return "|".join(_clean(action.get(k)) for k in ("actionType", "subType", "descriptor"))


def backoff_key(key: str) -> str:
    kind, sub, _descriptor = key.split("|", 2)
    return f"{kind}|{sub}|{BACKOFF}"


def build_vocabulary(counts, min_count: int = MIN_TOKEN_COUNT) -> list[str]:
    """`<PAD>`, `<UNK>`, then full keys and `actionType|subType|*` backoffs with at least `min_count`."""
    if type(min_count) is not int or min_count < 1:
        raise SequenceError("min_count must be a positive integer")
    pairs = Counter()
    for key, n in counts.items():
        pairs[backoff_key(key)] += n
    full = sorted(k for k, n in counts.items() if n >= min_count)
    backoffs = sorted(k for k, n in pairs.items() if n >= min_count)
    tokens = [PAD, UNK, *full, *backoffs]
    if len(tokens) >= np.iinfo(TOKEN_DTYPE).max:
        raise SequenceError("vocabulary exceeds the token dtype")
    return tokens


def token_ids(vocabulary, keys) -> np.ndarray:
    """Full key, else its backoff, else `<UNK>`."""
    index = {token: i for i, token in enumerate(vocabulary)}
    out = []
    for key in keys:
        i = index.get(key)
        if i is None:
            i = index.get(backoff_key(key), UNK_ID)
        out.append(i)
    return np.asarray(out, dtype=TOKEN_DTYPE)


# ----------------------------------------------------------------------------- one game

@dataclass(frozen=True)
class PossessionStart:
    possession_number: int
    start_index: int
    period: int
    clock: float | None
    offense_team_id: int
    defense_team_id: int
    start_type: str


@dataclass(frozen=True)
class GameEncoding:
    game_id: str
    home_team_id: int
    away_team_id: int
    keys: tuple[str, ...]
    fields: dict
    possessions: tuple[PossessionStart, ...]
    unknown_qualifiers: frozenset


def _number(value, label) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        return math.nan
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise SequenceError(f"invalid {label}: {value!r}") from None
    return number if math.isfinite(number) else math.nan


def _period_length(period: int) -> float:
    return 720.0 if period <= 4 else 300.0


def _elapsed(period: int, clock: float) -> float:
    """Game-clock seconds since tip-off at (period, clock left)."""
    return min(period - 1, 4) * 720.0 + max(period - 5, 0) * 300.0 + _period_length(period) - clock


def _parser_order(action):
    return (_integer(action.get("orderNumber"), "orderNumber"), _integer(action.get("actionNumber"), "actionNumber"))


def encode_game(actions, game_id: str, meta, parser: str = foul_parser.DEFAULT_PARSER,
                source_sha256: str | None = None) -> GameEncoding:
    """Encode one game's events in parser order, and locate every possession's start event.

    `meta` needs `home_tricode`, `away_tricode`, `home_team_id`, `away_team_id`. Raises
    `SequenceError` (or the parser's `ValueError`) on anything that cannot be trusted.
    """
    prepared, _issues = foul_parser.prepare(parser, actions)
    result = foul_parser.reconstruct_game(
        parser, actions, game_id, {"home": meta["home_tricode"], "away": meta["away_tricode"]}, source_sha256)
    home, away = result.home_team_id, result.away_team_id
    if (home, away) != (meta["home_team_id"], meta["away_team_id"]):
        raise SequenceError(f"{game_id}: source team ids differ from metadata team ids")
    ordered = sorted(prepared, key=_parser_order)
    events = result.events
    if len(ordered) != len(events) or any(
            _integer(a.get("actionNumber"), "actionNumber") != e.action_number
            or str(a.get("actionType") or "").lower() != e.kind or str(a.get("subType") or "").lower() != e.subtype
            for a, e in zip(ordered, events)):
        raise SequenceError(f"{game_id}: prepared actions differ from the parser's event order")
    counted = {n for p in result.possessions for n in p.counted_foul_action_numbers}
    starts = {p.start_action_number for p in result.possessions}
    columns = {name: [] for name in EVENT_FIELDS}
    keys, unknown, previous_live = [], set(), []
    margin, last_elapsed, last_live = math.nan, None, None
    for i, (a, e) in enumerate(zip(ordered, events)):
        keys.append(token_key(a))
        previous_live.append(last_live)
        columns["action_number"].append(e.action_number)
        columns["team_side"].append(HOME if e.team_id == home else AWAY if e.team_id == away else NO_TEAM)
        columns["period"].append(e.period)
        columns["clock"].append(e.clock)
        elapsed = _elapsed(e.period, e.clock)
        columns["seconds_since_prev"].append(0.0 if last_elapsed is None else elapsed - last_elapsed)
        last_elapsed = elapsed
        columns["score_margin_home"].append(margin)
        if e.kind != "memo":
            last_live = i
            if e.home_score is not None and e.away_score is not None:
                margin = float(e.home_score - e.away_score)
        columns["is_foul_counted"].append(int(e.action_number in counted))
        columns["shot_result"].append((MADE if e.shot_result == "made" else MISSED if e.shot_result == "missed"
                                       else NO_SHOT) if e.kind in SHOT_KINDS else NO_SHOT)
        columns["shot_distance"].append(_number(a.get("shotDistance"), "shotDistance"))
        columns["x"].append(_number(a.get("x"), "x"))
        columns["y"].append(_number(a.get("y"), "y"))
        side = _clean(a.get("side"))
        columns["court_side"].append(LEFT if side == "left" else RIGHT if side == "right" else NO_COURT_SIDE)
        bits = 0
        for label in map(_clean, _tokens(a.get("qualifiers"))):
            if label in QUALIFIER_BIT:
                bits |= QUALIFIER_BIT[label]
            elif label:
                unknown.add(label)
        columns["qualifier_bits"].append(bits)
        columns["possession_start"].append(int(e.action_number in starts))
    fields = {name: np.asarray(values, dtype=EVENT_FIELDS[name]) for name, values in columns.items()}
    position = {e.action_number: i for i, e in enumerate(events)}
    located, last_start = [], -1
    for p in result.possessions:
        i = position[p.start_action_number]
        ref = previous_live[i]
        if p.start_state.reference_action_number != (None if ref is None else events[ref].action_number):
            raise SequenceError(f"{game_id}: possession {p.possession_number} before-state reference is not "
                                "the event before its start")
        if i <= last_start or any(position[n] < i for n in (*p.event_action_numbers,
                                                            *p.counted_foul_action_numbers)):
            raise SequenceError(f"{game_id}: possession {p.possession_number} has events before its start")
        last_start = i
        located.append(PossessionStart(p.possession_number, i, p.start_state.period, p.start_state.clock,
                                       p.offense_team_id, p.defense_team_id, p.start_state.reference_kind))
    return GameEncoding(game_id, home, away, tuple(keys), fields, tuple(located), frozenset(unknown))


def align_game(encoding: GameEncoding, rows) -> list[tuple[int, int, int]]:
    """(row index, start index, offense side) for each selected row of the game; refuses any mismatch.

    `rows` are `(row_index, possession_number, period, clock, offense_team_id, defense_team_id,
    start_type)` in file order. An included game has every reconstructed possession selected, so the
    rows must equal the encoding's possessions one for one.
    """
    rows = list(rows)
    if len(rows) != len(encoding.possessions):
        raise SequenceError(f"{encoding.game_id}: {len(rows)} selected rows for "
                            f"{len(encoding.possessions)} reconstructed possessions")
    out = []
    for row, p in zip(rows, encoding.possessions):
        expected = (p.possession_number, p.period, p.clock, p.offense_team_id, p.defense_team_id, p.start_type)
        if tuple(row[1:]) != expected:
            raise SequenceError(f"{encoding.game_id}: selected row {row[0]} differs from possession "
                                f"{p.possession_number} as reconstructed")
        out.append((row[0], p.start_index, HOME if p.offense_team_id == encoding.home_team_id else AWAY))
    return out


class _ArchiveBuilder:
    """Concatenates game encodings with archive-local token ids and the aligned possession rows."""

    def __init__(self):
        self.key_ids, self.key_counts = {}, Counter()
        self.tokens, self.columns = [], defaultdict(list)
        self.game_ids, self.offsets, self.rows, self.unknown = [], [0], [], set()

    def add(self, encoding: GameEncoding, aligned) -> None:
        base = self.offsets[-1]
        self.tokens.append(np.fromiter((self.key_ids.setdefault(k, len(self.key_ids)) for k in encoding.keys),
                                       dtype=np.int32, count=len(encoding.keys)))
        self.key_counts.update(encoding.keys)
        for name in EVENT_FIELDS:
            self.columns[name].append(encoding.fields[name])
        self.rows.extend((row, base + start, base, start, side) for row, start, side in aligned)
        self.game_ids.append(encoding.game_id)
        self.offsets.append(base + len(encoding.keys))
        self.unknown |= encoding.unknown_qualifiers

    def finish(self) -> dict:
        def cat(parts, dtype):
            return np.concatenate(parts).astype(dtype, copy=False) if parts else np.zeros(0, dtype)
        keys = list(self.key_ids)
        return {"keys": keys, "key_counts": [self.key_counts[k] for k in keys],
                "local_tokens": cat(self.tokens, np.int32),
                "fields": {name: cat(self.columns[name], dtype) for name, dtype in EVENT_FIELDS.items()},
                "game_ids": np.asarray(self.game_ids, dtype="U10"),
                "game_offsets": np.asarray(self.offsets, dtype=np.int64),
                "rows": np.asarray(self.rows, dtype=np.int64).reshape(-1, 5),
                "unknown_qualifiers": sorted(self.unknown)}


def process_archive(archive, path, size, sha256, games, selected, parser) -> dict:
    """Stream one verified archive and encode its included games (pool task; writes nothing)."""
    if foul_parser.parser_spec(parser)["wraps"] is not None:
        foul_parser.verify_base()
    builder, seen = _ArchiveBuilder(), set()
    with reconcile.verified_snapshot(Path(path), size, sha256) as snapshot:
        for gid, actions, _rows, _member in reconcile.archive_games(snapshot):
            if gid not in games:
                continue
            try:
                encoding = encode_game(actions, gid, games[gid], parser, sha256)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                raise SequenceError(f"{gid}: included game no longer encodes: {exc}") from None
            builder.add(encoding, align_game(encoding, selected[gid]))
            seen.add(gid)
    missing = sorted(set(games) - seen)
    if missing:
        raise SequenceError(f"{archive}: included games absent from the archive: {missing[:5]}")
    return {"archive": archive, **builder.finish()}


# ----------------------------------------------------------------------------- inputs

def _sha(path: Path) -> str:
    return file_digest(Path(path))[1]


def module_hashes() -> dict:
    here = Path(__file__).parent
    return {name: _sha(here / f"{name}.py") for name in MODULES}


def load_cohort(cohort: Path) -> dict:
    """The cohort receipt, verified: ok, the registered parser and module bytes, file hashes."""
    cohort = Path(cohort)
    receipt = json.loads((cohort / "receipt.json").read_text(encoding="utf-8"))
    if receipt.get("ok") is not True:
        raise SequenceError("cohort run is not ok")
    try:
        foul_stage1.check_cohort_parser(receipt)
    except foul_stage1.Stage1Error as exc:
        raise SequenceError(f"cohort parser check failed: {exc}") from None
    if foul_lock.cohort_file_sha256(cohort / "rows.selected.jsonl") != receipt.get("rows_selected_file_sha256"):
        raise SequenceError("rows.selected.jsonl differs from the cohort receipt")  # hash only, through foul_lock
    if _sha(cohort / "cohort_ledger.csv") != receipt.get("ledger_file_sha256"):
        raise SequenceError("cohort_ledger.csv differs from the cohort receipt")
    return receipt


def included_games(cohort: Path) -> set[str]:
    with (Path(cohort) / "cohort_ledger.csv").open(encoding="utf-8", newline="") as stream:
        return {row["game_id"] for row in csv.DictReader(stream) if row["status"] == "included"}


def read_selected(path: Path, games: dict) -> tuple[dict, dict]:
    """Identity fields of every selected row, grouped by archive and game; the outcome is never kept.

    Returns (`{archive: {game_id: [row tuple, ...]}}`, `{column: list}` of index identity per row).
    """
    grouped, identity = defaultdict(dict), {k: [] for k in ("game_id", "possession_number", "season",
                                                              "game_type")}
    closed, current = set(), None
    try:  # identity fields only, through foul_lock (foul_guard refuses the file: it holds every season's targets)
        rows_in = foul_lock.cohort_identity_rows(path, SELECTED_KEYS)
        for i, row in enumerate(rows_in):
            gid = row["game_id"]
            meta = games.get(gid)
            if meta is None or (row["season"], row["game_type"], row["archive"]) != (
                    meta["season"], meta["game_type"], meta["archive"]):
                raise SequenceError(f"selected row {i} does not match the metadata of {gid}")
            if gid != current:
                if gid in closed:
                    raise SequenceError(f"selected rows of {gid} are not contiguous")
                if current is not None:
                    closed.add(current)
                current = gid
            rows = grouped[row["archive"]].setdefault(gid, [])
            if rows and row["possession_number"] <= rows[-1][1]:
                raise SequenceError(f"selected possessions of {gid} are not in increasing order")
            rows.append((i, row["possession_number"], row["period"], row["clock"], row["offense_team_id"],
                         row["defense_team_id"], row["start_type"]))
            for k in identity:
                identity[k].append(row[k])
    except foul_lock.TargetsError as exc:
        raise SequenceError(f"selected rows: {exc}") from None
    return dict(grouped), identity


# ----------------------------------------------------------------------------- writing

def _npz_bytes(arrays: dict) -> bytes:
    """`numpy.savez_compressed` layout with fixed zip timestamps (byte-reproducible)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(arrays):
            array = np.asarray(arrays[name])
            if array.dtype.hasobject:
                raise SequenceError(f"object array {name} cannot be stored")
            info = zipfile.ZipInfo(f"{name}.npy", date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            buffer = io.BytesIO()
            np.lib.format.write_array(buffer, np.ascontiguousarray(array), allow_pickle=False)
            archive.writestr(info, buffer.getvalue())
    return out.getvalue()


def _write_npz(path: Path, arrays: dict) -> None:
    """Write `_npz_bytes(arrays)`; refuses overwrite."""
    data = _npz_bytes(arrays)
    with Path(path).open("xb") as stream:
        stream.write(data)


def _read_npz(data: bytes) -> dict:
    with np.load(io.BytesIO(data), allow_pickle=False) as npz:
        return {k: npz[k] for k in npz.files}


def _write_json(path: Path, payload) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def _stem(archive: str) -> str:
    return archive.removesuffix(".tar.xz")


def _rate(numerator: int, denominator: int):
    return None if denominator == 0 else round(numerator / denominator, 6)


def assemble(results: dict, archives, vocabulary, n_rows: int) -> tuple[dict, dict]:
    """Per-archive event arrays (tokens mapped to `vocabulary`) and the row-aligned index.

    `results[archive]` is a `process_archive` result. Every row in `range(n_rows)` must receive exactly
    one start index, else the run is refused.
    """
    index = {"offense_side": np.full(n_rows, -1, np.int8), "archive": np.full(n_rows, -1, np.int8)}
    filled, events = np.zeros(n_rows, np.int64), {}
    for code, name in enumerate(archives):
        res = results[name]
        mapping = token_ids(vocabulary, res["keys"]) if res["keys"] else np.zeros(0, TOKEN_DTYPE)
        rows = res["rows"]
        if rows.size and (rows[:, 0].min() < 0 or rows[:, 0].max() >= n_rows):
            raise SequenceError("aligned row outside the selected rows")
        rows = rows[np.argsort(rows[:, 0], kind="stable")] if rows.size else rows.reshape(0, 5)
        np.add.at(filled, rows[:, 0], 1)
        # Event positions stay with the locked events: consecutive starts give each possession's event count.
        positions = {"index_rows": rows[:, 0].astype(np.int64), "start_event_index": rows[:, 1].astype(np.int64),
                     "game_event_start": rows[:, 2].astype(np.int64), "start_in_game": rows[:, 3].astype(np.int32)}
        events[_stem(name)] = {"token": mapping[res["local_tokens"]], **res["fields"],
                               "game_ids": res["game_ids"], "game_offsets": res["game_offsets"], **positions}
        index["offense_side"][rows[:, 0]] = rows[:, 4]
        index["archive"][rows[:, 0]] = code
    if not (filled == 1).all():
        raise SequenceError("not every selected possession has exactly one start index")
    index["archive_names"] = np.asarray([_stem(a) for a in archives], dtype="U32")
    return events, index


def run(cohort: Path, metadata: Path, output: Path, root: Path = Path("."), workers: int = 12,
        min_token_count: int = MIN_TOKEN_COUNT) -> dict:
    cohort, output, root = Path(cohort), Path(output), Path(root)
    if output.exists():
        raise FileExistsError("output already exists; choose a new directory")
    if type(workers) is not int or workers < 1:
        raise SequenceError("workers must be a positive integer")
    if type(min_token_count) is not int or min_token_count < 1:
        raise SequenceError("min_token_count must be a positive integer")
    receipt = load_cohort(cohort)
    parser = receipt["parser_version"]
    games, metadata_sha = foul_cohort.load_metadata(Path(metadata))
    if metadata_sha != receipt.get("metadata_sha256"):
        raise SequenceError("metadata differs from the one the cohort was built from")
    included = included_games(cohort)
    selected, identity = read_selected(cohort / "rows.selected.jsonl", games)
    n_rows = len(identity["game_id"])
    if n_rows != receipt.get("rows_selected"):
        raise SequenceError("selected row count differs from the cohort receipt")
    if {gid for per in selected.values() for gid in per} != included:
        raise SequenceError("selected rows and the ledger's included games differ")
    archives = sorted(selected, key=lambda a: (foul_archives.ARCHIVES[a]["season"],
                                                foul_archives.ARCHIVES[a]["game_type"], a))
    development = [a for a in archives if foul_archives.ARCHIVES[a]["season"] in foul_archives.DEVELOPMENT]
    if not development:
        raise SequenceError("the vocabulary needs included development-season games")
    verified = {}
    for name in archives:
        v = foul_cohort.verify_archive(name, root)
        if v["sha256"] != (receipt.get("archives") or {}).get(name, {}).get("sha256"):
            raise SequenceError(f"{name} differs from the archive the cohort was built from")
        verified[name] = v
    modules_before = module_hashes()
    with ProcessPoolExecutor(max_workers=min(workers, len(archives)), initializer=foul_guard.install) as pool:
        jobs = {name: pool.submit(functools.partial(foul_guard.call_guarded, process_archive),
                                  name, str(verified[name]["path"]), verified[name]["bytes"],
                                  verified[name]["sha256"], {gid: games[gid] for gid in selected[name]},
                                  selected[name], parser)
                for name in archives}
        results = {name: job.result() for name, job in jobs.items()}
    counts = Counter()
    for name in development:
        counts.update(dict(zip(results[name]["keys"], results[name]["key_counts"])))
    vocabulary = build_vocabulary(counts, min_token_count)
    events, index = assemble(results, archives, vocabulary, n_rows)
    for k in ("game_id", "season", "game_type"):
        index[k] = np.asarray(identity[k], dtype="U16" if k != "game_id" else "U10")
    index["possession_number"] = np.asarray(identity["possession_number"], dtype=np.int32)
    backoff_ids = np.asarray([i for i, t in enumerate(vocabulary) if t.endswith(f"|{BACKOFF}")], dtype=np.int64)
    token_cover = defaultdict(Counter)
    for name in archives:
        tokens = events[_stem(name)]["token"]
        token_cover[foul_archives.ARCHIVES[name]["season"]].update(
            events=len(tokens), unk=int((tokens == UNK_ID).sum()), backoff=int(np.isin(tokens, backoff_ids).sum()))

    output.mkdir(parents=True, exist_ok=False)
    pair_counts = Counter()
    for key, n in counts.items():
        pair_counts[backoff_key(key)] += n
    _write_json(output / "vocabulary.json", {
        "schema_version": SEQUENCE_VERSION, "tokens": vocabulary, "pad_id": PAD_ID, "unk_id": UNK_ID,
        "min_count": min_token_count, "key": "actionType|subType|descriptor",
        "backoff": f"actionType|subType|{BACKOFF}", "seasons": list(foul_archives.DEVELOPMENT),
        "archives": development,
        "development_counts": {t: pair_counts[t] if t.endswith(f"|{BACKOFF}") else counts[t] for t in vocabulary[2:]}})
    season_of = {_stem(a): foul_archives.ARCHIVES[a]["season"] for a in archives}
    # Each file is padded to a size fixed by its archive's selected possessions (never by its events).
    events_manifest = foul_lock.write_locked_arrays(
        output, EVENTS_TABLE, {stem: (season_of[stem], _npz_bytes(arrays), int(arrays["index_rows"].size))
                               for stem, arrays in events.items()})
    _write_npz(output / "index.npz", index)

    by_cohort = defaultdict(lambda: {"games": set(), "possessions": 0})
    for gid, season, game_type in zip(identity["game_id"], identity["season"], identity["game_type"]):
        entry = by_cohort[(season, game_type)]
        entry["games"].add(gid)
        entry["possessions"] += 1
    history = {}  # a function of event counts (fouls add events): development seasons only
    for season in foul_archives.DEVELOPMENT:
        starts = [events[_stem(a)]["start_in_game"] for a in archives if season_of[_stem(a)] == season]
        if starts:
            starts = np.concatenate(starts)
            history[season] = {"possessions": len(starts),
                               **{f"at_least_{k}": int((starts >= k).sum()) for k in COVERAGE_K}}
    # Unlocked files only (index and vocabulary); the event files are bound by the locked manifest, whose
    # entries hold sha256 only (no file sizes).
    files = {p.name: {"bytes": p.stat().st_size, "sha256": _sha(p)} for p in sorted(output.iterdir()) if p.is_file()}
    modules_after = module_hashes()
    failures = [] if modules_after == modules_before else [{"error": "implementation changed during the run"}]
    unknown = {name: results[name]["unknown_qualifiers"] for name in archives if results[name]["unknown_qualifiers"]}
    out = {
        "schema_version": SEQUENCE_VERSION, "study": foul_archives.STUDY, "parser_version": parser,
        "parser_sha256": receipt["parser_sha256"], "module_sha256": modules_before,
        "inputs": {"cohort_receipt_sha256": _sha(cohort / "receipt.json"),
                   "rows_selected_file_sha256": receipt["rows_selected_file_sha256"],
                   "ledger_file_sha256": receipt["ledger_file_sha256"], "metadata_sha256": metadata_sha,
                   "archives": {name: {"sha256": v["sha256"], "bytes": v["bytes"]} for name, v in verified.items()}},
        "archives": [_stem(a) for a in archives],
        "vocabulary": {"size": len(vocabulary), "min_count": min_token_count,
                       "full_keys": len(vocabulary) - 2 - len(backoff_ids), "backoff_keys": len(backoff_ids),
                       "seasons": list(foul_archives.DEVELOPMENT), "archives": development,
                       "sha256": files["vocabulary.json"]["sha256"]},
        "fields": {"stored": {"token": np.dtype(TOKEN_DTYPE).name,
                              **{k: np.dtype(v).name for k, v in EVENT_FIELDS.items()}},
                   "slice": {k: np.dtype(v[0]).name for k, v in SLICE_FIELDS.items()},
                   "model_fields": list(MODEL_FIELDS), "qualifiers": list(QUALIFIERS)},
        "counts": [{"season": s, "game_type": t, "games": len(v["games"]), "possessions": v["possessions"]}
                   for (s, t), v in sorted(by_cohort.items())],
        "rows_selected": n_rows,
        # Coverage rates only (never event or foul counts); history-length coverage depends on event counts,
        # so it is reported for the development seasons only.
        "coverage": {season: {"token_unk_rate": _rate(c["unk"], c["events"]),
                              "token_backoff_rate": _rate(c["backoff"], c["events"]),
                              **({f"history_at_least_{k}": _rate(history[season][f"at_least_{k}"],
                                                                 history[season]["possessions"]) for k in COVERAGE_K}
                                 if season in history else {"history_coverage": HISTORY_WITHHELD})}
                     for season, c in sorted(token_cover.items())},
        "unknown_qualifier_labels": unknown,
        "files": files,
        "events_manifest_sha256": foul_lock.locked_manifest_sha256(output, EVENTS_TABLE),
        "events_files": {name: dict(entry) for name, entry in sorted(events_manifest["files"].items())},
        "environment": {"python": platform.python_version(), "numpy": np.__version__},
        "failures": failures, "ok": not failures,
    }
    _write_json(output / "receipt.json", out)
    return out


# ----------------------------------------------------------------------------- loading and slicing

@dataclass
class SequenceStore:
    """Per-archive event arrays plus the selected-row index (`index[k][row]`)."""

    events: dict
    index: dict
    vocabulary: list

    @property
    def archives(self) -> tuple[str, ...]:
        return tuple(str(a) for a in self.index["archive_names"])

    def __len__(self) -> int:
        return len(self.index["game_id"])

    def row(self, game_id: str, possession_number: int) -> int:
        lookup = getattr(self, "_lookup", None)
        if lookup is None:
            lookup = {(str(g), int(p)): i for i, (g, p) in enumerate(zip(self.index["game_id"],
                                                                         self.index["possession_number"]))}
            self._lookup = lookup
        try:
            return lookup[(str(game_id), int(possession_number))]
        except KeyError:
            raise KeyError(f"no selected possession {game_id}/{possession_number}") from None

    @classmethod
    def load_index(cls, directory: Path, verify: bool = True) -> SequenceStore:
        """The index and vocabulary only (no event, no event position): keys for alignment audits."""
        directory = Path(directory)
        receipt = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
        if receipt.get("schema_version") != SEQUENCE_VERSION or receipt.get("ok") is not True:
            raise SequenceError("not an ok sequence store of this version")
        if verify:
            for name, entry in receipt["files"].items():
                if file_digest(directory / name) != (entry["bytes"], entry["sha256"]):
                    raise SequenceError(f"{name} differs from the store receipt")
            if foul_lock.locked_manifest_sha256(directory, EVENTS_TABLE) != receipt.get("events_manifest_sha256"):
                raise SequenceError("the event manifest differs from the store receipt")
        vocabulary = json.loads((directory / "vocabulary.json").read_text(encoding="utf-8"))["tokens"]
        with np.load(directory / "index.npz", allow_pickle=False) as data:
            index = {k: data[k] for k in data.files}
        if set(index) & set(LOCKED_POSITIONS):
            raise SequenceError("the unlocked index carries event positions")
        return cls({}, index, vocabulary)

    @classmethod
    def load(cls, directory: Path, seasons, purpose: str, verify: bool = True) -> SequenceStore:
        """Index plus the events of ``seasons``; ``foul_lock`` refuses a locked season before any event is read.

        Every event file is checked against the locked manifest's sha256 (always) and the manifest against
        the receipt (``verify``). Slicing a row of another season raises ``SequenceError``.
        """
        store = cls.load_index(directory, verify=verify)
        try:
            blobs = foul_lock.load_locked_arrays(directory, EVENTS_TABLE, seasons, purpose)
        except foul_lock.TargetsError as exc:
            raise SequenceError(f"event store: {exc}") from None
        known = set(store.archives)
        if set(blobs) - known:
            raise SequenceError("the event store holds archives absent from the index")
        return cls.from_arrays({stem: _read_npz(data) for stem, data in blobs.items()}, store.index,
                               store.vocabulary)

    @classmethod
    def from_arrays(cls, events: dict, index: dict, vocabulary: list) -> SequenceStore:
        """A store from per-archive event arrays that still carry their rows' event positions.

        The positions (``LOCKED_POSITIONS``) move from each archive's arrays into full-length index
        arrays (-1 for rows of archives not given); every given archive must cover exactly its index rows.
        """
        if set(index) & set(LOCKED_POSITIONS):
            raise SequenceError("the index already carries event positions")
        store = cls({stem: dict(arrays) for stem, arrays in events.items()}, dict(index), vocabulary)
        n = len(store)
        positions = {"start_event_index": np.full(n, -1, np.int64), "game_event_start": np.full(n, -1, np.int64),
                     "start_in_game": np.full(n, -1, np.int32)}
        for stem, arrays in store.events.items():
            rows = arrays.pop("index_rows", None)
            if rows is None or any(k not in arrays for k in positions) or stem not in store.archives:
                raise SequenceError(f"event file {stem} lacks the event positions of its rows")
            expected = np.flatnonzero(store.index["archive"] == store.archives.index(stem))
            if rows.shape != expected.shape or not np.array_equal(np.sort(rows), expected):
                raise SequenceError(f"event file {stem} positions do not cover its index rows exactly")
            for key, values in positions.items():
                values[rows] = arrays.pop(key)
        store.index.update(positions)
        return store


def slice_batch(store: SequenceStore, rows, k: int = DEFAULT_K) -> dict:
    """Last `k` events strictly before each row's start event, left-padded and offense-relative.

    Returns arrays of shape (len(rows), k) for every `SLICE_FIELDS` name plus a boolean `mask`.
    Only positions `[max(game start, start - k), start)` of the row's archive are ever read.
    """
    if type(k) is not int or k < 1:
        raise SequenceError("k must be a positive integer")
    rows = np.asarray(rows, dtype=np.int64).reshape(-1)
    if rows.size and (rows.min() < 0 or rows.max() >= len(store)):
        raise IndexError("row outside the store index")
    n = rows.size
    out = {name: np.full((n, k), pad, dtype=dtype) for name, (dtype, pad) in SLICE_FIELDS.items()}
    mask = np.zeros((n, k), dtype=bool)
    codes = store.index["archive"][rows]
    names = store.archives
    absent = sorted({names[c] for c in np.unique(codes)} - set(store.events))
    if absent:
        raise SequenceError(f"events of {absent} are not loaded (SequenceStore.load seasons)")
    for code in np.unique(codes):
        where = np.flatnonzero(codes == code)
        r = rows[where]
        start, lo = store.index["start_event_index"][r], store.index["game_event_start"][r]
        if (lo > start).any() or (lo < 0).any():
            raise SequenceError("corrupt store index")
        position = start[:, None] - k + np.arange(k)[None, :]
        valid = position >= lo[:, None]
        safe = np.where(valid, position, 0)
        ev = store.events[names[code]]
        offense = store.index["offense_side"][r][:, None]
        home_offense = offense == HOME
        side = ev["team_side"][safe]
        rotated = ev["court_side"][safe] == RIGHT
        values = {
            "token": ev["token"][safe],
            "team_side": np.where(side == NO_TEAM, NO_TEAM, np.where(home_offense, side, 1 - side)),
            "score_margin_offense": ev["score_margin_home"][safe] * np.where(home_offense, 1.0, -1.0),
            "x": np.where(rotated, 100.0 - ev["x"][safe], ev["x"][safe]),
            "y": np.where(rotated, 100.0 - ev["y"][safe], ev["y"][safe]),
        }
        for name in ("period", "clock", "seconds_since_prev", "is_foul_counted", "shot_result", "shot_distance",
                     "qualifier_bits", "possession_start", "action_number"):
            values[name] = ev[name][safe]
        for name, (dtype, pad) in SLICE_FIELDS.items():
            out[name][where] = np.where(valid, values[name], pad).astype(dtype)
        mask[where] = valid
    out["mask"] = mask
    return out


def slice_history(store: SequenceStore, possession, k: int = DEFAULT_K) -> dict:
    """One possession (a row number, or `(game_id, possession_number)`): `slice_batch` for that row."""
    row = store.row(*possession) if isinstance(possession, tuple) else int(possession)
    return {name: values[0] for name, values in slice_batch(store, [row], k).items()}


# ----------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cohort", type=Path, required=True, help="Stage 1 cohort run directory")
    parser.add_argument("--metadata", type=Path, required=True, help="the games.csv the cohort was built from")
    parser.add_argument("--output", type=Path, required=True, help="new output directory")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root for archive manifests")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--min-token-count", type=int, default=MIN_TOKEN_COUNT)
    args = parser.parse_args(argv)
    receipt = run(args.cohort, args.metadata, args.output, args.root, args.workers, args.min_token_count)
    # Counts and coverage rates only. Never outcomes, foul counts, event counts, scores or event-file sizes.
    print(json.dumps({"ok": receipt["ok"], "parser_version": receipt["parser_version"],
                      "rows_selected": receipt["rows_selected"], "counts": receipt["counts"],
                      "vocabulary_size": receipt["vocabulary"]["size"], "coverage": receipt["coverage"]},
                     sort_keys=True))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
