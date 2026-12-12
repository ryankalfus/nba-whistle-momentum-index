"""Offline tests of the foul-predictor sequence models (``whistle_research.foul_seqmodel``).

Torch-free parts (splits, scaling, event encoding, the dataset's history slices) always run; network tests
skip when the optional torch extra is not installed. Every fixture is synthetic and follows the Stage 2
contracts (``foul_sequences.SequenceStore`` layout, ``foul_features`` keys and feature columns,
``foul_lock`` target files for development seasons only).
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from foul_stage4_fixtures import accept_synthetic_stage2
from whistle_research import foul_features, foul_guard, foul_lock, foul_model, foul_sequences as fs, foul_spec
from whistle_research import foul_seqmodel as sm
from whistle_research.foul_state import PREV_END

DEV = ("2020-21", "2021-22")


# ----------------------------------------------------------------------------- synthetic fixtures

def synthetic_store(n_games=8, events=48, possessions=10, seasons=DEV, seed=0, vocab=10):
    """One archive; every game's first possession starts at its first event (empty history)."""
    rng = np.random.default_rng(seed)
    cols = {name: [] for name in fs.EVENT_FIELDS}
    tokens, game_ids, offsets = [], [], [0]
    index = {k: [] for k in ("start_event_index", "game_event_start", "start_in_game", "offense_side", "archive",
                             "game_id", "possession_number", "season", "game_type")}
    for g in range(n_games):
        season = seasons[g % len(seasons)]
        gid = f"00{2 if g % 3 else 4}{season[2:4]}{g:05d}"
        base = offsets[-1]
        starts = np.concatenate([[0], np.sort(rng.choice(np.arange(1, events), possessions - 1, replace=False))])
        clock = np.linspace(720, 1, events)
        for i in range(events):
            cols["action_number"].append(1000 * (g + 1) + i)
            cols["team_side"].append(int(rng.integers(0, 3)))
            cols["period"].append(1 + (4 * i) // events)
            cols["clock"].append(float(clock[i]))
            cols["seconds_since_prev"].append(0.0 if i == 0 else float(clock[i - 1] - clock[i]))
            cols["score_margin_home"].append(np.nan if i == 0 else float(rng.integers(-15, 16)))
            cols["is_foul_counted"].append(int(rng.random() < 0.15))
            cols["shot_result"].append(int(rng.integers(0, 3)))
            cols["shot_distance"].append(np.nan if rng.random() < 0.5 else float(rng.integers(0, 30)))
            cols["x"].append(np.nan if rng.random() < 0.3 else float(rng.uniform(0, 100)))
            cols["y"].append(np.nan if rng.random() < 0.3 else float(rng.uniform(0, 100)))
            cols["court_side"].append(int(rng.integers(0, 3)))
            cols["qualifier_bits"].append(int(rng.integers(0, 1 << len(fs.QUALIFIERS))))
            cols["possession_start"].append(int(i in set(starts.tolist())))
            tokens.append(int(rng.integers(2, vocab)))
        for p, s in enumerate(starts):
            index["start_event_index"].append(base + s)
            index["game_event_start"].append(base)
            index["start_in_game"].append(s)
            index["offense_side"].append(int(rng.integers(0, 2)))
            index["archive"].append(0)
            index["game_id"].append(gid)
            index["possession_number"].append(p + 1)
            index["season"].append(season)
            index["game_type"].append("playoffs" if gid[2] == "4" else "regular_season")
        game_ids.append(gid)
        offsets.append(base + events)
    ev = {name: np.asarray(values, dtype=fs.EVENT_FIELDS[name]) for name, values in cols.items()}
    ev["token"] = np.asarray(tokens, dtype=fs.TOKEN_DTYPE)
    ev["game_ids"] = np.asarray(game_ids, dtype="U10")
    ev["game_offsets"] = np.asarray(offsets, dtype=np.int64)
    idx = {"start_event_index": np.asarray(index["start_event_index"], np.int64),
           "game_event_start": np.asarray(index["game_event_start"], np.int64),
           "start_in_game": np.asarray(index["start_in_game"], np.int32),
           "offense_side": np.asarray(index["offense_side"], np.int8),
           "archive": np.asarray(index["archive"], np.int8), "archive_names": np.asarray(["synthetic"], dtype="U32"),
           "game_id": np.asarray(index["game_id"], dtype="U10"),
           "possession_number": np.asarray(index["possession_number"], np.int32),
           "season": np.asarray(index["season"], dtype="U16"), "game_type": np.asarray(index["game_type"], "U16")}
    vocabulary = [fs.PAD, fs.UNK, *(f"kind{i}|sub|" for i in range(vocab - 2))]
    return fs.SequenceStore({"synthetic": ev}, idx, vocabulary)


def synthetic_frame(store, seed=1, all_columns=False):
    """Feature rows (keys + MAIN_TREE_FEATURES, or every FEATURE_COLUMNS) and a learnable target ``y``."""
    rng = np.random.default_rng(seed)
    n = len(store)
    frame = pd.DataFrame({"game_id": store.index["game_id"].astype(str),
                          "possession_number": store.index["possession_number"].astype(np.int64),
                          "season": store.index["season"].astype(str),
                          "game_type": store.index["game_type"].astype(str)})
    frame["date"] = [f"2021-01-{1 + int(g[-2:]) % 28:02d}" for g in frame["game_id"]]
    frame["archive"] = "synthetic"
    columns = foul_features.FEATURE_COLUMNS if all_columns else sm.FEATURE_COLUMNS
    for column in columns:
        if column == "prev_end":
            frame[column] = pd.Series([None if rng.random() < 0.1 else PREV_END[int(rng.integers(0, len(PREV_END)))]
                                       for _ in range(n)], dtype=object)
        elif column in ("offense_team_id", "defense_team_id"):
            frame[column] = rng.integers(1610612737, 1610612767, n)
        else:
            values = rng.normal(size=n)
            values[rng.random(n) < 0.1] = np.nan
            frame[column] = values
    last = fs.slice_batch(store, np.arange(n), 1)
    signal = 1.5 * np.nan_to_num(frame[sm.FEATURE_COLUMNS[1]].to_numpy(float)) + 2.0 * last["is_foul_counted"][:, 0]
    frame["y"] = (rng.random(n) < 1 / (1 + np.exp(-(signal - 1.5)))).astype(np.int8)
    return frame


@pytest.fixture(scope="module", autouse=True)
def _synthetic_stage2():
    with accept_synthetic_stage2():
        yield


@pytest.fixture(scope="module")
def store():
    return synthetic_store()


@pytest.fixture(scope="module")
def frame(store):
    return synthetic_frame(store)


def _split(frame):
    season = frame["season"]
    return frame[season == DEV[0]].reset_index(drop=True), frame[season == DEV[1]].reset_index(drop=True)


SMALL = sm.SeqConfig("gru", 8, 1, 8)


# ----------------------------------------------------------------------------- declarations and splits

def test_declared_grid_and_constants():
    assert sm.NETWORKS == foul_spec.FINAL_NETWORKS and sm.HEADS == foul_spec.SEQUENCE_HEADS
    for network in sm.NETWORKS:
        grid = sm.network_grid(network)
        if network == "nn_features":
            assert grid == (sm.FEATURES_ONLY,)
            continue
        assert len(grid) == 12 and len({c.key for c in grid}) == 12  # per (head, architecture)
        assert {c.arch for c in grid} == {sm.NETWORK_PARTS[network][1]} and {c.k for c in grid} == {50, 100, 200}
        assert {c.layers for c in grid} == {1, 2} and {c.hidden for c in grid} == {64, 128}
        assert [(c.k, c.layers, c.hidden) for c in grid] == [
            (k, n, h) for k in (50, 100, 200) for n in (1, 2) for h in (64, 128)]  # declared order
    assert (sm.STEP_A_GAME_FRACTION, sm.STEP_A_MAX_EPOCHS, sm.STEP_B_TOP, sm.STEP_B_MAX_EPOCHS, sm.PATIENCE) == (
        0.5, 6, 2, 15, 2)
    assert (sm.BATCH_SIZE, sm.LEARNING_RATE, sm.WEIGHT_DECAY, sm.GRAD_CLIP_NORM, sm.DROPOUT, sm.HEAD_HIDDEN) == (
        512, 1e-3, 1e-2, 1.0, 0.1, 128)
    assert sm.CLOCK_SCALE == foul_spec.SEQUENCE_EVENT_SCALING["clock_scale"] == 720.0
    json.dumps(sm.constants(), allow_nan=False)
    assert "action_number" not in sm.EVENT_NUMERIC
    assert not set(sm.FEATURE_COLUMNS) & (foul_features.TARGET_LIKE | set(sm.TARGETS))
    assert not {"offense_team_id", "defense_team_id", "previous_foul_1", "recent_foul"} & set(sm.FEATURE_COLUMNS)
    order = np.random.default_rng(foul_spec.stream("sequence_batches", 3)).permutation(40)
    assert np.array_equal(sm.batch_rng(3).permutation(40), order)  # [SEED, 7000, 2, e]


def test_network_configuration_rules():
    with pytest.raises(sm.SeqModelError):
        sm.SeqModel("nn_fused_gru")
    with pytest.raises(sm.SeqModelError):
        sm.SeqModel("nn_features", SMALL)
    with pytest.raises(sm.SeqModelError):
        sm.SeqModel("seq_only_transformer", SMALL)  # a GRU configuration for the Transformer network
    with pytest.raises(sm.SeqModelError):
        sm.SeqConfig("lstm", 8, 1, 8)
    with pytest.raises(sm.SeqModelError):
        sm.SeqConfig("transformer", 8, 1, 6)
    assert sm.SeqModel("nn_features").config == sm.FEATURES_ONLY
    with pytest.raises(sm.SeqModelError):
        sm.make("lightgbm")


def test_splits_never_fit_test_seasons_and_accept_split_objects():
    assert sm.DEV_SPLIT.tuning_train == ("2020-21",) and sm.DEV_SPLIT.tuning_eval == ("2021-22",)
    assert sm.DEV_SPLIT.final_train == ("2020-21",)  # the runner's dev mode scores 2021-22 with these models
    assert sm.REAL_SPLIT.tuning_eval == ("2023-24",) and sm.REAL_SPLIT.final_train == foul_spec.TRAINING_SEASONS
    for bad in (("2024-25",), ("2025-26",)):
        with pytest.raises(sm.SeqModelError):
            sm.Split("x", ("2020-21",), bad, ("2020-21", *bad))
    with pytest.raises(sm.SeqModelError):
        sm.Split("x", ("2020-21",), ("2020-21",), ("2020-21",))
    with pytest.raises(sm.SeqModelError):
        sm.Split("x", ("2020-21",), ("2021-22",), ("2021-22",))

    class Other:
        name, tuning_train, tuning_eval, final_train = "o", ["2020-21"], ["2021-22"], ["2020-21", "2021-22"]
    assert sm.as_split(Other()) == sm.Split("o", ("2020-21",), ("2021-22",), ("2020-21", "2021-22"))
    assert sm.as_split({"name": "dev", "tuning_train": ["2020-21"], "tuning_eval": ["2021-22"],
                        "final_train": ["2020-21"]}) == sm.DEV_SPLIT
    assert sm.as_split("real") is sm.REAL_SPLIT


def test_subsample_is_whole_games_of_stream_7000_1(frame):
    a = sm.subsample_games(frame, 0.5)
    pd.testing.assert_frame_equal(a, sm.subsample_games(frame, 0.5))
    games = np.unique(frame["game_id"].astype(str))
    keep = math.floor(0.5 * len(games) + 0.5)
    order = np.random.default_rng(foul_spec.stream("sequence_subsample")).permutation(len(games))
    assert set(a["game_id"]) == set(games[order[:keep]])
    for gid, part in a.groupby("game_id"):
        assert len(part) == (frame["game_id"] == gid).sum()


# ----------------------------------------------------------------------------- hand-built features

def test_scaler_uses_training_statistics_only(frame):
    train, evaluation = _split(frame)
    shifted = evaluation.copy()
    column = sm.FEATURE_COLUMNS[0]
    shifted[column] = shifted[column] + 100.0
    scaler = sm.fit_scaler(train)
    j = scaler.names.index(column)
    x_train = scaler.transform(train)
    finite = train[column].notna().to_numpy()
    assert abs(x_train[finite, j].mean()) < 1e-5
    assert np.allclose(scaler.transform(shifted)[shifted[column].notna().to_numpy(), j], sm.FEATURE_Z_CLIP)
    shuffled = sm.fit_scaler(train.sample(frac=1.0, random_state=3))  # row order does not matter
    assert np.allclose(shuffled.mean, scaler.mean) and np.allclose(shuffled.scale, scaler.scale)
    assert sm.FeatureScaler.from_json(json.loads(json.dumps(scaler.to_json()))) == scaler


def test_scaler_missing_indicators_and_prev_end_one_hot(frame):
    scaler = sm.fit_scaler(frame)
    x = scaler.transform(frame)
    names = scaler.names
    assert x.dtype == np.float32 and x.shape == (len(frame), len(names)) and np.isfinite(x).all()
    column = sm.FEATURE_COLUMNS[0]
    miss = frame[column].isna().to_numpy()
    assert miss.any()
    assert (x[miss, names.index(column)] == 0).all() and (x[:, names.index(f"{column}_missing")] == miss).all()
    one_hot = x[:, [names.index(f"prev_end={level}") for level in PREV_END] + [names.index("prev_end_missing")]]
    assert (one_hot.sum(axis=1) == 1).all()
    assert (one_hot[:, -1] == frame["prev_end"].isna().to_numpy()).all()
    bad = frame.copy()
    bad.loc[0, "prev_end"] = "not_a_category"
    with pytest.raises(sm.SeqModelError, match="undeclared"):
        scaler.transform(bad)
    with pytest.raises(sm.SeqModelError, match="target-like"):
        sm.fit_scaler(frame.assign(y_any=0), (*sm.FEATURE_COLUMNS, "y_any"))
    with pytest.raises(foul_guard.ForbiddenPredictor):
        sm.fit_scaler(frame.assign(outcome=0), (*sm.FEATURE_COLUMNS, "outcome"))


# ----------------------------------------------------------------------------- dataset and history slices

def test_dataset_shapes(store, frame):
    scaler = sm.fit_scaler(frame)
    data = sm.SeqDataset(store, sm.align_rows(frame, store), scaler.transform(frame), frame["y"], k=16)
    batch = data.batch(np.arange(5))
    assert batch["tokens"].shape == batch["side"].shape == batch["shot"].shape == batch["period"].shape == (5, 16)
    assert batch["numeric"].shape == (5, 16, len(sm.EVENT_NUMERIC)) and batch["numeric"].dtype == np.float32
    assert batch["mask"].dtype == bool and batch["features"].shape == (5, len(scaler.names))
    assert batch["y"].shape == (5,) and np.isfinite(batch["numeric"]).all()
    item = data[3]
    assert item["tokens"].shape == (16,) and item["features"].shape == (len(scaler.names),)
    assert len(data) == len(frame)
    without = sm.SeqDataset(store, sm.align_rows(frame, store), None, None, k=None).batch([0, 1])
    assert without == {}


def test_dataset_reads_only_events_strictly_before_the_start(store, frame):
    rows = sm.align_rows(frame, store)
    k = 12
    data = sm.SeqDataset(store, rows, k=k)
    ev = store.events["synthetic"]
    for i in range(0, len(frame), 7):
        r = rows[i]
        start, lo = store.index["start_event_index"][r], store.index["game_event_start"][r]
        sliced = fs.slice_batch(store, [r], k)
        real = sliced["action_number"][0][sliced["mask"][0]]
        assert (real < ev["action_number"][start]).all() and (real >= ev["action_number"][lo]).all()
        assert sliced["mask"][0].sum() == min(k, start - lo)
        before = data.batch([i])
        assert before["mask"].sum() == min(k, start - lo)
        if start > lo:
            assert before["tokens"][0, -1] == ev["token"][start - 1]
        # Overwrite the start event and everything after it (this and later games): nothing changes.
        garbage = {name: values.copy() for name, values in ev.items()}
        for name in fs.EVENT_FIELDS:
            if garbage[name].dtype.kind == "f":
                garbage[name][start:] = 77.0
            elif name != "action_number":
                garbage[name][start:] = 1
        garbage["token"][start:] = 3
        mutated = fs.SequenceStore({"synthetic": garbage}, store.index, store.vocabulary)
        after = sm.SeqDataset(mutated, rows, k=k).batch([i])
        for name in before:
            np.testing.assert_array_equal(before[name], after[name])


def test_first_possession_of_a_game_has_an_empty_history(store, frame):
    rows = sm.align_rows(frame, store)
    first = np.flatnonzero(store.index["start_in_game"][rows] == 0)
    batch = sm.SeqDataset(store, rows, k=8).batch(first)
    assert not batch["mask"].any() and (batch["tokens"] == fs.PAD_ID).all() and (batch["numeric"] == 0).all()
    assert (batch["side"] == fs.SIDE_PAD).all() and (batch["period"] == 0).all()


def test_align_rows_refuses_unknown_rows(store, frame):
    rows = sm.align_rows(frame, store)
    assert (store.index["game_id"][rows] == frame["game_id"].to_numpy()).all()
    with pytest.raises(sm.SeqModelError, match="missing"):
        sm.align_rows(frame.assign(possession_number=frame["possession_number"] + 1000), store)
    with pytest.raises(sm.SeqModelError, match="seasons"):
        sm.align_rows(frame.assign(season="2022-23"), store)


def test_log_loss_clips():
    assert sm.log_loss([1, 0], [1.0, 0.0]) == pytest.approx(-math.log(1 - sm.PROB_CLIP))
    assert sm.log_loss([1, 0], [0.5, 0.5]) == pytest.approx(math.log(2))


# ----------------------------------------------------------------------------- networks (torch)

@pytest.fixture(scope="module")
def torch():
    return pytest.importorskip("torch")


@pytest.mark.parametrize("network", sm.NETWORKS)
def test_network_output_shapes(torch, store, frame, network):
    head, arch = sm.NETWORK_PARTS[network]
    config = sm.FEATURES_ONLY if head == "nn_features" else sm.SeqConfig(arch, 8, 2, 8)
    scaler = sm.fit_scaler(frame)
    net = sm.FoulNet(network, config, len(scaler.names), len(store.vocabulary))
    data = sm.SeqDataset(store, sm.align_rows(frame, store), scaler.transform(frame) if head != "seq_only" else None,
                         k=config.k)
    first = np.flatnonzero(store.index["start_in_game"] == 0)[:2]  # empty histories are well defined
    batch = sm._to_tensors(data.batch(np.concatenate([np.arange(6), first])), "cpu")
    net.eval()
    with torch.no_grad():
        out = net(batch)
    assert out.shape == (8,) and torch.isfinite(out).all()
    assert (net.encoder is None) == (head == "nn_features") and (net.feature_layer is None) == (head == "seq_only")
    if arch == "transformer":
        assert tuple(net.encoder.position.shape) == (1, config.k + 1, config.hidden)  # K events + summary token


def test_encoder_refuses_a_different_k(torch, store, frame):
    net = sm.FoulNet("seq_only_transformer", sm.SeqConfig("transformer", 8, 1, 8), 0, len(store.vocabulary))
    batch = sm._to_tensors(sm.SeqDataset(store, sm.align_rows(frame, store), k=16).batch([0, 1]), "cpu")
    with pytest.raises(sm.SeqModelError, match="K="):
        net(batch)


@pytest.mark.parametrize("head,config", [("nn_fused_gru", SMALL),
                                         ("seq_only_transformer", sm.SeqConfig("transformer", 8, 1, 8)),
                                         ("nn_features", None)])
def test_cpu_training_is_deterministic(torch, store, frame, head, config):
    train, evaluation = _split(frame)
    fits = [sm.make(head, config, store=store, device="cpu").fit(train, train["y"], epochs=2) for _ in range(2)]
    a, b = (sm._state_arrays(m.net_) for m in fits)
    assert a.keys() == b.keys() and all(np.array_equal(a[name], b[name]) for name in a)
    np.testing.assert_array_equal(fits[0].predict_foul(evaluation), fits[1].predict_foul(evaluation))
    assert fits[0].epochs_trained_ == 2 and fits[0].best_epoch_ == 2 and fits[0].best_holdout_log_loss_ is None
    other = sm.SeqModel(head, config, store=store, device="cpu", seed=sm.SEED + 1).fit(train, train["y"], epochs=2)
    assert not np.array_equal(other.predict_foul(evaluation), fits[0].predict_foul(evaluation))


def test_early_stopping_keeps_the_best_epoch(torch, store, frame):
    train, evaluation = _split(frame)
    model = sm.make("nn_fused_gru", SMALL, store=store, device="cpu")
    model.fit(train, train["y"], eval_frame=evaluation, eval_y=evaluation["y"], max_epochs=4, patience=1)
    losses = [h["holdout_log_loss"] for h in model.history_]
    assert model.best_epoch_ == int(np.argmin(losses)) + 1 and model.best_holdout_log_loss_ == min(losses)
    assert model.epochs_trained_ <= 4 and all(h["train_seconds"] > 0 for h in model.history_)
    assert sm.log_loss(evaluation["y"], model.predict_foul(evaluation)) == pytest.approx(model.best_holdout_log_loss_,
                                                                                         abs=1e-12)
    with pytest.raises(sm.SeqModelError):
        model.fit(train, train["y"])
    with pytest.raises(sm.SeqModelError):
        model.fit(train, train["y"], epochs=1, eval_frame=evaluation, eval_y=evaluation["y"])
    with pytest.raises(sm.SeqModelError, match="aligned"):
        model.fit(train, train["y"], eval_frame=evaluation, eval_y=evaluation["y"][:-1])


@pytest.mark.parametrize("head,config", [("nn_fused_transformer", sm.SeqConfig("transformer", 8, 2, 8)),
                                         ("seq_only_gru", SMALL), ("nn_features", None)])
def test_save_load_gives_identical_predictions(torch, store, frame, tmp_path, head, config):
    train, evaluation = _split(frame)
    model = sm.make(head, config, store=store, device="cpu").fit(train, train["y"], epochs=1)
    before = model.predict_foul(evaluation)
    info = model.save(tmp_path / "m")
    assert {p.name for p in (tmp_path / "m").iterdir()} == {sm.STATE_FILE, sm.SIDECAR_FILE, sm.SUMS_FILE}
    loaded = sm.SeqModel.load(tmp_path / "m", store=store)
    np.testing.assert_array_equal(loaded.predict_foul(evaluation), before)
    np.testing.assert_array_equal(loaded.predict_proba(evaluation)[:, 1], before)
    sidecar = json.loads((tmp_path / "m" / sm.SIDECAR_FILE).read_text())
    assert sidecar["state_sha256"] == info["state_sha256"] and sidecar["training"]["device"] == "cpu"
    assert sidecar["config_key"] == model.config.key and sidecar["feature_names"] == model.scaler_.names
    model.save(tmp_path / "again")  # identical weights -> byte-identical state file
    assert (tmp_path / "again" / sm.STATE_FILE).read_bytes() == (tmp_path / "m" / sm.STATE_FILE).read_bytes()
    with pytest.raises(FileExistsError):
        model.save(tmp_path / "m")
    state = bytearray((tmp_path / "m" / sm.STATE_FILE).read_bytes())
    state[-40] ^= 1
    (tmp_path / "m" / sm.STATE_FILE).write_bytes(bytes(state))
    with pytest.raises(sm.SeqModelError, match="sha256"):
        sm.SeqModel.load(tmp_path / "m", store=store)


def test_vocabulary_mismatch_is_refused(torch, store, frame):
    train, evaluation = _split(frame)
    model = sm.make("seq_only_gru", SMALL, store=store, device="cpu").fit(train, train["y"], epochs=1)
    other = fs.SequenceStore(store.events, store.index, [*store.vocabulary[:-1], "renamed|x|"])
    with pytest.raises(sm.SeqModelError, match="vocabulary"):
        model.predict_foul(evaluation, other)


def test_search_early_stops_on_the_main_holdout_and_scores_the_tuning_season(torch, store, frame, monkeypatch):
    grid = (sm.SeqConfig("gru", 8, 1, 8), sm.SeqConfig("gru", 8, 1, 16), sm.SeqConfig("gru", 16, 1, 8))
    train, evaluation = _split(frame)
    held = foul_model.holdout_mask(train["game_id"].to_numpy())
    fit_rows = train[~held].reset_index(drop=True)
    results = [sm.search("nn_fused_gru", train, evaluation, store, grid=grid, device="cpu",
                         max_epochs={"a": 2, "b": 2}) for _ in range(2)]
    result = results[0]
    runs = result["runs"]
    assert [r["step"] for r in runs] == ["a"] * 3 + ["b"] * 2
    assert result["holdout"]["games"] == foul_spec.holdout_size(train["game_id"].nunique())
    sub = sm.subsample_games(fit_rows)  # 50% of the NON-holdout tuning-fold training games
    assert all(r["train_games"] == sub["game_id"].nunique() and r["train_rows"] == len(sub) for r in runs[:3])
    assert all(r["train_rows"] == len(fit_rows) for r in runs[3:])
    step_a = sorted(runs[:3], key=lambda r: (r["tuning_log_loss"], [c.key for c in grid].index(r["config"])))
    assert sorted(result["step_b_candidates"]) == sorted(r["config"] for r in step_a[:2])
    best_b = min(runs[3:], key=lambda r: (r["tuning_log_loss"], [c.key for c in grid].index(r["config"])))
    assert result["chosen_key"] == best_b["config"] and result["epochs"] == best_b["best_epoch"]
    # the tuning score is the evaluation season's log loss of the best-holdout-epoch weights
    assert sm.log_loss(evaluation["y"], result["tuning_predictions"]) == pytest.approx(best_b["tuning_log_loss"])
    assert [r["tuning_log_loss"] for r in runs] == [r["tuning_log_loss"] for r in results[1]["runs"]]
    features_only = sm.search("nn_features", train, evaluation, None, device="cpu", max_epochs={"b": 2})
    assert [r["step"] for r in features_only["runs"]] == ["b"] and features_only["chosen_key"] == "features_only"


# ----------------------------------------------------------------------------- CLI end to end (torch)

def _write_inputs(root, store, frame):
    """A Stage 2-shaped features dir (locked feature table, receipt, foul_lock targets) and a sequence store dir.

    The store keeps one event archive per season (``locked/events/<season>.<archive>.npz``, as Stage 2 writes
    it); both archives hold the synthetic events, so every row's start index stays valid.
    """
    features_dir, sequences_dir = root / "features", root / "sequences"
    features_dir.mkdir()
    full = synthetic_frame(store, all_columns=True)
    full[list(sm.FEATURE_COLUMNS)] = frame[list(sm.FEATURE_COLUMNS)]
    table = full[[*foul_features.KEYS, *foul_features.FEATURE_COLUMNS]]
    foul_lock.write_locked_frame(table, features_dir, foul_features.FEATURE_TABLE)
    (features_dir / "receipt.json").write_text(json.dumps({
        "schema": foul_features.SCHEMA, "ok": True,
        "features_manifest_sha256": foul_lock.locked_manifest_sha256(features_dir, foul_features.FEATURE_TABLE),
        "feature_list_sha256": foul_features.feature_list_sha256(),
        "features_content_sha256": foul_features.content_digest(table)}))
    targets = frame[["game_id", "possession_number", "season", "game_type", "date"]].copy()
    targets["y_any"] = frame["y"].to_numpy()
    targets["y_shooting"] = 0
    targets["y_nonshooting"] = frame["y"].to_numpy()
    foul_lock.write_targets(targets, features_dir)
    sequences_dir.mkdir()
    seasons = sorted(set(store.index["season"].astype(str)))
    names = [f"synthetic_{season[:4]}" for season in seasons]
    # Event positions of the rows live with the (locked) events, not in the unlocked index (foul_sequences).
    index = {k: v for k, v in store.index.items() if k not in fs.LOCKED_POSITIONS}
    index["archive"] = np.asarray([seasons.index(s) for s in store.index["season"].astype(str)], np.int8)
    index["archive_names"] = np.asarray(names, dtype="U32")
    parts = {}
    for name, season in zip(names, seasons):
        rows = np.flatnonzero(store.index["season"].astype(str) == season)
        arrays = {**store.events["synthetic"], "index_rows": rows.astype(np.int64),
                  **{k: store.index[k][rows] for k in fs.LOCKED_POSITIONS if k != "index_rows"}}
        parts[name] = (season, sm._npz_bytes(arrays), int(rows.size))
    foul_lock.write_locked_arrays(sequences_dir, fs.EVENTS_TABLE, parts)
    files = {"index.npz": sm._npz_bytes(index), "vocabulary.json": json.dumps({"tokens": store.vocabulary}).encode()}
    for name, data in files.items():
        (sequences_dir / name).write_bytes(data)
    (sequences_dir / "receipt.json").write_text(json.dumps({
        "schema_version": fs.SEQUENCE_VERSION, "ok": True,
        "files": {name: {"bytes": len(data), "sha256": sm._sha256_bytes(data)} for name, data in files.items()},
        "events_manifest_sha256": foul_lock.locked_manifest_sha256(sequences_dir, fs.EVENTS_TABLE)}))
    return features_dir, sequences_dir


@pytest.fixture
def guard_cleanup():
    yield
    foul_guard.uninstall()
    foul_guard.reset_violations()


def test_cli_tune_then_final_end_to_end(torch, store, frame, tmp_path, monkeypatch, capsys, guard_cleanup):
    small = {network: ((sm.FEATURES_ONLY,) if network == "nn_features" else
                       (sm.SeqConfig(sm.NETWORK_PARTS[network][1], 8, 1, 8),)) for network in sm.NETWORKS}
    monkeypatch.setattr(sm, "network_grid", lambda network: small[network])
    features_dir, sequences_dir = _write_inputs(tmp_path, store, frame)
    foul_model._SOURCE_CACHE.clear()
    common = ["--features", str(features_dir), "--sequences", str(sequences_dir), "--device", "cpu"]
    assert sm.main(["tune", *common, "--split", "dev", "--smoke", "--output", str(tmp_path / "tune")]) == 0
    assert foul_guard.is_installed() and foul_guard.violations() == []
    receipt = json.loads((tmp_path / "tune" / "receipt.json").read_text())
    assert receipt["ok"] and receipt["split"]["name"] == "dev" and receipt["networks"] == list(sm.NETWORKS)
    assert receipt["smoke"] and "not a study result" in receipt["smoke_note"]
    assert all(s in DEV for a in receipt["outcome_lock"]["target_access"] for s in a["seasons"])
    predictions = pd.read_pickle(tmp_path / "tune" / "tuning_predictions.pkl")
    assert set(predictions["season"]) == {"2021-22"} and set(sm.NETWORKS) <= set(predictions.columns)
    evaluation = frame[frame["season"] == "2021-22"].sort_values(["game_id", "possession_number"], kind="mergesort")
    for network in sm.NETWORKS:
        loaded = sm.SeqModel.load(tmp_path / "tune" / "tuning_models" / network, store=store)
        np.testing.assert_array_equal(loaded.predict_foul(evaluation), predictions[network].to_numpy())
        assert receipt["results"][network]["holdout"]["stream"] == foul_spec.stream("early_stopping_holdout")
    with pytest.raises(sm.SeqModelError, match="smoke"):
        sm.main(["final", *common, "--tune", str(tmp_path / "tune"), "--output", str(tmp_path / "refused")])
    assert sm.main(["final", *common, "--tune", str(tmp_path / "tune"), "--allow-smoke",
                    "--output", str(tmp_path / "final")]) == 0
    final = json.loads((tmp_path / "final" / "receipt.json").read_text())
    for network in sm.NETWORKS:
        model = sm.SeqModel.load(tmp_path / "final" / network, store=store)
        assert model.epochs_trained_ == receipt["results"][network]["epochs"]
        assert model.train_seasons_ == ["2020-21"] and model.config.key == receipt["results"][network]["chosen_key"]
        assert final["models"][network]["state_sha256"] == model.sidecar_["state_sha256"]
    assert str(tmp_path) not in (tmp_path / "tune" / "receipt.json").read_text()  # portable receipts
    assert str(tmp_path) not in (tmp_path / "final" / "receipt.json").read_text()
    with pytest.raises(FileExistsError):
        sm.main(["final", *common, "--tune", str(tmp_path / "tune"), "--allow-smoke", "--output",
                 str(tmp_path / "final")])
    # A bound module that changed since tuning voids the refit.
    real = sm.module_hashes
    monkeypatch.setattr(sm, "module_hashes", lambda: {**real(), "foul_sequences": "0" * 64})
    with pytest.raises(sm.SeqModelError, match="foul_sequences"):
        sm.main(["final", *common, "--tune", str(tmp_path / "tune"), "--allow-smoke",
                 "--output", str(tmp_path / "final_changed")])
    monkeypatch.setattr(sm, "module_hashes", real)
    # Networks tuned in separate runs merge (CPU: identical states); a network tuned twice is refused.
    assert sm.main(["tune", *common, "--split", "dev", "--smoke", "--networks", "nn_fused_gru",
                    "--output", str(tmp_path / "t2")]) == 0
    with pytest.raises(sm.SeqModelError, match="more than one"):
        sm.main(["final", *common, "--tune", str(tmp_path / "tune"), str(tmp_path / "t2"), "--allow-smoke",
                 "--output", str(tmp_path / "final2")])
    others = [n for n in sm.NETWORKS if n != "nn_fused_gru"]
    assert sm.main(["tune", *common, "--split", "dev", "--smoke", "--networks", *others,
                    "--output", str(tmp_path / "t1")]) == 0
    assert sm.main(["final", *common, "--tune", str(tmp_path / "t1"), str(tmp_path / "t2"), "--allow-smoke",
                    "--output", str(tmp_path / "final3")]) == 0
    merged = json.loads((tmp_path / "final3" / "receipt.json").read_text())
    assert set(merged["models"]) == set(sm.NETWORKS) and set(merged["tuning_receipts_sha256"]) == {"t1", "t2"}
    for network in sm.NETWORKS:
        assert merged["models"][network]["state_sha256"] == final["models"][network]["state_sha256"]
    # A feature table that does not match its receipt is refused before anything is fitted.
    receipt = json.loads((features_dir / "receipt.json").read_text())
    (features_dir / "receipt.json").write_text(json.dumps({**receipt, "features_manifest_sha256": "0" * 64}))
    foul_model._SOURCE_CACHE.clear()
    with pytest.raises(sm.SeqModelError, match="receipt"):
        sm.main(["tune", *common, "--split", "dev", "--smoke", "--output", str(tmp_path / "tune2")])
    assert not (tmp_path / "tune2").exists()
    with pytest.raises(sm.SeqModelError, match="development-only|declared grid"):
        sm.main(["tune", *common, "--split", "real", "--smoke", "--output", str(tmp_path / "tune3")])
    capsys.readouterr()


def test_predict_frozen_hook_for_the_runner(torch, store, frame, tmp_path, monkeypatch):
    """``foul_runner`` predictor contract: keys + ``p_<head>`` for exactly the scored rows; fails closed."""
    import types

    train, evaluation = _split(frame)
    model_dir = tmp_path / "models"
    for network in sm.NETWORKS:
        arch = sm.NETWORK_PARTS[network][1]
        config = None if arch is None else sm.SeqConfig(arch, 8, 1, 8)
        sm.make(network, config, store=store, device="cpu").fit(train, train["y"], epochs=1).save(
            model_dir / sm.FROZEN_SUBDIR / network)
    _features_dir, sequences_dir = _write_inputs(tmp_path, store, frame)
    scored = evaluation.drop(columns="y").sort_values(["game_id", "possession_number"]).reset_index(drop=True)
    ctx = types.SimpleNamespace(model_dir=model_dir, inputs={"sequences": sequences_dir}, features=scored,
                                season="2021-22", split=types.SimpleNamespace(train_seasons=("2020-21",)))
    out = sm.predict_frozen(ctx)
    assert list(out.columns) == ["game_id", "possession_number", *(f"p_{n}" for n in sm.NETWORKS)]
    assert len(out) == len(scored) and (out[["game_id", "possession_number"]] == scored[[
        "game_id", "possession_number"]]).all().all()
    for network in sm.NETWORKS:
        loaded = sm.SeqModel.load(model_dir / sm.FROZEN_SUBDIR / network, store=store)
        np.testing.assert_array_equal(out[f"p_{network}"].to_numpy(), loaded.predict_foul(scored))
        assert np.isfinite(out[f"p_{network}"]).all() and out[f"p_{network}"].between(0, 1).all()
    wrong = types.SimpleNamespace(**{**vars(ctx), "split": types.SimpleNamespace(train_seasons=("2020-21", "2021-22"))})
    with pytest.raises(sm.SeqModelError):
        sm.predict_frozen(wrong)
    with pytest.raises(sm.SeqModelError, match="sequences"):
        sm.predict_frozen(types.SimpleNamespace(**{**vars(ctx), "inputs": {}}))
    with pytest.raises(sm.SeqModelError, match="scored season"):
        sm.predict_frozen(types.SimpleNamespace(**{**vars(ctx), "features": frame.drop(columns="y")}))
    # The runner's one locked read (review L-4): a preloaded store in ctx.cache is used instead of a second read.
    loaded = fs.SequenceStore.load(sequences_dir, ["2021-22"], "test", verify=True)
    reads = []
    real_load = fs.SequenceStore.load
    monkeypatch.setattr(fs.SequenceStore, "load", classmethod(lambda cls, *a, **k: reads.append(a) or real_load(*a, **k)))
    cached = sm.predict_frozen(types.SimpleNamespace(**{**vars(ctx), "cache": {"sequence_store": loaded}}))
    assert reads == [] and cached.equals(out)
    with pytest.raises(sm.SeqModelError, match="preloaded sequence store"):
        sm.predict_frozen(types.SimpleNamespace(**{**vars(ctx), "cache": {"sequence_store": object()}}))


def test_cli_refuses_locked_seasons(torch, store, frame, tmp_path, monkeypatch, guard_cleanup):
    """The real split needs 2022-23/2023-24 targets; with no pushed spec foul_lock refuses them."""
    monkeypatch.setattr(foul_lock, "lock_state", lambda: {"locked_seasons": list(foul_lock.foul_archives.PROTECTED_PHASE1),
                                                          "phase_in_force": 1,
                                                          "phase1": {"reason": "test: spec not pushed"}})
    features_dir, sequences_dir = _write_inputs(tmp_path, store, frame)
    with pytest.raises(foul_lock.OutcomeLocked):
        sm.main(["tune", "--features", str(features_dir), "--sequences", str(sequences_dir), "--device", "cpu",
                 "--split", "real", "--output", str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()
