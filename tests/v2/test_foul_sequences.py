"""Stage 2 event-history store: causal slices, dev-only vocabulary, alignment, padding, refusals."""

from collections import Counter
import csv
import hashlib
import io
import json
import math
import shutil
import tarfile

import numpy as np
import pytest

from test_features import event
from whistle_research import foul_archives, foul_cohort, foul_guard, foul_lock, foul_parser
from whistle_research import foul_sequences as fs

GID = "0022000001"
META = {"home_team_id": 100, "away_team_id": 200, "home_tricode": "HOM", "away_tricode": "AWY"}
DEV, LOCKED = "cdnnba_2020.tar.xz", "cdnnba_2022.tar.xz"
DEV_GAMES, LOCKED_GAMES = ("0022000001", "0022000002"), ("0022200001",)
EXTRA_COLUMNS = ["descriptor", "qualifiers", "x", "y", "shotDistance", "side", "shotResult", "gameId"]


def rich_game(novel=False):
    """Four complete periods; shots with locations, rebounds, counted fouls, free throws, admin events.

    The home team wins, so the Stage 1 whole-game filter includes it. `novel` adds a shot descriptor and
    an administrative label that never occur in a development-season game.
    """
    actions, score = [], [0, 0]

    def add(n, kind, team, owner, clock, sub="", period=1, points=(0, 0), **kw):
        score[0] += points[0]
        score[1] += points[1]
        kw.setdefault("orderNumber", 10 * n)  # spaced, so an event can be inserted between two others
        actions.append(event(n, kind, team, owner, clock, sub, period=period, scoreHome=score[0],
                             scoreAway=score[1], **kw))

    for period in range(1, 5):
        b = period * 100
        add(b, "period", None, None, "PT12M00S", "start", period)
        add(b + 1, "3pt", 100, 100, "PT11M40S", "Jump Shot", period, (3, 0), descriptor="pullup", x=28.0, y=50.0,
            side="left", shotDistance=24.5, qualifiers="pointsinthepaint", shotResult="Made")
        add(b + 2, "3pt", 200, 200, "PT11M20S", "Jump Shot", period, descriptor="novelmove" if novel else "pullup",
            x=70.0, y=20.0, side="right", shotDistance=25.1, shotResult="Missed")
        add(b + 3, "rebound", 100, 100, "PT11M18S", "defensive", period)
        add(b + 4, "foul", 200, 100, "PT11M05S", "personal", period, descriptor="shooting", qualifiers="2freethrow")
        add(b + 5, "freethrow", 100, 100, "PT11M05S", "1 of 2", period, (1, 0), shotResult="Made")
        add(b + 6, "freethrow", 100, 100, "PT11M05S", "2 of 2", period, (1, 0), shotResult="Made")
        add(b + 7, "timeout", 200, None, "PT11M05S", "full", period, qualifiers="mandatory")
        if novel:
            add(b + 50, "stoppage", None, None, "PT11M05S", "novel", period, orderNumber=10 * (b + 7) + 5)
        add(b + 8, "2pt", 200, 200, "PT10M45S", "Jump Shot", period, (0, 2), descriptor="step back", x=80.0,
            y=60.0, side="right", shotDistance=14.0, shotResult="Made")
        add(b + 9, "turnover", 100, 100, "PT10M30S", "bad pass", period)
        add(b + 10, "2pt", 200, 200, "PT10M10S", "Hook", period, x=90.0, y=45.0, side="right", shotDistance=4.0,
            qualifiers="fromturnover, fastbreak", shotResult="Missed")
        add(b + 11, "rebound", 200, 200, "PT10M08S", "offensive", period)
        add(b + 12, "foul", 100, 200, "PT10M00S", "personal", period, descriptor="loose ball")
        add(b + 13, "2pt", 200, 200, "PT09M50S", "Dunk", period, (0, 2), x=94.0, y=50.0, side="right",
            shotDistance=0.5, qualifiers="2ndchance, newlabel", shotResult="Made")
        add(b + 14, "period", None, None, "PT00M00S", "end", period)
    add(500, "game", None, None, "PT00M00S", "end", 4)
    return actions


def ordered(actions):
    return sorted(actions, key=fs._parser_order)


def store_from(encodings, starts=None, vocabulary=None, name="fixture.tar.xz"):
    """In-memory store through the same builder/assemble path as `run`.

    `starts[g]` overrides the rows of encoding `g` with (start index, offense side) pairs; by default
    every reconstructed possession is a row.
    """
    builder, n = fs._ArchiveBuilder(), 0
    game_ids, numbers = [], []
    for g, enc in enumerate(encodings):
        pairs = (starts or {}).get(g)
        if pairs is None:
            pairs = [(p.start_index, fs.HOME if p.offense_team_id == enc.home_team_id else fs.AWAY)
                     for p in enc.possessions]
            numbers += [p.possession_number for p in enc.possessions]
        else:
            numbers += list(range(1, len(pairs) + 1))
        builder.add(enc, [(n + i, start, side) for i, (start, side) in enumerate(pairs)])
        game_ids += [enc.game_id] * len(pairs)
        n += len(pairs)
    vocabulary = vocabulary or fs.build_vocabulary(Counter(k for e in encodings for k in e.keys), 1)
    events, index = fs.assemble({name: {"archive": name, **builder.finish()}}, [name], vocabulary, n)
    index["game_id"] = np.asarray(game_ids, dtype="U10")
    index["possession_number"] = np.asarray(numbers, dtype=np.int32)
    assert not set(index) & set(fs.LOCKED_POSITIONS)  # event positions travel with the locked events only
    return fs.SequenceStore.from_arrays(events, index, vocabulary)


def assert_slices_equal(a, b):
    assert set(a) == set(b)
    for name in a:
        np.testing.assert_array_equal(a[name], b[name], err_msg=name)


# ----------------------------------------------------------------------------- encoding

def test_encode_game_follows_parser_order_and_encodes_history_fields():
    actions = rich_game()
    enc = fs.encode_game(actions, GID, META)
    result = foul_parser.reconstruct_game(foul_parser.DEFAULT_PARSER, actions, GID,
                                          {"home": "HOM", "away": "AWY"}, None)
    f = enc.fields
    numbers = list(f["action_number"])
    assert numbers == [e.action_number for e in result.events] == sorted(a["actionNumber"] for a in actions)
    at = {n: i for i, n in enumerate(numbers)}
    assert enc.keys[at[101]] == "3pt|jump shot|pullup" and enc.keys[at[104]] == "foul|personal|shooting"
    assert enc.keys[at[107]] == "timeout|full|" and enc.keys[at[100]] == "period|start|"
    assert enc.keys[at[108]] == "2pt|jump shot|step back"
    assert [f["team_side"][at[n]] for n in (100, 101, 102, 107)] == [fs.NO_TEAM, fs.HOME, fs.AWAY, fs.AWAY]
    # Running score before each event: NaN before the first scored event, then the earlier event's scores.
    assert math.isnan(f["score_margin_home"][0])
    assert [f["score_margin_home"][at[n]] for n in (101, 102, 105, 106, 107, 108, 109)] == [0, 3, 3, 4, 5, 5, 3]
    counted = {n for p in result.possessions for n in p.counted_foul_action_numbers}
    assert counted == {b + k for b in (100, 200, 300, 400) for k in (4, 12)}
    assert {n for n in numbers if f["is_foul_counted"][at[n]]} == counted
    assert [f["shot_result"][at[n]] for n in (101, 102, 103, 105, 110)] == [fs.MADE, fs.MISSED, fs.NO_SHOT,
                                                                           fs.MADE, fs.MISSED]
    assert f["x"][at[101]] == 28.0 and f["shot_distance"][at[102]] == np.float32(25.1)
    assert math.isnan(f["x"][at[103]]) and math.isnan(f["shot_distance"][at[104]])
    assert [f["court_side"][at[n]] for n in (101, 102, 103)] == [fs.LEFT, fs.RIGHT, fs.NO_COURT_SIDE]
    bit = fs.QUALIFIER_BIT
    assert f["qualifier_bits"][at[110]] == bit["fromturnover"] | bit["fastbreak"]
    assert f["qualifier_bits"][at[113]] == bit["2ndchance"] and enc.unknown_qualifiers == {"newlabel"}
    assert f["seconds_since_prev"][at[101]] == 20 and f["seconds_since_prev"][at[200]] == 0
    assert f["seconds_since_prev"][at[102]] == 20 and f["clock"][at[102]] == 680
    starts = [p.start_action_number for p in result.possessions]
    assert [numbers[p.start_index] for p in enc.possessions] == starts
    assert {n for n in numbers if f["possession_start"][at[n]]} == set(starts)
    assert [(p.possession_number, p.offense_team_id) for p in enc.possessions] == [
        (p.possession_number, p.offense_team_id) for p in result.possessions]
    assert all(arr.dtype == np.dtype(fs.EVENT_FIELDS[name]) and len(arr) == len(numbers) for name, arr in f.items())


def test_encode_game_uses_the_v8_prepared_heave():
    """A 2025-26 heave is tokenized as the 3pt miss v8 hands to v7, never as `heave`."""
    actions = rich_game()
    target = next(a for a in actions if a["actionNumber"] == 410)
    target.update(actionType="heave", subType="", descriptor="", shotResult="", personId="0", clock="PT10M10S")
    enc = fs.encode_game(actions, GID, META)
    i = list(enc.fields["action_number"]).index(410)
    assert enc.keys[i] == "3pt|jump shot|" and enc.fields["shot_result"][i] == fs.MISSED
    v7 = fs.encode_game(actions, GID, META, parser="canonical_candidate_v7")
    assert v7.keys[i] == "heave||"


def test_encode_game_refuses_metadata_team_mismatch():
    with pytest.raises(fs.SequenceError, match="team ids"):
        fs.encode_game(rich_game(), GID, {**META, "home_team_id": 999})


# ----------------------------------------------------------------------------- leakage

def _prefix_store(prefix_enc, offense_side, vocabulary):
    """A store whose single row starts one past the prefix's last event (nothing at or after it exists)."""
    return store_from([prefix_enc], starts={0: [(len(prefix_enc.keys), offense_side)]}, vocabulary=vocabulary)


def test_deleting_the_start_and_later_events_changes_no_slice():
    actions = rich_game()
    full = fs.encode_game(actions, GID, META)
    store = store_from([full])
    events = ordered(actions)
    checked = 0
    for row, p in enumerate(full.possessions):
        prefix = events[:p.start_index]
        teams = {a["teamTricode"] for a in prefix if a["teamId"] is not None}
        if teams != {"HOM", "AWY"}:  # the parser needs both teams' tricodes in the source
            continue
        enc = fs.encode_game(prefix, GID, META)
        # Every encoded field of the earlier events is unchanged without the start and later events.
        assert enc.keys == full.keys[:p.start_index]
        for name, values in enc.fields.items():
            np.testing.assert_array_equal(values, full.fields[name][:p.start_index], err_msg=name)
        side = fs.HOME if p.offense_team_id == full.home_team_id else fs.AWAY
        for k in (1, 5, 200):
            assert_slices_equal(fs.slice_history(store, row, k),
                                fs.slice_history(_prefix_store(enc, side, store.vocabulary), 0, k))
        sliced = fs.slice_history(store, row, 200)
        assert list(sliced["action_number"][sliced["mask"]]) == [a["actionNumber"] for a in prefix]
        checked += 1
    assert checked >= len(full.possessions) - 2


def _mutate_from(actions, start_number):
    """Change everything at and after the start event that leaves possession boundaries intact; add a foul."""
    out, seen = [], False
    for a in ordered(actions):
        a = dict(a)
        seen = seen or a["actionNumber"] == start_number
        if seen:
            a.update(scoreHome=a["scoreHome"] + 50, scoreAway=a["scoreAway"] + 7, descriptor="mutated",
                     x=1.0, y=99.0, shotDistance=77.0, side="left" if a.get("side") == "right" else "right",
                     qualifiers=",".join(filter(None, [a.get("qualifiers"), "fastbreak"])))
        out.append(a)
        if a["actionNumber"] == start_number:
            defense = 200 if a["possession"] == 100 else 100
            out.append(event(9000, "foul", defense, a["possession"], a["clock"], "personal", period=a["period"],
                             orderNumber=a["orderNumber"] + 1, scoreHome=a["scoreHome"], scoreAway=a["scoreAway"]))
    return out


def test_mutating_the_start_and_later_events_changes_no_slice():
    actions = rich_game()
    full = fs.encode_game(actions, GID, META)
    for p in full.possessions[2:]:
        mutated = fs.encode_game(_mutate_from(actions, int(full.fields["action_number"][p.start_index])), GID, META)
        twin = next(q for q in mutated.possessions if q.possession_number == p.possession_number)
        assert twin.start_index == p.start_index
        assert mutated.keys[:p.start_index] == full.keys[:p.start_index]
        for name, values in full.fields.items():
            np.testing.assert_array_equal(mutated.fields[name][:p.start_index], values[:p.start_index], err_msg=name)
        vocabulary = fs.build_vocabulary(Counter((*full.keys, *mutated.keys)), 1)
        side = fs.HOME if p.offense_team_id == full.home_team_id else fs.AWAY
        a = store_from([full], starts={0: [(p.start_index, side)]}, vocabulary=vocabulary)
        b = store_from([mutated], starts={0: [(twin.start_index, side)]}, vocabulary=vocabulary)
        assert_slices_equal(fs.slice_history(a, 0, 64), fs.slice_history(b, 0, 64))
        # The mutation reached the current possession (an added counted foul), yet no slice saw it.
        assert mutated.fields["is_foul_counted"][p.start_index:].sum() > full.fields["is_foul_counted"][
            p.start_index:].sum()


def test_overwriting_stored_events_at_and_after_the_start_changes_no_slice():
    store = store_from([fs.encode_game(rich_game(), GID, META), fs.encode_game(rich_game(), "0022000002", META)])
    rng = np.random.default_rng(20261211)
    for row in range(len(store)):
        before = fs.slice_history(store, row, 32)
        start = int(store.index["start_event_index"][row])
        stem = store.archives[int(store.index["archive"][row])]
        garbage = {name: values.copy() for name, values in store.events[stem].items()}
        for name in ("token", *fs.EVENT_FIELDS):
            values = garbage[name]
            values[start:] = rng.integers(1, 5, size=len(values) - start).astype(values.dtype)
        mutated = fs.SequenceStore({stem: garbage}, store.index, store.vocabulary)
        assert_slices_equal(before, fs.slice_history(mutated, row, 32))


# ----------------------------------------------------------------------------- slicing

def _toy_store():
    """Game A (2 events) then game B (3 events) in one archive; three rows."""
    nan = np.nan
    fields = {
        "action_number": [1, 2, 10, 11, 12], "team_side": [0, 1, 0, 1, 2], "period": [1, 1, 1, 1, 1],
        "clock": [720, 700, 720, 710, 705], "seconds_since_prev": [0, 20, 0, 10, 5],
        "score_margin_home": [nan, 0, nan, 5, -2], "is_foul_counted": [0, 1, 0, 1, 0],
        "shot_result": [0, 1, 0, 2, 0], "shot_distance": [nan, 3, nan, 20, nan], "x": [nan, 10, 90, nan, 40],
        "y": [nan, 20, 30, nan, 60], "court_side": [2, 0, 1, 1, 0], "qualifier_bits": [0, 4, 0, 1, 0],
        "possession_start": [0, 1, 1, 0, 1],
    }
    events = {name: np.asarray(values, dtype=fs.EVENT_FIELDS[name]) for name, values in fields.items()}
    events["token"] = np.asarray([2, 3, 4, 5, 6], dtype=fs.TOKEN_DTYPE)
    events["game_ids"] = np.asarray(["0022000001", "0022000002"])
    events["game_offsets"] = np.asarray([0, 2, 5])
    index = {"start_event_index": np.asarray([4, 5, 0]), "game_event_start": np.asarray([2, 2, 0]),
             "start_in_game": np.asarray([2, 3, 0]), "offense_side": np.asarray([fs.AWAY, fs.HOME, fs.HOME]),
             "archive": np.asarray([0, 0, 0]), "archive_names": np.asarray(["toy"]),
             "game_id": np.asarray(["0022000002", "0022000002", "0022000001"]),
             "possession_number": np.asarray([2, 3, 1])}
    return fs.SequenceStore({"toy": events}, index, [fs.PAD, fs.UNK, "a", "b", "c", "d", "e"])


def test_slice_left_pads_and_never_crosses_into_the_previous_game():
    s = fs.slice_history(_toy_store(), 0, 4)
    assert list(s["mask"]) == [False, False, True, True]
    assert list(s["action_number"]) == [-1, -1, 10, 11]  # game A's events 1, 2 never appear
    assert list(s["token"]) == [fs.PAD_ID, fs.PAD_ID, 4, 5]
    assert list(s["team_side"][:2]) == [fs.SIDE_PAD] * 2 and list(s["shot_result"][:2]) == [fs.SHOT_PAD] * 2
    assert all(s[name].shape == (4,) and s[name].dtype == np.dtype(dtype)
               for name, (dtype, _pad) in fs.SLICE_FIELDS.items())
    empty = fs.slice_history(_toy_store(), ("0022000001", 1), 3)
    assert not empty["mask"].any() and list(empty["action_number"]) == [-1, -1, -1]
    assert list(fs.slice_history(_toy_store(), 1, 2)["action_number"]) == [11, 12]


def test_slice_is_offense_relative():
    store = _toy_store()
    away = fs.slice_history(store, 0, 2)  # offense is the away team
    home = fs.slice_history(store, 1, 3)  # offense is the home team
    assert list(away["team_side"]) == [fs.DEFENSE, fs.OFFENSE]
    assert list(home["team_side"]) == [fs.OFFENSE, fs.DEFENSE, fs.NO_TEAM]
    assert math.isnan(away["score_margin_offense"][0]) and away["score_margin_offense"][1] == -5
    assert math.isnan(home["score_margin_offense"][0]) and list(home["score_margin_offense"][1:]) == [5, -2]
    # Right-basket coordinates are rotated so the attacked basket is on the left; NaN stays NaN.
    assert (away["x"][0], away["y"][0]) == (10, 70)
    assert math.isnan(away["x"][1]) and (home["x"][2], home["y"][2]) == (40, 60)
    assert list(home["is_foul_counted"]) == [0, 1, 0] and list(home["qualifier_bits"]) == [0, 1, 0]
    batch = fs.slice_batch(store, [0, 1], 3)
    assert batch["token"].shape == (2, 3)
    np.testing.assert_array_equal(batch["team_side"][1], home["team_side"])


def test_slice_refuses_bad_arguments():
    store = _toy_store()
    for k in (0, -1, 2.0):
        with pytest.raises(fs.SequenceError):
            fs.slice_history(store, 0, k)
    with pytest.raises(IndexError):
        fs.slice_batch(store, [3])
    with pytest.raises(KeyError):
        fs.slice_history(store, ("0022000009", 1))


# ----------------------------------------------------------------------------- vocabulary and alignment

def test_vocabulary_backoff_unknown_and_pad():
    counts = {"2pt|layup|driving": 30, "2pt|layup|": 5, "foul|personal|shooting": 19}
    vocabulary = fs.build_vocabulary(counts, 20)
    assert vocabulary == [fs.PAD, fs.UNK, "2pt|layup|driving", "2pt|layup|*"]
    ids = fs.token_ids(vocabulary, ["2pt|layup|driving", "2pt|layup|", "2pt|layup|novel",
                                    "foul|personal|shooting", "heave||"])
    assert list(ids) == [2, 3, 3, fs.UNK_ID, fs.UNK_ID] and ids.dtype == fs.TOKEN_DTYPE
    assert fs.token_key({"actionType": "2pt", "subType": "Jump  Shot", "descriptor": None}) == "2pt|jump shot|"
    with pytest.raises(fs.SequenceError):
        fs.build_vocabulary(counts, 0)


def test_align_game_refuses_any_mismatch():
    enc = fs.encode_game(rich_game(), GID, META)
    rows = [(i, p.possession_number, p.period, p.clock, p.offense_team_id, p.defense_team_id, p.start_type)
            for i, p in enumerate(enc.possessions)]
    aligned = fs.align_game(enc, rows)
    assert [a[1] for a in aligned] == [p.start_index for p in enc.possessions]
    assert {a[2] for a in aligned} == {fs.HOME, fs.AWAY}
    changed = [rows[:-1], rows + [rows[-1]], [rows[0][:3] + (rows[0][3] + 1,) + rows[0][4:], *rows[1:]],
               [rows[0][:4] + (rows[0][5], rows[0][4]) + rows[0][6:], *rows[1:]],
               [rows[1], rows[0], *rows[2:]]]
    for bad in changed:
        with pytest.raises(fs.SequenceError):
            fs.align_game(enc, bad)


def test_assemble_requires_exactly_one_start_per_selected_row():
    enc = fs.encode_game(rich_game(), GID, META)
    builder = fs._ArchiveBuilder()
    builder.add(enc, [(0, 1, fs.HOME), (0, 3, fs.HOME)])  # row 0 twice, row 1 never
    vocabulary = fs.build_vocabulary(Counter(enc.keys), 1)
    with pytest.raises(fs.SequenceError, match="exactly one start index"):
        fs.assemble({"x.tar.xz": builder.finish()}, ["x.tar.xz"], vocabulary, 2)


# ----------------------------------------------------------------------------- end to end

def _write_archive(path, games):
    columns = list(dict.fromkeys([*event(0), *EXTRA_COLUMNS]))
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=columns)
    writer.writeheader()
    for gid, actions in games:
        writer.writerows({**row, "gameId": gid} for row in actions)
    raw = text.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        member = tarfile.TarInfo("events.csv")
        member.size = len(raw)
        archive.addfile(member, io.BytesIO(raw))
    return path.read_bytes()


def _setup(root):
    """A development archive (two games) and a phase-1 protected archive (one game with novel labels)."""
    plan = {DEV: [(DEV_GAMES[0], rich_game()), (DEV_GAMES[1], rich_game())],
            LOCKED: [(LOCKED_GAMES[0], rich_game(novel=True))]}
    manifest, rows = [], []
    for name, games in plan.items():
        entry = foul_archives.ARCHIVES[name]
        (root / entry["cache"]).mkdir(parents=True, exist_ok=True)
        data = _write_archive(root / entry["cache"] / name, games)
        sha = hashlib.sha256(data).hexdigest()
        manifest.append({"file": name, "bytes": len(data), "sha256": sha})
        for gid, _actions in games:
            rows.append({"game_id": gid, "season": entry["season"], "game_type": entry["game_type"],
                         "postseason": 0, "date": "2020-12-22" if name == DEV else "2022-10-18",
                         "home_team_id": 100, "away_team_id": 200, "home_tricode": "HOM", "away_tricode": "AWY",
                         "archive": name, "archive_sha256": sha, "crew": "A|B|C"})
    assert {foul_archives.ARCHIVES[n]["manifest"] for n in plan} == {foul_archives.ARCHIVES[DEV]["manifest"]}
    (root / foul_archives.ARCHIVES[DEV]["manifest"]).write_text(json.dumps(manifest))
    metadata = root / "games.csv"
    with metadata.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*foul_cohort.METADATA_COLUMNS, "crew"])
        writer.writeheader()
        writer.writerows(rows)
    return metadata


def lock_phase(monkeypatch, phase):
    """Simulate the lock state (phase 1, or None = fully lifted) without git or network."""
    locked = list(foul_archives.PROTECTED_PHASE1) if phase == 1 else []
    state = {"phase_in_force": phase, "locked_seasons": locked, "phase1": {"reason": "simulated", "origin_main": None},
             "phase2": {"reason": "simulated"}, "repo_head": None}
    monkeypatch.setattr(foul_lock, "lock_state", lambda: dict(state))


SEASONS = ["2020-21", "2022-23"]


def tree(directory):
    return sorted(p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file())


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("sequences")
    metadata = _setup(root)
    cohort = foul_cohort.run(metadata, root / "cohort", root, workers=2)
    assert cohort["ok"]
    with (root / "cohort" / "cohort_ledger.csv").open() as stream:
        assert {r["game_id"]: r["status"] for r in csv.DictReader(stream)} == dict.fromkeys(
            (*DEV_GAMES, *LOCKED_GAMES), "included")
    receipt = fs.run(root / "cohort", metadata, root / "store", root, workers=2, min_token_count=1)
    return root, metadata, receipt


def test_end_to_end_alignment_and_strictly_earlier_slices(built, monkeypatch):
    root, _metadata, receipt = built
    assert receipt["ok"] and receipt["parser_version"] == "canonical_candidate_v8"
    lock_phase(monkeypatch, None)  # as after the freeze: every season readable
    store = fs.SequenceStore.load(root / "store", SEASONS, "unit test")
    selected = [json.loads(line) for line in (root / "cohort" / "rows.selected.jsonl").read_text().splitlines()]
    assert len(store) == len(selected) == receipt["rows_selected"]
    assert list(zip(store.index["game_id"], store.index["possession_number"])) == [
        (r["game_id"], r["possession_number"]) for r in selected]
    encodings = {gid: fs.encode_game(rich_game(novel=gid in LOCKED_GAMES), gid, META)
                 for gid in (*DEV_GAMES, *LOCKED_GAMES)}
    for row, r in enumerate(selected):
        enc = encodings[r["game_id"]]
        p = enc.possessions[r["possession_number"] - 1]
        assert int(store.index["start_in_game"][row]) == p.start_index
        stem = store.archives[int(store.index["archive"][row])]
        ev = store.events[stem]
        start = int(store.index["start_event_index"][row])
        assert ev["action_number"][start] == enc.fields["action_number"][p.start_index]
        assert store.index["offense_side"][row] == (fs.HOME if r["offense_team_id"] == 100 else fs.AWAY)
        sliced = fs.slice_history(store, row, 500)
        earlier = list(enc.fields["action_number"][:p.start_index])
        assert list(sliced["action_number"][sliced["mask"]]) == earlier
        later = set(enc.fields["action_number"][p.start_index:])
        assert later.isdisjoint(sliced["action_number"][sliced["mask"]])
    counts = {(c["season"], c["game_type"]): (c["games"], c["possessions"]) for c in receipt["counts"]}
    assert counts == {("2020-21", "regular_season"): (2, 48), ("2022-23", "regular_season"): (1, 24)}
    assert set(receipt["coverage"]) == {"2020-21", "2022-23"}
    assert receipt["unknown_qualifier_labels"] == {DEV: ["newlabel"], LOCKED: ["newlabel"]}


def test_end_to_end_vocabulary_comes_only_from_development_seasons(built, monkeypatch):
    root, _metadata, receipt = built
    vocabulary = json.loads((root / "store" / "vocabulary.json").read_text())
    assert vocabulary["archives"] == [DEV] and receipt["vocabulary"]["archives"] == [DEV]
    assert vocabulary["seasons"] == list(foul_archives.DEVELOPMENT)
    tokens = vocabulary["tokens"]
    assert tokens[:2] == [fs.PAD, fs.UNK]
    assert "3pt|jump shot|pullup" in tokens and "3pt|jump shot|novelmove" not in tokens
    assert not any(t.startswith("stoppage|novel") for t in tokens)
    lock_phase(monkeypatch, None)
    store = fs.SequenceStore.load(root / "store", ["2022-23"], "unit test")
    locked = store.events["cdnnba_2022"]
    at = {int(n): i for i, n in enumerate(locked["action_number"])}
    assert locked["token"][at[102]] == tokens.index("3pt|jump shot|*")  # unseen descriptor backs off
    assert locked["token"][at[150]] == fs.UNK_ID  # unseen label
    assert locked["token"][at[101]] == tokens.index("3pt|jump shot|pullup")
    assert receipt["coverage"]["2020-21"]["token_unk_rate"] == 0


def test_end_to_end_rerun_is_byte_identical_and_outputs_are_never_overwritten(built, tmp_path):
    root, metadata, _receipt = built
    fs.run(root / "cohort", metadata, tmp_path / "again", root, workers=1, min_token_count=1)
    first = tree(root / "store")
    assert first == tree(tmp_path / "again")
    assert set(first) == {"vocabulary.json", "index.npz", "receipt.json", "locked/events/manifest.json",
                          "locked/events/2020-21.cdnnba_2020.npz", "locked/events/2022-23.cdnnba_2022.npz"}
    for name in first:
        if name.startswith("locked/") and name.endswith(".npz"):
            continue  # compared through the manifest below (the guard refuses direct opens)
        assert (root / "store" / name).read_bytes() == (tmp_path / "again" / name).read_bytes(), name
    with pytest.raises(FileExistsError):
        fs.run(root / "cohort", metadata, tmp_path / "again", root, workers=1, min_token_count=1)


def test_load_refuses_a_tampered_store(built, tmp_path):
    root, _metadata, _receipt = built
    copy = tmp_path / "store"
    shutil.copytree(root / "store", copy)
    data = bytearray((copy / "index.npz").read_bytes())
    data[-30] ^= 1
    (copy / "index.npz").write_bytes(bytes(data))
    with pytest.raises(fs.SequenceError, match="index.npz"):
        fs.SequenceStore.load(copy, ["2020-21"], "unit test")
    shutil.rmtree(copy)
    shutil.copytree(root / "store", copy)
    event = copy / "locked" / "events" / "2020-21.cdnnba_2020.npz"
    event.write_bytes(event.read_bytes() + b"\0")
    with pytest.raises(fs.SequenceError, match="sha256"):
        fs.SequenceStore.load(copy, ["2020-21"], "unit test")


def test_events_are_locked_per_season(built, monkeypatch):
    """Stage 2 review L1: the event store (fouls, scores) is read only through foul_lock, season by season."""
    root, _metadata, receipt = built
    lock_phase(monkeypatch, 1)
    with pytest.raises(foul_lock.OutcomeLocked):
        fs.SequenceStore.load(root / "store", SEASONS, "must refuse")
    store = fs.SequenceStore.load(root / "store", ["2020-21"], "development")
    assert set(store.events) == {"cdnnba_2020"}
    dev_row = next(i for i, s in enumerate(store.index["season"]) if s == "2020-21")
    locked_row = next(i for i, s in enumerate(store.index["season"]) if s == "2022-23")
    assert fs.slice_history(store, dev_row, 5)["mask"].shape == (5,)
    with pytest.raises(fs.SequenceError, match="not loaded"):
        fs.slice_history(store, locked_row, 5)
    index_only = fs.SequenceStore.load_index(root / "store")
    assert index_only.events == {} and len(index_only) == receipt["rows_selected"]
    assert set(receipt["events_files"]) == {"2020-21.cdnnba_2020.npz", "2022-23.cdnnba_2022.npz"}
    assert all(set(e) == {"season", "sha256", "rows"} for e in receipt["events_files"].values())  # no sizes
    # Second review: the unlocked index holds no event position (consecutive starts give event counts),
    # the files are padded to a size fixed by their possessions, and history coverage is development-only.
    assert not set(index_only.index) & set(fs.LOCKED_POSITIONS)
    assert set(index_only.index) == {*fs.INDEX_FIELDS, "archive_names"}
    sizes = {name: (root / "store" / "locked" / "events" / name).stat().st_size for name in receipt["events_files"]}
    padding = json.loads((root / "store" / "locked" / "events" / "manifest.json").read_text())["padding"]
    for name, entry in receipt["events_files"].items():
        assert sizes[name] == padding["base"] + padding["per_row"] * entry["rows"]
    assert {e["rows"] for e in receipt["events_files"].values()} == {
        int((index_only.index["season"] == s).sum()) for s in ("2020-21", "2022-23")}
    assert "history_at_least_50" in receipt["coverage"]["2020-21"]
    assert set(receipt["coverage"]["2022-23"]) == {"token_unk_rate", "token_backoff_rate", "history_coverage"}
    assert set(receipt["files"]) == {"vocabulary.json", "index.npz"}
    foul_guard.install()
    try:
        for name in receipt["events_files"]:
            with pytest.raises(foul_guard.TargetFileAccess):
                np.load(root / "store" / "locked" / "events" / name)
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()


@pytest.mark.parametrize("tamper, match", [
    ("not_ok", "not ok"),
    ("rows", "rows.selected.jsonl differs"),
    ("ledger", "cohort_ledger.csv differs"),
    ("metadata", "metadata differs"),
])
def test_run_refuses_untrusted_inputs(built, tmp_path, tamper, match):
    root, metadata, _receipt = built
    cohort = tmp_path / "cohort"
    shutil.copytree(root / "cohort", cohort)
    if tamper == "not_ok":
        receipt = json.loads((cohort / "receipt.json").read_text())
        (cohort / "receipt.json").write_text(json.dumps({**receipt, "ok": False}))
    elif tamper == "rows":
        lines = (cohort / "rows.selected.jsonl").read_text().splitlines(keepends=True)
        (cohort / "rows.selected.jsonl").write_text("".join(lines[:-1]))
    elif tamper == "ledger":
        with (cohort / "cohort_ledger.csv").open("a") as stream:
            stream.write("\n")
    else:
        changed = tmp_path / "games.csv"
        changed.write_text(metadata.read_text().replace("A|B|C", "A|B|D"))
        metadata = changed
    with pytest.raises(fs.SequenceError, match=match):
        fs.run(cohort, metadata, tmp_path / "out", root, workers=1, min_token_count=1)
    assert not (tmp_path / "out").exists()


def test_selected_rows_must_cover_exactly_the_included_games(built, tmp_path):
    root, metadata, _receipt = built
    games, _ = foul_cohort.load_metadata(metadata)
    path = tmp_path / "rows.selected.jsonl"
    lines = (root / "cohort" / "rows.selected.jsonl").read_text().splitlines(keepends=True)
    path.write_text("".join([*lines[:3], *lines[30:], lines[3]]))  # one game's rows split apart
    with pytest.raises(fs.SequenceError, match="not contiguous|increasing"):
        fs.read_selected(path, games)
    path.write_text(lines[1] + lines[0])
    with pytest.raises(fs.SequenceError, match="increasing"):
        fs.read_selected(path, games)


def test_main_installs_the_guard_and_prints_counts_and_rates_only(built, tmp_path, capsys):
    root, metadata, _receipt = built
    foul_guard.uninstall()
    foul_guard.reset_violations()
    try:
        code = fs.main(["--cohort", str(root / "cohort"), "--metadata", str(metadata), "--output",
                        str(tmp_path / "out"), "--root", str(root), "--workers", "1", "--min-token-count", "1"])
        assert foul_guard.is_installed() and foul_guard.violations() == []
    finally:
        foul_guard.uninstall()
    printed = json.loads(capsys.readouterr().out)
    assert code == 0
    assert set(printed) == {"ok", "parser_version", "rows_selected", "counts", "vocabulary_size", "coverage"}
    text = json.dumps(printed)
    assert "outcome" not in text and "foul" not in text and "score" not in text and "bytes" not in text
    receipt = json.loads((tmp_path / "out" / "receipt.json").read_text())
    assert "outcome" not in json.dumps(receipt) and "bytes_total" not in receipt
