"""Offline contracts for the forecast addendum. All season-labelled inputs here are invented."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import math
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

import test_foul_prospective as world
from test_foul_prospective import prospective_world, stage1_world  # noqa: F401
from research.foul_simulator_2026_12_23.prospective import comparison as metrics, handoff, page, score
from whistle_research import (foul_eval, foul_features, foul_freeze, foul_guard, foul_lock,
                              foul_prospective as fp, foul_runner)

SEASON, KEY = metrics.SEASON, metrics.KEY


def example():
    data = [
        ("001", "2026-12-23", "regular_season", [0, 1, 0, 1, 0], .1, .38),
        ("002", "2026-12-24", "regular_season", [1], .6, .3),
        ("003", "2027-04-22", "playoffs", [0, 1, 0], .3, .25),
    ]
    frame = pd.DataFrame([dict(game_id=g, possession_number=i, season=SEASON, date=d, game_type=t,
                               p_main=p, p_page=q, y_any=y)
                          for g, d, t, outcomes, p, q in data for i, y in enumerate(outcomes, 1)])
    return frame.drop(columns="y_any"), frame.drop(columns=["p_main", "p_page"])


def test_weighting_seed_endpoints_and_calendar_cutoff_against_expanded_games():
    x, y = example()
    result = metrics.compare(x.sample(frac=1, random_state=21), y[::-1], .2)
    assert result == metrics.compare(x, y, .2)
    assert result["after_exclusive"] == "2026-12-23"
    assert result["seed"] == 20261223 and result["draws"] == 2000
    for name, mask in (("all", x.index >= 0), ("after", x.date > "2026-12-23")):
        got = result[name]
        values = {}
        old, new, flat = [], [], []
        for i, row in x[mask].iterrows():
            def ll(p):
                return -math.log(p if y.at[i, "y_any"] else 1 - p)
            old.append(ll(row.p_main))
            new.append(ll(row.p_page))
            flat.append(ll(.2))
            values.setdefault(row.game_id, []).append(new[-1] - old[-1])
        arrays = list(values.values())
        choose = np.random.default_rng(20261223).integers(0, len(arrays), (2000, len(arrays)))
        samples = [np.mean([d for k in draw for d in arrays[k]]) for draw in choose]
        assert got["games"] == len(arrays) and got["possessions"] == len(old)
        assert got["log_loss_v2_minus_v1"]["mean"] == pytest.approx(np.mean(new) - np.mean(old))
        assert got["log_loss_v2_minus_v1"]["ci95"] == pytest.approx(np.percentile(samples, [2.5, 97.5]))
        assert got["v1_skill"] == pytest.approx(1 - sum(old) / sum(flat))
        assert got["v2_skill"] == pytest.approx(1 - sum(new) / sum(flat))
        assert got["game_types"]["playoffs"] == {"games": 1, "possessions": 3}
    assert result["after"]["possessions"] == 4


@pytest.mark.parametrize("better", [True, False, None])
def test_only_a_strictly_negative_upper_endpoint_counts(better):
    x, y = example()
    winner = np.where(y.y_any, 1., 0.)
    x["p_main"], x["p_page"] = (.5, winner) if better else (winner, winner if better is None else .5)
    result = metrics.compare(x, y, .2)
    for subset in ("all", "after"):
        assert result[subset]["interval_below_zero"] is (better is True)
    assert "bar" not in result
    assert json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("issue", [
    "missing", "extra", "duplicate", "duplicate_x", "wrong_key", "date", "wrong_season", "null_key",
    "float_number", "numeric_id", "nonbinary", "unknown", "string", "infinite", "bad_prob", "blank",
    "game_date", "no_playoffs", "wrong_rate",
])
def test_no_silent_cohort_or_outcome_changes(issue):
    x, y = example()
    if issue == "missing":
        y = y.iloc[:-1]
    elif issue == "extra":
        y = pd.concat([y, y.iloc[:1].assign(game_id="099")])
    elif issue == "duplicate":
        y = pd.concat([y.iloc[:-1], y.iloc[:1]])
    elif issue == "duplicate_x":
        x = pd.concat([x.iloc[:-1], x.iloc[:1]])
    elif issue == "wrong_key":
        y.at[0, "possession_number"] = 90
    elif issue == "date":
        y.at[0, "date"] = "2026-12-24"
    elif issue == "wrong_season":
        x["season"] = y["season"] = "2025-26"
    elif issue == "null_key":
        y.at[0, "game_id"] = None
    elif issue == "float_number":
        y["possession_number"] = y.possession_number.astype(float)
    elif issue == "numeric_id":
        y["game_id"] = y.game_id.astype(int)
    elif issue == "nonbinary":
        y.at[0, "y_any"] = 2
    elif issue == "unknown":
        y.at[0, "y_any"] = np.nan
    elif issue == "string":
        x["p_page"] = x.p_page.astype(str)
    elif issue == "infinite":
        x.at[0, "p_page"] = np.inf
    elif issue == "bad_prob":
        x.at[0, "p_main"] = -1.
    elif issue == "blank":
        x.at[0, "p_main"] = np.nan
    elif issue == "game_date":
        x.at[0, "date"] = y.at[0, "date"] = "2026-12-24"
    elif issue == "no_playoffs":
        x["game_type"] = y["game_type"] = "regular_season"
    with pytest.raises(ValueError):
        metrics.compare(x, y, float("nan") if issue == "wrong_rate" else .2)


def json_bytes(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def synthetic_run(root, predictions, targets, inputs):
    """The frozen runner's file formats, with small invented predictions, labels and summary data."""
    directory = root / "output/synthetic"
    (directory / "primary").mkdir(parents=True)
    common = {"season": SEASON, "attempt_id": "a" * 32, "mode": "prospective",
              "runner_version": foul_runner.RUNNER_VERSION}
    dated = {**common, **handoff.PINS, "output": "output/synthetic"}
    start = {**dated, "event": "scoring_started", "at_utc": "2027-08-01T03:00:00Z"}
    forecasts = predictions.sort_values(KEY).reset_index(drop=True)
    labels = metrics.aligned(forecasts, targets, "labels").y_any.to_numpy()
    forecasts.to_pickle(directory / "predictions.pkl")
    pred = {"file": "predictions.pkl", "sha256": sha256((directory / "predictions.pkl").read_bytes()).hexdigest(),
            "content_sha256": foul_features.content_digest(forecasts), "rows": len(forecasts),
            "games": forecasts.game_id.nunique(), "access_index": 0}
    base = {"seasons": metrics.TRAIN, "rows": 10, "rates": {"y_any": .2}}
    primary = {"season": SEASON, "k": 3, "base_rate": base,
               "bar": foul_eval.bar_test(labels, forecasts.p_main.to_numpy(), np.full(len(labels), .2),
                                         forecasts.game_id.to_numpy(), .2, 3)}
    pred_sha = score.write_new(directory / "predictions.json", json_bytes(pred))
    primary_sha = score.write_new(directory / "primary/result.json", json_bytes(primary))
    outputs = {"predictions.json": pred_sha, "predictions.pkl": pred["sha256"], "primary/result.json": primary_sha}
    fields = {"status": "completed", "failed_steps": [], "integrity_problems": [],
              "prospective_state": foul_runner.prospective_state(primary), "output_files": outputs}
    receipt = {**common, **fields, "split": foul_runner.final_split(SEASON).as_dict(), "freeze": handoff.PINS,
               "steps": {"primary": {"status": "ok", "result_sha256": primary_sha}},
               "train_base_rate": base, "libraries": foul_freeze.library_versions(), "predictions": pred,
               "lock": {"phase_in_force": None, "repo_head": handoff.PINS["tag_commit"],
                        "phase3": {"lifted": True, "tag_commit": handoff.PINS["tag_commit"], **inputs["registry"]}},
               "prospective_build": inputs["build"], "registry": inputs["registry"],
               "inputs": {"prospective_metadata": str(inputs["metadata"])}}
    receipt_sha = score.write_new(directory / "receipt.json", json_bytes(receipt))
    done = {**dated, **fields, "event": "scoring_completed", "receipt_sha256": receipt_sha}
    return {"ledger_version": foul_runner.LEDGER_VERSION, "entries": [start, done]}, {**start, "pid": 1}


@pytest.fixture
def run_files(tmp_path):
    x, y = example()
    return synthetic_run(tmp_path, x[[*KEY, "p_main"]], y, {"registry": {}, "build": {}, "metadata": "fake"})


@pytest.mark.parametrize("problem", ["empty", "incomplete", "second_start", "wrong_order", "mismatch", "marker",
                                      "invalid", "aborted", "primary_failed", "withheld", "wrong_freeze", "no_spec"])
def test_bad_or_withheld_v1_stops_before_opening_files(run_files, problem):
    ledger, marker = run_files
    start, done = ledger["entries"]
    if problem == "empty":
        ledger["entries"] = []
    elif problem == "incomplete":
        ledger["entries"] = [start]
    elif problem == "second_start":
        ledger["entries"].insert(0, start)
    elif problem == "wrong_order":
        ledger["entries"].reverse()
    elif problem == "mismatch":
        done["attempt_id"] = "b" * 32
    elif problem == "marker":
        marker["output"] = "somewhere_else"
    elif problem in ("invalid", "aborted"):
        done["status"] = problem
    elif problem == "primary_failed":
        done["failed_steps"] = ["primary"]
        done["status"] = "completed_with_failures"
    elif problem == "withheld":
        done["prospective_state"]["state"] = "withheld"
    elif problem == "wrong_freeze":
        done["manifest_sha256"] = "0" * 64
    else:
        del done["spec_sha256"]
    with pytest.raises(ValueError):
        handoff.completed(json_bytes(ledger), json_bytes(marker))


@pytest.mark.parametrize("name", ["receipt.json", "predictions.json", "predictions.pkl", "primary/result.json"])
def test_changed_bytes_refused_before_pickle(tmp_path, run_files, monkeypatch, name):
    ledger, marker = map(json_bytes, run_files)
    record = handoff.completed(ledger, marker)
    _, _, pred = handoff.read_run(tmp_path, record)
    assert len(pred) == 9
    (tmp_path / record["output"] / name).write_bytes(b"changed")
    monkeypatch.setattr(pd, "read_pickle", lambda *a: pytest.fail("opened an unverified pickle"))
    with pytest.raises(ValueError, match="sha256 mismatch"):
        handoff.read_run(tmp_path, record)


def test_record_ref_and_verified_main_must_agree(monkeypatch):
    monkeypatch.setattr(handoff, "git", lambda *a, **k: b"published")
    monkeypatch.setattr(foul_freeze, "remote_ref_blob", lambda *a: ("2" * 40, b"different"))
    with pytest.raises(ValueError, match="disagrees"):
        handoff.published("1" * 40)
    commits = iter(["1" * 40, "2" * 40])
    monkeypatch.setattr(foul_freeze, "remote_ref_blob", lambda *a: (next(commits), b"published"))
    with pytest.raises(ValueError, match="ref moved"):
        handoff.published("1" * 40)


def test_source_checked_before_import_and_empty_registry_refused(tmp_path):
    manifest = json.loads((page.ROOT / score.FREEZE).read_bytes())
    handoff.check_imports(page.ROOT, manifest)
    for rel in [score.FREEZE, *(r["path"] for r in manifest["modules"].values())]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(page.ROOT / rel, tmp_path / rel)
    command = [sys.executable, "-I", "-B", str(score.HERE / "score.py"), "--v1-root", str(tmp_path)]
    result = subprocess.run(command, text=True, capture_output=True)
    assert result.returncode != 0 and "registry absent" in result.stderr
    (tmp_path / "src/whistle_research/foul_lock.py").write_text("raise AssertionError('should not be imported')")
    result = subprocess.run(command, text=True, capture_output=True)
    assert result.returncode != 0 and "changed frozen source" in result.stderr
    assert not (tmp_path / "output").exists()


def test_forecast_sources_sha_and_v1_import_origin(monkeypatch):
    page.check_assets(page.ROOT)
    manifest = json.loads((page.ROOT / score.FREEZE).read_bytes())
    assert score.MANIFEST_SHA == handoff.PINS["manifest_sha256"] == sha256((page.ROOT / score.FREEZE).read_bytes()).hexdigest()
    assert handoff.PINS["spec_sha256"] == manifest["spec"]["spec_sha256"]
    monkeypatch.setattr(foul_lock, "__file__", str(page.ROOT / "wrong.py"))
    with pytest.raises(ValueError, match="mixed v1"):
        handoff.check_imports(page.ROOT, manifest)


def test_bad_training_base_and_manifest_refuse_before_scoring(tmp_path, monkeypatch):
    frame = pd.DataFrame({"season": metrics.TRAIN * 2, "y_any": [1, 0, 0, 0, 0, 0, 0, 1]})
    frame.attrs["foul_lock"] = {"files_sha256": dict.fromkeys(metrics.TRAIN, "d" * 64)}
    monkeypatch.setattr(foul_lock, "load_targets", lambda *a: frame)
    path = tmp_path / foul_freeze.TARGETS_MANIFEST
    path.parent.mkdir()
    path.write_bytes(b"manifest")
    manifest = {"features": {"dir": ".", "files": {foul_freeze.TARGETS_MANIFEST: {
        "sha256": sha256(path.read_bytes()).hexdigest()}}},
        "training_targets": {"seasons": {s: {"sha256": "d" * 64, "rows": 2} for s in metrics.TRAIN}}}
    base = {"rates": {"y_any": .25}, "rows": 8, "seasons": metrics.TRAIN}
    receipt, primary = {"train_base_rate": base}, {"base_rate": base, "bar": {"base_rate": .25}}
    assert handoff.training_rate(tmp_path, manifest, receipt, primary) == .25
    with pytest.raises(ValueError, match="pooled"):
        handoff.training_rate(tmp_path, manifest, receipt, {**primary, "bar": {"base_rate": .26}})
    frame.attrs["foul_lock"]["files_sha256"][metrics.TRAIN[0]] = "f" * 64
    with pytest.raises(ValueError, match="training targets"):
        handoff.training_rate(tmp_path, manifest, receipt, primary)
    path.write_bytes(b"different")
    with pytest.raises(ValueError, match="sha256"):
        handoff.training_rate(tmp_path, manifest, receipt, primary)


@pytest.fixture
def page_teams(monkeypatch):
    # Team ids and plays stay synthetic. Give the two fixture clubs valid keys in the fixed ratings.
    monkeypatch.setattr(world, "TRICODES", {world.HOME: "ATL", world.AWAY: "BOS"})


def test_real_build_to_shipped_engine_on_synthetic_season(page_teams, prospective_world, monkeypatch):  # noqa: F811
    root = prospective_world
    block = fp.build_stage1(root, root / "s1", workers=1)
    fp.record_stage1(root, block)
    fp.build_stage2(root, root / "s1", root / "s2", workers=1)
    monkeypatch.setattr(foul_freeze, "REPO_ROOT", root)
    monkeypatch.setattr(foul_lock, "lock_state", lambda: {
        "phase_in_force": None, "locked_seasons": [], "phase3": {"lifted": True}})
    info = fp.read_registry(root, require_stage1=True)
    inputs = foul_runner.prospective_inputs(root / "s2", root / "s1/metadata/games.csv")
    labels = foul_lock.load_targets(inputs["features"], [SEASON], "synthetic v1 score")
    prediction = labels[KEY].assign(p_main=np.linspace(.08, .24, len(labels)))
    ledger, marker = synthetic_run(root, prediction, labels, inputs)
    done = handoff.completed(json_bytes(ledger), json_bytes(marker))
    receipt, primary, predictions = handoff.read_run(root, done)
    assert handoff.verify_inputs(root, info, receipt) == inputs
    different = deepcopy(receipt)
    different["prospective_build"]["build_sha256"] = "e" * 64
    with pytest.raises(ValueError, match="different v1"):
        handoff.verify_inputs(root, info, different)
    out = root.parent / f"{root.name}-isolated-output"
    monkeypatch.setattr(score, "OUTPUT", out)
    monkeypatch.setattr(handoff, "check_imports", lambda *a: None)  # real imports covered above
    hand = handoff.Handoff(root, "1" * 40, info, inputs, receipt, primary, predictions, .2,
                           {"scorer_sha256": handoff.digest()})
    handoff.verify_metadata(hand, page.ROOT)
    with pytest.raises(ValueError, match="game metadata"):
        handoff.verify_metadata(replace(hand, predictions=predictions.assign(game_id="9999999999")), page.ROOT)
    altered = root / "wrong-team.csv"
    altered.write_bytes(inputs["metadata"].read_bytes().replace(b"ATL", b"ZZZ"))
    bad = deepcopy(info)
    bad["stage1"]["metadata_sha256"] = sha256(altered.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="unknown or duplicate team"):
        handoff.verify_metadata(replace(hand, registry=bad, inputs={**inputs, "metadata": altered}), page.ROOT)
    calls = []
    monkeypatch.setattr(score, "reserve", lambda *a: calls.append("claim"))
    real_loader = foul_lock.load_targets
    real_snapshot = page.reconcile.verified_snapshot
    monkeypatch.setattr(foul_runner, "LOCKED_READ_DELAYS", (0, 0))
    monkeypatch.setattr(foul_runner, "_RETRIES", [{"read": "unrelated earlier run"}])

    def load(*a, **kw):
        assert (out / "forecasts.csv").exists()
        if "refused" not in calls:
            calls.append("refused")
            raise foul_lock.OutcomeLocked("synthetic connection failure")
        calls.append("labels")
        return real_loader(*a, **kw)

    def snapshot(*a, **kw):
        assert calls[0] == "claim" and (out / "started.json").exists()
        calls.append("archive")
        return real_snapshot(*a, **kw)

    monkeypatch.setattr(foul_lock, "load_targets", load)
    monkeypatch.setattr(page.reconcile, "verified_snapshot", snapshot)
    foul_guard.reset_violations()
    foul_guard.install()
    score.run(hand, {}, "local-only", page.ROOT)
    assert calls == ["claim", "archive", "archive", "refused", "labels"]
    result = json.loads((out / "results.json").read_bytes())
    assert result["all"]["games"] == 3 and result["after"]["games"] == 1
    assert result["all"]["possessions"] == len(labels) and result["v1_primary_replayed"]
    assert result["v1_published"] == {k: primary["bar"][k] for k in ("ll_model", "ll_base", "skill")}
    assert [(r["read"], r["attempt"]) for r in result["locked_read_retries"]] == [("targets", 1)]
    assert result["forecasts_sha256"] == sha256((out / "forecasts.csv").read_bytes()).hexdigest()
    assert result["start_sha256"] == sha256((out / "started.json").read_bytes()).hexdigest()
    assert set(result["accessed"]) == {"features", "lineups", "events", "targets"}
    with pytest.raises(ValueError, match="existing"):
        score.run(hand, {}, "local-only", page.ROOT)
    assert calls.count("claim") == 1


def local_git(directory, *args):
    """Disposable local repository for the reservation and ancestry tests. No network."""
    return subprocess.run(["git", "-C", str(directory), "-c", "user.name=Fixture", "-c",
                           "user.email=fixture@example.invalid", "-c", "commit.gpgSign=false", *args],
                          capture_output=True, check=True, text=True).stdout.strip()


def test_single_use_across_clones_and_different_candidates(tmp_path, monkeypatch):
    origin, first, other = (tmp_path / s for s in ("origin.git", "one", "two"))
    local_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    local_git(tmp_path, "init", "--initial-branch=main", str(first))
    local_git(first, "commit", "--allow-empty", "-m", "synthetic")
    main = local_git(first, "rev-parse", "HEAD")
    local_git(first, "push", str(origin), "main")
    local_git(tmp_path, "clone", str(origin), str(other))
    monkeypatch.setattr(score, "ROOT", first)
    score.reserve(str(origin), main)
    assert local_git(origin, "rev-parse", score.START) == main
    # A different clone can get an "up-to-date" exit code 0. It cannot score.
    monkeypatch.setattr(score, "ROOT", other)
    with pytest.raises(ValueError, match="new start tag"):
        score.reserve(str(origin), main)
    local_git(other, "commit", "--allow-empty", "-m", "a later main")
    with pytest.raises(ValueError, match="new start tag"):
        score.reserve(str(origin), local_git(other, "rev-parse", "HEAD"))
    assert local_git(origin, "rev-parse", score.START) == main
    assert local_git(origin, "rev-parse", "main") == main


@pytest.mark.parametrize("response", ["dry-refused", "absent", "timeout", "ambiguous", "already-existed", "wrong-readback"])
def test_uncertain_remote_result_never_grants_a_run(monkeypatch, response):
    main = "a" * 40
    calls = []

    def remote(*args, cwd, timeout):
        assert cwd != str(score.ROOT) and timeout == foul_freeze.FETCH_TIMEOUT
        calls.append("dry" if "--dry-run" in args else args[0])
        if args[0] == "rev-parse":
            return main + "\n"
        if args[0] == "push":
            if "--dry-run" in args:
                return None if response == "dry-refused" else f"*\t{main}:{score.START}\t[new tag]\n"
            if response in ("timeout", "absent"):
                return None
            if response == "ambiguous":
                return ""
            flag = "=" if response == "already-existed" else "*"
            return f"{flag}\t{main}:{score.START}\t[tag]\n"
        if args[0] == "ls-remote" and "push" in calls:
            if response == "absent":
                return ""
            if response == "timeout":
                return None
            return f"{'b' * 40}\t{score.START}\n"
        return ""

    monkeypatch.setattr(foul_freeze, "_git", remote)
    reason = {"dry-refused": "No creation attempted", "absent": "No attempt claimed"}.get(response, "Do not retry")
    with pytest.raises(ValueError, match=reason):
        score.reserve("local-only", main)
    assert calls.count("dry") == 1
    assert calls.count("push") == (0 if response == "dry-refused" else 1)


def test_damaged_archive_refused_before_attempt_or_game_read(tmp_path, monkeypatch):
    path = tmp_path / fp.REGISTRY_DIR / fp.CACHE_DIR / "sample.zip"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"wrong")
    registry = {"archives": {path.name: {"bytes": 5, "sha256": sha256(b"right").hexdigest()}}}
    synthetic = handoff.Handoff(tmp_path, "1" * 40, registry, {}, {}, {}, pd.DataFrame(), .2,
                                 {"scorer_sha256": handoff.digest()})
    monkeypatch.setattr(score, "OUTPUT", tmp_path / "result")
    monkeypatch.setattr(score, "reserve", lambda *a: pytest.fail("reserved before checking compressed bytes"))
    monkeypatch.setattr(page.reconcile, "archive_games", lambda *a: pytest.fail("decoded a damaged file"))
    foul_guard.reset_violations()
    with pytest.raises(ValueError, match="archive sha256 mismatch"):
        score.run(synthetic, {}, "local-only", page.ROOT)
    assert not score.OUTPUT.exists()


def test_gate_binds_the_code_before_the_first_registry_commit(tmp_path, monkeypatch):
    here = tmp_path / handoff.HERE.relative_to(page.ROOT)
    here.mkdir(parents=True)
    for rel in handoff.CODE:
        shutil.copyfile(handoff.HERE / rel, here / rel)
    for rel in page.ASSETS:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(page.ROOT / rel, tmp_path / rel)
    monkeypatch.setattr(page, "ROOT", tmp_path)
    monkeypatch.setattr(handoff, "HERE", here)
    local_git(tmp_path, "init", "--initial-branch=main")
    doc = tmp_path / handoff.DOC
    doc.parent.mkdir()
    doc.write_text(f"Prospective scorer SHA-256 is `{handoff.digest()}`\n")
    local_git(tmp_path, "add", ".")
    local_git(tmp_path, "commit", "-m", "prepare")
    released = local_git(tmp_path, "rev-parse", "HEAD")
    monkeypatch.setattr(page, "RELEASE", released)
    (tmp_path / "forecast/data/priors.json").write_text("a subsequent roster update")
    local_git(tmp_path, "commit", "-am", "update website after release")
    before = local_git(tmp_path, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="no published"):
        handoff.verify_code(before)
    registry = tmp_path / fp.REGISTRY_DIR / "registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text("synthetic")
    local_git(tmp_path, "add", ".")
    local_git(tmp_path, "commit", "-m", "archive")
    archived = local_git(tmp_path, "rev-parse", "HEAD")
    assert handoff.verify_code(archived) == before
    with handoff.shipped_files() as directory:
        assert directory != page.ROOT
        page.check_assets(directory)
    assert not directory.exists()
    with monkeypatch.context() as change:
        change.setattr(page, "RELEASE", before)
        with pytest.raises(ValueError, match="wrong shipped asset"), handoff.shipped_files():
            pytest.fail("read changed ratings")
    (here / "comparison.py").write_text("changed")
    doc.write_text(f"Prospective scorer SHA-256 is `{handoff.digest()}`\n")
    local_git(tmp_path, "add", ".")
    local_git(tmp_path, "commit", "-m", "late change with new digest")
    with pytest.raises(ValueError, match="pre-registry version"):
        handoff.verify_code(local_git(tmp_path, "rev-parse", "HEAD"))


def test_phase3_must_lift_before_reading_a_score_or_archives(tmp_path, monkeypatch):
    monkeypatch.setattr(handoff, "check_imports", lambda *a: None)
    monkeypatch.setattr(handoff, "published", lambda *a: pytest.fail("opened score while locked"))
    monkeypatch.setattr(page.reconcile, "verified_snapshot", lambda *a: pytest.fail("opened raw archive while locked"))
    monkeypatch.setattr(foul_lock, "load_targets", lambda *a: pytest.fail("opened targets while locked"))
    world.write_registry(tmp_path)
    monkeypatch.setattr(foul_lock, "lock_state", lambda: {"phase_in_force": None, "phase3": {"lifted": False}})
    with pytest.raises(ValueError, match="phase 3 is locked"):
        handoff.preflight(tmp_path, {})


def test_abort_consumes_attempt_and_never_reads_labels(tmp_path, monkeypatch):
    output = tmp_path / "result"
    synthetic = handoff.Handoff(tmp_path, "1" * 40, {"archives": {}}, {"features": "fixture"}, {}, {},
                                 pd.DataFrame(), .2, {"scorer_sha256": handoff.digest()})
    monkeypatch.setattr(score, "OUTPUT", output)
    claims = []
    monkeypatch.setattr(score, "reserve", lambda *a: claims.append("started"))
    monkeypatch.setattr(foul_lock, "load_targets", lambda *a: pytest.fail("opened targets on an aborted attempt"))

    def fail(*args):
        assert claims == ["started"] and (output / "started.json").is_file()
        raise RuntimeError("synthetic read failure")

    monkeypatch.setattr(foul_lock, "load_locked_frame", fail)
    foul_guard.reset_violations()
    with pytest.raises(RuntimeError, match="synthetic read failure"):
        score.run(synthetic, {}, "local-only", page.ROOT)
    assert json.loads((output / "aborted.json").read_bytes())["error_type"] == "RuntimeError"
    assert not (output / "results.json").exists()
    with pytest.raises(ValueError, match="existing"):
        score.run(synthetic, {}, "local-only", page.ROOT)
    assert claims == ["started"]


def test_previous_ending_is_game_local_and_excludes_the_start():
    tokens = ["period|start|", "turnover|bad pass|", "turnover|out-of-bounds|", "timeout|", "<UNK>"]
    events = {"one": {"token": np.array([0, 1, 3, 2, 1, 3, 4, 1])}}
    ix = {"game_id": np.array(["a", "a", "a", "b", "b"]), "possession_number": np.array([1, 2, 3, 1, 2]),
          "archive": np.zeros(5, dtype=int), "archive_names": ["one"],
          "start_event_index": np.array([1, 3, 4, 6, 7]), "game_event_start": np.array([0, 0, 0, 5, 5])}
    from whistle_research.foul_sequences import SequenceStore
    rows = pd.DataFrame({k: ix[k] for k in KEY}).assign(prev_end="turnover_dead")
    store = SequenceStore(events, ix, tokens)
    assert page.previous_end(rows, store).tolist() == [
        "turnover_dead", "turnover_live", "turnover_dead", "turnover_dead", "turnover_dead"]
    ix["start_event_index"][0] = 0
    with pytest.raises(ValueError, match="sequence start"):
        page.previous_end(rows, store)


def test_documented_scorer_digest_binds_all_production_files():
    assert sorted(handoff.CODE) == list(handoff.CODE)
    assert {p.name for p in handoff.HERE.iterdir() if p.suffix in (".py", ".cjs")} == {*handoff.CODE, "rehearse.py"}
    assert f"Prospective scorer SHA-256 is `{handoff.digest()}`" in (page.ROOT / handoff.DOC).read_text()
