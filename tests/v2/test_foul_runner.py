"""Freeze manifest (`foul-freeze-v1`) and one-time scoring runner (`foul-runner-v1`).

Every git test runs against a temporary work repository whose ``origin`` is a
local bare repository (no network); ``HOME`` points at the test directory. The
repository holds byte copies of the real study modules plus small stand-ins for
the model/eval/analysis/spec modules, which are also registered in
``sys.modules``. The runner's hook tables are pointed at stand-in functions in
those modules, so these tests exercise the gating, ledger, receipts and the
pipeline order, not the statistics (those modules have their own tests; the
real hook glue is exercised by the development run). All data are synthetic.
"""
import ast
import contextlib
import json
import math
import os
import pathlib
import shutil
import subprocess
import sys
import types

import numpy as np
import pandas as pd
import pytest

from whistle_research import foul_archives, foul_features, foul_freeze, foul_guard, foul_lock, foul_runner, foul_spec

SPEC_HASH = "ab" * 32
PACKAGE = pathlib.Path(foul_freeze.__file__).resolve().parent
FAKE_MODULES = ("foul_model", "foul_seqmodel", "foul_eval", "foul_analysis", "foul_spec")
MODELS_REL = "research/foul_predictors_2026_12_11/models"
FEATURES_REL = "output/foul-study/stage2/features"
SEQUENCES_REL = "output/foul-study/stage2/sequences"


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout


@pytest.fixture(autouse=True)
def restore_guard():
    installed = foul_guard.is_installed()
    yield
    if not installed:
        foul_guard.uninstall()


# --- synthetic Stage 2 data ------------------------------------------------------------

def synthetic(seed=3, games=4, playoff_games=2, possessions=30):
    rng = np.random.default_rng(seed)
    rows = []
    for season in foul_lock.SEASONS:
        yy = season[2:4]
        for game_type, prefix, n in (("regular_season", "002", games), ("playoffs", "004", playoff_games)):
            for g in range(n):
                gid = f"{prefix}{yy}{g + 1:05d}"
                for p in range(1, possessions + 1):
                    rows.append({"game_id": gid, "possession_number": p, "season": season, "game_type": game_type,
                                 "date": f"20{yy}-12-{g + 1:02d}", "archive": f"cdnnba_{yy}",
                                 "period": 1 + (p - 1) * 4 // possessions, "clock": float(rng.uniform(0, 720)),
                                 "offense_margin": float(rng.integers(-15, 16))})
    features = pd.DataFrame(rows)
    logit = -1.6 + 0.0015 * (720 - features["clock"]) + 0.02 * features["offense_margin"]
    y = (rng.random(len(features)) < 1 / (1 + np.exp(-logit))).astype(int)
    shooting = (y == 1) & (rng.random(len(features)) < 0.5)
    targets = features[["game_id", "possession_number", "season", "game_type", "date"]].assign(
        y_any=y, y_shooting=shooting.astype(int), y_nonshooting=((y == 1) & ~shooting).astype(int))
    lineups = features[["game_id", "possession_number", "season"]].assign(
        **{f"def_player_{i}": 100 + i for i in range(1, 6)}, **{f"off_player_{i}": 200 + i for i in range(1, 6)})
    return features, lineups, targets


def write_features(directory: pathlib.Path):
    features, lineups, targets = synthetic()
    directory.mkdir(parents=True)
    foul_lock.write_locked_frame(features, directory, foul_freeze.FEATURE_TABLE)
    foul_lock.write_locked_frame(lineups, directory, foul_freeze.LINEUP_TABLE)
    (directory / "data_dictionary.json").write_text("[]\n")
    foul_lock.write_targets(targets, directory)
    receipt = {"schema": "foul-features-v1", "features_content_sha256": foul_features.content_digest(features),
               "feature_list_sha256": "0" * 64,
               "features_manifest_sha256": foul_lock.locked_manifest_sha256(directory, foul_freeze.FEATURE_TABLE),
               "lineups_manifest_sha256": foul_lock.locked_manifest_sha256(directory, foul_freeze.LINEUP_TABLE),
               "targets_manifest_sha256": foul_freeze.sha256_file(directory / "targets" / "manifest.json")}
    (directory / "receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    return features


def write_fit_all(directory: pathlib.Path):
    """A foul_model fit-all layout: manifest.json naming the main model's pickle and sidecar (the freeze's
    ``main_model`` block is read from them) plus one variant file."""
    models = directory / "models"
    models.mkdir(parents=True)
    (models / "main.pkl").write_bytes(b"\x00main-model\x01")
    sidecar = {"family": "hgb", "params": {"learning_rate": 0.03, "max_leaf_nodes": 15, "min_samples_leaf": 100,
                                           "l2_regularization": 0.0},
               "n_iter": 123, "calibration": {"a": 0.01, "b": 1.2}, "features": ["clock", "offense_margin"],
               "design": ["clock", "offense_margin"], "threads": {"threadpool_limits": 8, "lightgbm_num_threads": 8}}
    (models / "main.json").write_text(json.dumps(sidecar, sort_keys=True) + "\n")
    (models / "drop_referee_crew.bin").write_bytes(b"\x00model\x01")
    manifest = {"split": "real", "calibration": {"a": 0.01, "b": 1.2, "c": 0.1, "platt": True},
                "models": {"main": {"file": "main.pkl", "sha256": foul_freeze.sha256_file(models / "main.pkl"),
                                    "sidecar": "main.json",
                                    "sidecar_sha256": foul_freeze.sha256_file(models / "main.json")}}}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


# --- stand-in hook modules -------------------------------------------------------------

def _sigmoid(x):
    return 1 / (1 + np.exp(-x))


def predict_models(ctx):
    f = ctx.features
    return f[["game_id", "possession_number"]].assign(
        p_main=_sigmoid(-1.6 + 0.0015 * (720 - f["clock"]) + 0.02 * f["offense_margin"]).to_numpy(),
        **{"p_main@raw": _sigmoid(-1.5 + 0.0015 * (720 - f["clock"]) + 0.02 * f["offense_margin"]).to_numpy()},
        p_reference=_sigmoid(-1.6 + 0.001 * (720 - f["clock"])).to_numpy())


def predict_sequences(ctx):
    keys = ctx.features[["game_id", "possession_number"]].iloc[::-1]  # any row order is accepted
    return keys.assign(p_seq_fused=0.17)


def _log_loss(y, p):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def primary(ctx):
    y = ctx.targets["y_any"].to_numpy()
    base = ctx.train_base_rate["rates"]["y_any"]
    ll_base = _log_loss(y, np.full(len(y), base))
    return {"season": ctx.season, "mcfadden": 1 - _log_loss(y, ctx.predictions["p_main"]) / ll_base,
            "delta": _log_loss(y, ctx.predictions["p_main"]) - _log_loss(y, ctx.predictions["p_reference"]),
            "rows": len(y), "nan_metric": math.nan}


def secondary_metrics(ctx):
    return {"rows": int(len(ctx.targets)), "array": np.arange(3)}


def run_secondary(ctx, analysis):
    if analysis == "D":
        (ctx.output / "shap.csv").write_text("feature,value\nclock,1\n")
    if analysis == "K" and getattr(ctx, "_fail_k", False):
        raise RuntimeError("boom")
    return {"analysis": analysis, "rows": len(ctx.features), "frame": pd.DataFrame({"a": [1, 2]})}


def decision(per_season):
    return {"category": "stand-in", "seasons": sorted(per_season)}


@contextlib.contextmanager
def lock_scope(state):
    yield {"checks": 0}


def guard(season, *frames):
    return tuple(sorted({season} if isinstance(season, str) else set(season)))


_A = "whistle_research.foul_analysis"
STANDIN_PREDICTORS = (
    foul_runner.Hook("predict_tabular", f"{_A}:predict_models", ("5",)),
    foul_runner.Hook("predict_sequence", "whistle_research.foul_seqmodel:predict_frozen", ("F",)),
)
STANDIN_ANALYSES = (
    foul_runner.Hook("primary", f"{_A}:primary", ("5",)),
    foul_runner.Hook("secondary_metrics", f"{_A}:secondary_metrics", ("6",)),
    *(foul_runner.Hook(f"analysis_{a}", f"{_A}:run_secondary", (a,), (("analysis", a),)) for a in "ABCDEFGHIJKLMN"),
    foul_runner.Hook("analysis_O", f"{_A}:run_secondary", ("O",), (("analysis", "O"),), only_seasons=("2025-26",)),
)


def fake_hooks(monkeypatch, root: pathlib.Path | None = None, spec_hash=SPEC_HASH):
    """Register stand-in modules and point the hook tables at them; with ``root``, each module's
    ``__file__`` is its copy in that repository."""
    monkeypatch.setattr(foul_runner, "PREDICTOR_HOOKS", STANDIN_PREDICTORS)
    monkeypatch.setattr(foul_runner, "ANALYSIS_HOOKS", STANDIN_ANALYSES)
    monkeypatch.setattr(foul_runner, "DECISION_HOOK", f"{_A}:decision")
    monkeypatch.setattr(foul_runner, "ensure_lightgbm_runtime", lambda argv=None: True)
    attrs = {"foul_model": {"thread_record": lambda: {"threadpool_limits": 8, "stand_in": True}},
             "foul_seqmodel": {"predict_frozen": predict_sequences},
             "foul_eval": {},
             "foul_analysis": {"predict_models": predict_models, "primary": primary,
                               "secondary_metrics": secondary_metrics, "run_secondary": run_secondary,
                               "decision": decision, "lock_scope": lock_scope, "guard": guard},
             "foul_spec": {"specification_sha256": lambda: spec_hash,
                           "secondary_analyses": lambda: {a: {} for a in foul_runner.SECONDARY_IDS},
                           # foul_lock (Stage 3): phase 1 also needs every bound file published on origin
                           foul_lock.SPEC_BOUND_PATHS: lambda: [foul_freeze.SPEC_RELPATH]}}
    for name, functions in attrs.items():
        module = types.ModuleType(f"whistle_research.{name}")
        if root is not None:
            module.__file__ = str(root / "src" / "whistle_research" / f"{name}.py")
        for key, value in functions.items():
            setattr(module, key, value)
        monkeypatch.setitem(sys.modules, f"whistle_research.{name}", module)


# --- temporary study repository ----------------------------------------------------------

class Study:
    def __init__(self, root: pathlib.Path):
        self.origin = root / "origin.git"
        self.work = root / "work"
        git(root, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        git(root, "init", "--quiet", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(self.origin))
        (self.work / ".gitignore").write_text("output/\n")
        package = self.work / "src" / "whistle_research"
        package.mkdir(parents=True)
        for name in foul_freeze.bound_modules(PACKAGE.parents[1]):
            if name in FAKE_MODULES:
                (package / f"{name}.py").write_text(f'"""Test stand-in for {name}."""\n')
            else:
                shutil.copyfile(PACKAGE / f"{name}.py", package / f"{name}.py")
        spec = self.work / foul_freeze.SPEC_RELPATH
        spec.parent.mkdir(parents=True)
        spec.write_text(f"# Specification\n\nspec_sha256: {SPEC_HASH}\n")
        self.models = self.work / MODELS_REL
        write_fit_all(self.models)
        self.features_dir = self.work / FEATURES_REL
        write_features(self.features_dir)
        self.sequences = self.work / SEQUENCES_REL
        self.sequences.mkdir(parents=True)
        (self.sequences / "index.npz").write_bytes(b"index")
        self.metadata = self.work / "research" / "foul_sources_2026_12_11" / "game_metadata.csv"
        self.metadata.parent.mkdir(parents=True)
        self.metadata.write_text("game_id,crew,crew_source\n0022400001,1|2|3,assignments\n")
        for rel in foul_freeze.FREEZE_FILES:  # the independent replay and its README are bound by the freeze
            path = self.work / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"# stand-in for {rel}\n")
        self.commit_all("study")
        self.push()

    def commit_all(self, message):
        git(self.work, "add", "-A")
        git(self.work, "commit", "--quiet", "--allow-empty", "-m", message)

    def push(self, *refs):
        git(self.work, "push", "--quiet", "--force", "origin", *(refs or ("main",)))

    def build(self):
        return foul_freeze.build_manifest(self.models, self.features_dir,
                                          inputs={"sequences": self.sequences, "metadata": self.metadata})

    def freeze(self, push_tag=True):
        manifest = self.build()
        self.commit_all("freeze")
        self.push()
        git(self.work, "tag", "-a", foul_freeze.FREEZE_TAG, "-m", "freeze")
        if push_tag:
            self.push(f"refs/tags/{foul_freeze.FREEZE_TAG}")
        return manifest

    @property
    def manifest(self):
        return self.work / foul_freeze.MANIFEST_RELPATH

    def out(self, name):
        return self.work / "output" / "foul-study" / "stage5" / name


@pytest.fixture
def study(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    s = Study(tmp_path)
    for module in (foul_freeze, foul_lock):
        monkeypatch.setattr(module, "REPO_ROOT", s.work)
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", str(s.origin))  # foul_freeze fetches via foul_lock.fetch_url
    # foul_lock (Stage 3) runs foul_freeze.verify() only from the checkout's own file; the study repository holds a
    # byte copy of it.
    monkeypatch.setattr(foul_freeze, "__file__", str(s.work / "src" / "whistle_research" / "foul_freeze.py"))
    fake_hooks(monkeypatch, s.work)
    # The stand-in model modules carry no declarations: the spec cross-check and the completeness preflight have
    # their own tests below on the real modules.
    monkeypatch.setattr(foul_freeze, "spec_consistency_problems", lambda *args, **kwargs: [])
    monkeypatch.setattr(foul_runner, "frozen_inputs_problems", lambda *args, **kwargs: [])
    monkeypatch.setattr(foul_runner, "stage2_binding_problems", lambda *args, **kwargs: [])
    monkeypatch.setattr(foul_runner, "freeze_binding_problems", lambda *args, **kwargs: [])
    monkeypatch.setattr(foul_runner, "_load_sequence_store", lambda ctx: None)  # stand-in store (no events here)
    return s


def failed_checks(report):
    return sorted(k for k, v in report["checks"].items() if not v["ok"])


# --- freeze manifest -----------------------------------------------------------------------

def test_manifest_binds_everything_and_only_training_targets(study):
    before = len(foul_guard.violations())
    manifest = study.build()
    assert set(manifest["modules"]) == set(foul_freeze.bound_modules())
    assert manifest["models"] == {"dir": MODELS_REL, "files": foul_freeze.hash_tree(study.models)}
    assert set(manifest["models"]["files"]) == {"manifest.json", "models/main.pkl", "models/main.json",
                                                "models/drop_referee_crew.bin"}
    block = manifest["main_model"]  # the replay's configuration, read from the verified manifest
    assert (block["family"], block["n_iter"], block["calibration"]) == ("hgb", 123, {"a": 0.01, "b": 1.2})
    assert block["fixed"] == foul_spec.HGB_FIXED and block["threads"] == {"threadpool_limits": 8,
                                                                        "lightgbm_num_threads": 8}
    assert manifest["features"]["dir"] == FEATURES_REL
    assert set(manifest["features"]["files"]) == {*foul_freeze.FEATURE_FILES, "targets/manifest.json"}
    assert manifest["inputs"]["sequences"] == {"path": SEQUENCES_REL, "kind": "dir",
                                               "files": foul_freeze.hash_tree(study.sequences)}
    assert manifest["inputs"]["metadata"]["kind"] == "file"
    assert set(manifest["inputs"]["metadata"]["files"]) == {"game_metadata.csv"}
    assert tuple(manifest["training_targets"]["seasons"]) == foul_archives.TRAINING
    assert not set(manifest["training_targets"]["seasons"]) & set(foul_archives.TEST)
    assert manifest["spec"]["spec_sha256"] == SPEC_HASH
    assert [a["id"] for a in manifest["secondary_analyses"]] == list("ABCDEFGHIJKLMNOP")
    assert set(manifest["libraries"]) == {"python", *foul_freeze.LIBRARIES}
    text = study.manifest.read_text()
    assert str(study.work) not in text and str(pathlib.Path.home()) not in text  # portable paths only
    assert foul_guard.is_installed() and len(foul_guard.violations()) == before  # no target file was opened


def test_build_manifest_fails_closed(study):
    (study.work / "src" / "whistle_research" / "foul_analysis.py").unlink()
    with pytest.raises((foul_freeze.FreezeError, foul_spec.SpecError), match="foul_analysis"):
        study.build()
    assert not study.manifest.exists()


def test_build_manifest_refuses_bad_spec_and_existing_manifest(study, monkeypatch):
    fake_hooks(monkeypatch, study.work, spec_hash="cd" * 32)
    with pytest.raises(foul_freeze.FreezeError, match="spec_sha256"):
        study.build()
    fake_hooks(monkeypatch, study.work)
    study.build()
    with pytest.raises(foul_freeze.FreezeError, match="already exists"):
        study.build()


def test_build_manifest_refuses_paths_outside_repository(study, tmp_path):
    outside = tmp_path / "elsewhere"
    shutil.copytree(study.models, outside)
    with pytest.raises(foul_freeze.FreezeError, match="outside the repository"):
        foul_freeze.build_manifest(outside, study.features_dir)


def test_verify_requires_tag_on_origin(study):
    study.freeze(push_tag=False)
    report = foul_freeze.verify_report()
    assert failed_checks(report) == ["tag_on_origin", "tagged_tree"]
    assert foul_freeze.verify() is False
    study.push(f"refs/tags/{foul_freeze.FREEZE_TAG}")
    report = foul_freeze.verify_report()
    assert report["ok"], {k: v["problems"] for k, v in report["checks"].items() if not v["ok"]}
    assert foul_freeze.verify() is True
    assert foul_freeze.verify(deep=True) is True
    report = foul_freeze.verify_report()
    assert report["ok"] and report["tag_commit"] == git(study.origin, "rev-parse", f"{foul_freeze.FREEZE_TAG}^{{commit}}").strip()


def test_verify_tag_must_hold_the_same_manifest(study):
    study.freeze()
    assert foul_freeze.verify() is True
    data = json.loads(study.manifest.read_text())
    data["created_at_utc"] = "2000-01-01T00:00:00Z"  # same hashes, different bytes than the tagged commit
    study.manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    assert failed_checks(foul_freeze.verify_report()) == ["tagged_tree"]
    study.commit_all("edit manifest after the freeze")  # committed locally but the tag still names the old commit
    assert foul_freeze.verify() is False


def test_verify_refuses_a_tag_moved_to_other_bytes(study):
    study.freeze()
    module = study.work / "src" / "whistle_research" / "foul_eval.py"
    module.write_text(module.read_text() + "# changed\n")
    study.commit_all("post-freeze change")
    git(study.work, "tag", "-f", "-a", foul_freeze.FREEZE_TAG, "-m", "moved")
    study.push(f"refs/tags/{foul_freeze.FREEZE_TAG}")
    module.write_text(module.read_text().replace("# changed\n", ""))  # local file back to the frozen bytes
    assert failed_checks(foul_freeze.verify_report()) == ["tagged_tree"]


def test_verify_refuses_other_origin(study, monkeypatch):
    study.freeze()
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", "github.com/someone/else")
    assert "tag_on_origin" in failed_checks(foul_freeze.verify_report())
    assert foul_freeze.verify() is False


def _edit_module(study):
    path = study.work / "src" / "whistle_research" / "foul_runner.py"
    path.write_text(path.read_text() + "# drift\n")


def _edit_model(study):
    (study.models / "models" / "drop_referee_crew.bin").write_bytes(b"\x00model\x02")


def _add_model(study):
    (study.models / "extra.bin").write_bytes(b"x")


def _remove_model(study):
    (study.models / "models" / "drop_referee_crew.bin").unlink()


def _edit_features(study):
    """Re-store the locked feature table with one changed value (its manifest bytes change)."""
    manifest = study.features_dir / foul_freeze.FEATURES_MANIFEST
    data = json.loads(manifest.read_text())
    name = sorted(data["files"])[0]
    data["files"][name]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def _edit_sequences(study):
    (study.sequences / "index.npz").write_bytes(b"other")


def _edit_metadata(study):
    study.metadata.write_text(study.metadata.read_text() + "0022400002,4|5|6\n")


def _edit_spec(study):
    path = study.work / foul_freeze.SPEC_RELPATH
    path.write_text(path.read_text() + "\nAmended after the freeze.\n")


def _edit_replay(study):
    path = study.work / foul_freeze.REPLAY_SCRIPT
    path.write_text(path.read_text() + "# edited after the freeze\n")


MISMATCHES = {"module": (_edit_module, "modules"), "model_file": (_edit_model, "models"),
              "replay_script": (_edit_replay, "files"),
              "extra_model_file": (_add_model, "models"), "missing_model_file": (_remove_model, "models"),
              "features": (_edit_features, "features"), "sequences": (_edit_sequences, "inputs"),
              "metadata_file": (_edit_metadata, "inputs"),
              "spec": (_edit_spec, "spec")}


@pytest.mark.parametrize("case", sorted(MISMATCHES))
def test_verify_fails_on_any_hash_mismatch(study, case):
    study.freeze()
    assert foul_freeze.verify() is True
    edit, check = MISMATCHES[case]
    edit(study)
    report = foul_freeze.verify_report()
    assert check in failed_checks(report)
    assert foul_freeze.verify() is False


def test_verify_fails_on_library_version_and_never_raises(study, monkeypatch):
    study.freeze()
    real = foul_freeze.library_versions()
    monkeypatch.setattr(foul_freeze, "library_versions", lambda: {**real, "numpy": "0.0.0"})
    assert failed_checks(foul_freeze.verify_report()) == ["libraries"]
    monkeypatch.setattr(foul_freeze, "library_versions", lambda: real)
    study.manifest.write_text("{not json")
    assert foul_freeze.verify() is False
    assert foul_freeze.verify(study.work / "elsewhere.json") is False


def test_verify_without_manifest_is_false(study):
    assert foul_freeze.verify() is False
    assert failed_checks(foul_freeze.verify_report()) == ["manifest"]


def test_lock_phase2_lifts_only_through_verify(study):
    study.freeze()
    state = foul_lock.lock_state()
    assert state["phase_in_force"] is None and state["phase2"]["verify"] is True, (state["phase2"],
                                                                                  state.get("freeze_tag"))
    _edit_model(study)
    state = foul_lock.lock_state()
    assert state["phase_in_force"] == 2 and tuple(state["locked_seasons"]) == foul_archives.PROTECTED_PHASE2


# --- scoring refusals ------------------------------------------------------------------------

@pytest.mark.parametrize("season", ["2020-21", "2021-22", "2023-24", "2026-27", "2024"])
def test_score_refuses_non_test_seasons(study, season):
    study.freeze()
    with pytest.raises(foul_runner.RunnerRefusal, match="not a declared test season"):
        foul_runner.score(season, study.manifest, study.out(season))
    assert not study.out(season).exists()


def test_score_refuses_without_tag(study):
    study.freeze(push_tag=False)
    before = len(foul_lock.access_log())
    with pytest.raises(foul_runner.RunnerRefusal, match="verification failed"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    assert not study.out("a").exists() and len(foul_lock.access_log()) == before
    assert not foul_runner.ledger_path().exists()


@pytest.mark.parametrize("case", ["module", "model_file", "features", "missing_model_file"])
def test_score_refuses_on_hash_mismatch(study, case):
    study.freeze()
    MISMATCHES[case][0](study)
    with pytest.raises(foul_runner.RunnerRefusal, match="verification failed"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    assert not study.out("a").exists()


def test_score_refuses_non_canonical_manifest_and_existing_or_outside_output(study, tmp_path):
    study.freeze()
    copy = study.work / "copy.json"
    shutil.copyfile(study.manifest, copy)
    with pytest.raises(foul_runner.RunnerRefusal, match="must be"):
        foul_runner.score("2024-25", copy, study.out("a"))
    study.out("b").mkdir(parents=True)
    with pytest.raises(foul_runner.RunnerRefusal, match="exists"):
        foul_runner.score("2024-25", study.manifest, study.out("b"))
    with pytest.raises(foul_runner.RunnerRefusal, match="outside the repository"):
        foul_runner.score("2024-25", study.manifest, tmp_path / "outside")


def test_score_refuses_an_imported_module_that_differs(study, monkeypatch):
    study.freeze()
    stale = types.ModuleType("whistle_research.foul_eval")
    stale.__file__ = str(PACKAGE / "foul_guard.py")  # bytes differ from the frozen stand-in
    stale.primary, stale.secondary_metrics, stale.decision = primary, secondary_metrics, decision
    monkeypatch.setitem(sys.modules, "whistle_research.foul_eval", stale)
    with pytest.raises(foul_runner.RunnerRefusal, match="foul_eval"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))


def test_score_refuses_unresolved_hooks_before_reading_outcomes(study, monkeypatch):
    study.freeze()
    del sys.modules["whistle_research.foul_analysis"].run_secondary
    before = len(foul_lock.access_log())
    with pytest.raises(foul_runner.RunnerRefusal, match="run_secondary"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    assert len(foul_lock.access_log()) == before and not foul_runner.ledger_path().exists()


def test_final_hooks_must_live_in_frozen_modules():
    bad = (foul_runner.Hook("x", "json:dumps", ("A",)),)
    with pytest.raises(foul_runner.RunnerRefusal, match="not a frozen study module"):
        foul_runner.preflight(bad, bad[:0] + (foul_runner.Hook("y", primary, ("5",)),), final=True)


# --- one-time scoring ---------------------------------------------------------------------------

def test_score_once_per_season_then_decide(study):
    study.freeze()
    receipt = foul_runner.score("2024-25", study.manifest, study.out("2024-25"))
    assert receipt["status"] == "completed", receipt["failed_steps"]
    assert receipt["steps"]["analysis_O"]["status"] == "not_applicable"
    assert receipt["train_base_rate"]["seasons"] == list(foul_archives.TRAINING)
    # One target read (scored season and training seasons) and one locked read per feature table (review L-4).
    assert receipt["target_access"]["season_and_training"]["seasons"] == sorted(["2024-25", *foul_archives.TRAINING])
    assert receipt["lock"]["lock_evaluations_after_marker"] == 3 and receipt["lock"]["retries"] == []
    assert receipt["threads"]["threadpool_limits"] == 8 and receipt["freeze"]["spec_sha256"] == SPEC_HASH
    assert receipt["predictions"]["columns"] == {"p_main": "predict_tabular", "p_main@raw": "predict_tabular",
                                                 "p_reference": "predict_tabular", "p_seq_fused": "predict_sequence"}
    out = study.out("2024-25")
    assert json.loads((out / "primary" / "result.json").read_text())["nan_metric"] is None
    assert (out / "analysis_D" / "shap.csv").is_file()
    for rel, sha in receipt["output_files"].items():
        assert foul_freeze.sha256_file(out / rel) == sha
    entries = foul_runner.ledger_entries()
    assert [e["event"] for e in entries] == ["scoring_started", "scoring_completed"]
    assert entries[1]["manifest_sha256"] == foul_freeze.sha256_file(study.manifest)
    assert entries[1]["receipt_sha256"] == foul_freeze.sha256_file(out / "receipt.json")
    assert entries[1]["output"] == "output/foul-study/stage5/2024-25"

    # The runner committed the ledger and the marker itself (scoring_started before any row, then completion).
    assert receipt["commits"]["scoring_started"] and len(receipt["ledger_commit"]) == 40
    assert git(study.work, "status", "--porcelain", "--", foul_runner.LEDGER_RELPATH,
               foul_runner.ATTEMPTS_RELDIR) == ""
    assert git(study.work, "log", "--format=%s", "-2").splitlines() == [
        f"foul-runner: scoring_completed 2024-25 completed ({receipt['attempt_id']})",
        f"foul-runner: scoring_started 2024-25 ({receipt['attempt_id']})"]
    # Second scoring of the same season: refused.
    with pytest.raises(foul_runner.RunnerRefusal, match="already has a scoring receipt"):
        foul_runner.score("2024-25", study.manifest, study.out("again"))
    path = foul_runner.ledger_path()
    path.write_text(path.read_text() + " ")
    with pytest.raises(foul_runner.RunnerRefusal, match="uncommitted"):
        foul_runner.score("2025-26", study.manifest, study.out("2025-26"))
    git(study.work, "checkout", "--", foul_runner.LEDGER_RELPATH)
    assert not study.out("again").exists()

    receipt = foul_runner.score("2025-26", study.manifest, study.out("2025-26"))
    assert receipt["status"] == "completed" and receipt["steps"]["analysis_O"]["status"] == "ok"
    result = foul_runner.decide(study.manifest, study.out("decision"))
    assert result == {"category": "stand-in", "seasons": ["2024-25", "2025-26"]}
    assert foul_runner.ledger_entries()[-1]["event"] == "decision_recorded"
    assert git(study.work, "status", "--porcelain", "--", foul_runner.LEDGER_RELPATH) == ""
    with pytest.raises(foul_runner.RunnerRefusal, match="already recorded"):
        foul_runner.decide(study.manifest, study.out("decision2"))


def _ledger_bytes(entries):
    ledger = {"ledger_version": foul_runner.LEDGER_VERSION, "study": foul_freeze.STUDY, "entries": entries}
    return json.dumps(ledger, indent=2, sort_keys=True) + "\n"


def test_prior_receipt_on_origin_refuses(study):
    study.freeze()
    path = study.work / foul_runner.LEDGER_RELPATH
    path.parent.mkdir(parents=True)
    path.write_text(_ledger_bytes([{"event": "scoring_started", "season": "2025-26", "attempt_id": "x"}]))
    study.commit_all("ledger elsewhere")
    study.push()
    git(study.work, "reset", "--quiet", "--hard", "HEAD~1")  # local HEAD and tree no longer hold it
    assert not path.exists()
    with pytest.raises(foul_runner.RunnerRefusal, match=r"already has a scoring receipt.*commit"):
        foul_runner.score("2025-26", study.manifest, study.out("a"))  # still reachable locally (reflog, remote ref)
    git(study.work, "update-ref", "-d", "refs/remotes/origin/main")
    git(study.work, "reflog", "expire", "--expire=now", "--all")
    git(study.work, "gc", "--quiet", "--prune=now")
    with pytest.raises(foul_runner.RunnerRefusal, match=r"already has a scoring receipt.*origin/main"):
        foul_runner.score("2025-26", study.manifest, study.out("a"))


def test_attempt_marker_or_malformed_ledger_refuses(study):
    study.freeze()
    marker = foul_runner._attempt_marker("2024-25")
    marker.parent.mkdir(parents=True)
    marker.write_text("{}\n")
    study.commit_all("marker")
    with pytest.raises(foul_runner.RunnerRefusal, match="attempt marker"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    path = study.work / foul_runner.LEDGER_RELPATH
    path.write_text('{"entries": []}\n')
    study.commit_all("bad ledger")
    with pytest.raises(foul_runner.RunnerRefusal, match="malformed"):
        foul_runner.score("2025-26", study.manifest, study.out("b"))


def test_aborted_scoring_still_counts(study, monkeypatch):
    study.freeze()
    original = foul_runner.load_outcomes

    def broken(ctx):
        raise RuntimeError("targets unreadable")
    monkeypatch.setattr(foul_runner, "load_outcomes", broken)
    with pytest.raises(RuntimeError, match="targets unreadable"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    entries = foul_runner.ledger_entries()
    assert [e["event"] for e in entries] == ["scoring_started", "scoring_completed"]
    assert entries[1]["status"] == "aborted"
    study.commit_all("ledger: aborted")
    monkeypatch.setattr(foul_runner, "load_outcomes", original)
    with pytest.raises(foul_runner.RunnerRefusal):
        foul_runner.score("2024-25", study.manifest, study.out("b"))


def test_prediction_failure_counts_as_scored_because_season_rows_were_read(study, monkeypatch):
    study.freeze()
    monkeypatch.setattr(sys.modules["whistle_research.foul_seqmodel"], "predict_frozen",
                        lambda ctx: predict_sequences(ctx).assign(p_seq_fused=1.5))
    before = len(foul_lock.access_log())
    with pytest.raises(foul_runner.ScoringError, match="out-of-range"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    # Only the scored and training seasons' (locked) feature and lineup rows were read; no target was loaded.
    reads = foul_lock.access_log()[before:]
    seasons = sorted(["2024-25", *foul_archives.TRAINING])
    assert [(r.get("table"), r["seasons"]) for r in reads] == [(foul_freeze.FEATURE_TABLE, seasons),
                                                               (foul_freeze.LINEUP_TABLE, seasons)]
    # The feature table's history columns are outcome-bearing: the attempt marker and scoring_started were written
    # before that read, so the aborted attempt is on record and the season cannot be scored again.
    events = [(e["event"], e.get("status")) for e in foul_runner.ledger_entries()]
    assert events == [("scoring_started", None), ("scoring_completed", "aborted")]
    assert foul_runner._attempt_marker("2024-25").exists()


def test_frozen_inputs_preflight_refuses_before_any_season_row(study, monkeypatch):
    study.freeze()
    monkeypatch.setattr(foul_runner, "frozen_inputs_problems", lambda *a, **k: ["threshold.json is missing"])
    before = len(foul_lock.access_log())
    with pytest.raises(foul_runner.RunnerRefusal, match="threshold.json"):
        foul_runner.score("2024-25", study.manifest, study.out("b"))
    assert foul_lock.access_log()[before:] == [] and not foul_runner.ledger_path().exists()


def test_predictor_hooks_cannot_read_targets(study, monkeypatch):
    study.freeze()

    def peek(ctx):
        ctx.load_targets("2024-25", "peek inside a predictor")
        return predict_sequences(ctx)

    monkeypatch.setattr(sys.modules["whistle_research.foul_seqmodel"], "predict_frozen", peek)
    before = len(foul_lock.access_log())
    with pytest.raises(foul_runner.ScoringError, match="predictor hooks may not load targets"):
        foul_runner.score("2024-25", study.manifest, study.out("c"))
    assert foul_runner.target_records(foul_lock.access_log()[before:]) == []


def test_a_target_read_inside_a_predictor_is_an_error_even_outside_the_context(study, monkeypatch):
    study.freeze()

    def sneak(ctx):
        foul_lock.load_targets(ctx.inputs["features"], ["2024-25"], purpose="sneak")
        return predict_sequences(ctx)

    monkeypatch.setattr(sys.modules["whistle_research.foul_seqmodel"], "predict_frozen", sneak)
    with pytest.raises(foul_runner.ScoringError, match="loaded targets"):
        foul_runner.score("2024-25", study.manifest, study.out("d"))


# --- development mode -----------------------------------------------------------------------------

@pytest.fixture
def dev_data(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise AssertionError("dev mode must not consult git")
    monkeypatch.setattr(foul_lock, "_git", no_git)
    monkeypatch.setattr(foul_freeze, "_git", no_git)
    monkeypatch.setattr(foul_runner, "stage2_binding_problems", lambda *args, **kwargs: [])
    fake_hooks(monkeypatch)
    features = tmp_path / "features"
    write_features(features)
    models = tmp_path / "dev-models"
    models.mkdir()
    (models / "main.json").write_text("{}\n")
    return types.SimpleNamespace(features=features, models=models, root=tmp_path)


def test_dev_mode_runs_full_pipeline_on_2021_22(dev_data):
    before = len(foul_lock.access_log())
    ledger = foul_runner.ledger_path()  # committed since Stage 5 (2026-12-14): it must stay byte-identical
    ledger_before = ledger.read_bytes() if ledger.exists() else None
    out = dev_data.root / "dev-run"
    receipt = foul_runner.run_dev(dev_data.models, dev_data.features, out)
    assert receipt["mode"] == "dev" and receipt["status"] == "completed", receipt["failed_steps"]
    assert receipt["season"] == "2021-22" and receipt["split"]["train_seasons"] == ["2020-21"]
    assert "not a scoring receipt" in receipt["note"]
    assert set(receipt["steps"]) == {h.step for h in STANDIN_ANALYSES}
    assert receipt["steps"]["analysis_O"]["status"] == "ok" and "dev code-path" in receipt["steps"]["analysis_O"]["note"]
    reads = foul_lock.access_log()[before:]
    tables = (foul_freeze.FEATURE_TABLE, foul_freeze.LINEUP_TABLE)
    assert [(r.get("table"), tuple(r["seasons"])) for r in reads if r.get("table") in tables] == [
        (foul_freeze.FEATURE_TABLE, ("2020-21", "2021-22")), (foul_freeze.LINEUP_TABLE, ("2020-21", "2021-22"))]
    assert [tuple(r["seasons"]) for r in reads if r.get("table") not in tables] == [("2020-21", "2021-22")]
    assert receipt["threads"]["threadpool_limits"] == 8 and receipt["lock"]["lock_evaluations"] == 0
    predictions = pd.read_pickle(out / "predictions.pkl")
    expected = synthetic()[0].query("season == '2021-22'")
    assert len(predictions) == len(expected)
    assert list(predictions.columns) == ["game_id", "possession_number", "p_main", "p_main@raw", "p_reference",
                                         "p_seq_fused"]
    assert (predictions[["game_id", "possession_number"]].to_numpy()
            == np.array(sorted(zip(expected["game_id"], expected["possession_number"])), dtype=object)).all()
    result = json.loads((out / "primary" / "result.json").read_text())
    assert result["rows"] == len(expected) and result["season"] == "2021-22"
    assert (ledger.read_bytes() if ledger.exists() else None) == ledger_before  # dev mode never writes the ledger
    with pytest.raises(foul_runner.RunnerRefusal, match="exists"):
        foul_runner.run_dev(dev_data.models, dev_data.features, out)


def test_dev_mode_records_step_failures_and_keeps_going(dev_data, monkeypatch):
    def failing(ctx, analysis):
        if analysis == "K":
            raise RuntimeError("crowd step failed")
        return run_secondary(ctx, analysis)
    monkeypatch.setattr(sys.modules["whistle_research.foul_analysis"], "run_secondary", failing)
    out = dev_data.root / "dev-run"
    receipt = foul_runner.run_dev(dev_data.models, dev_data.features, out)
    assert receipt["status"] == "completed_with_failures" and receipt["failed_steps"] == ["analysis_K"]
    assert "crowd step failed" in (out / "analysis_K" / "error.txt").read_text()
    assert receipt["steps"]["analysis_L"]["status"] == "ok"


def test_dev_hooks_cannot_reach_other_seasons(dev_data):
    seen = {}

    def greedy(ctx):
        for season in ("2025-26", "2022-23"):
            with pytest.raises(foul_runner.ScoringError, match="only for"):
                ctx.load_targets(season, "peek")
        seen["train"] = len(ctx.load_targets("2020-21", "allowed"))
        return {}
    hooks = (foul_runner.Hook("primary", greedy, ("5",)),)
    receipt = foul_runner.run_dev(dev_data.models, dev_data.features, dev_data.root / "o",
                                  analysis_hooks=hooks)
    assert receipt["status"] == "completed" and seen["train"] > 0


def test_dev_mode_rejects_bad_predictions_before_outcomes(dev_data):
    before = len(foul_lock.access_log())

    def short(ctx):
        return predict_models(ctx).iloc[1:]
    hooks = (foul_runner.Hook("predict_tabular", short, ("5",)),)
    with pytest.raises(foul_runner.ScoringError, match="one row per scored possession"):
        foul_runner.run_dev(dev_data.models, dev_data.features, dev_data.root / "o", predictor_hooks=hooks)
    # Only the scored season's (locked) feature and lineup rows were read; no target was loaded.
    assert [r.get("table") for r in foul_lock.access_log()[before:]] == [foul_freeze.FEATURE_TABLE,
                                                                        foul_freeze.LINEUP_TABLE]


def test_dev_cli(dev_data, capsys):
    out = dev_data.root / "cli-run"
    code = foul_runner.main(["--dev", "--models", str(dev_data.models), "--features", str(dev_data.features),
                             "--output", str(out)])
    printed = json.loads(capsys.readouterr().out)
    assert code == 0 and printed["status"] == "completed" and printed["season"] == "2021-22"
    code = foul_runner.main(["--season", "2023-24", "--manifest", "m.json", "--output", str(dev_data.root / "x")])
    assert code == 3 and "not a declared test season" in capsys.readouterr().out


# --- declarations -----------------------------------------------------------------------------------

def test_declarations_match_the_design_notes():
    assert foul_runner.SECONDARY_IDS == tuple("ABCDEFGHIJKLMNOP")
    listed = {a["id"]: a["run_by"] for a in foul_runner.secondary_analysis_list()}
    assert all(isinstance(listed[a], list) and listed[a] for a in "ABCDEFGHIJKLMNO")
    assert listed["P"] == "separate independent replay script"
    for hook in (*foul_runner.PREDICTOR_HOOKS, *foul_runner.ANALYSIS_HOOKS):
        module = hook.target.partition(":")[0]
        assert module.rpartition(".")[2] in foul_freeze.FREEZE_MODULES
    assert foul_freeze.FREEZE_MODULES == (*foul_spec.FREEZE_MODULES, *foul_spec.FREEZE_GATEKEEPERS)
    bound = set(foul_freeze.bound_modules())
    assert {"foul_archives", "foul_parser", "foul_stage2", "foul_crowd", "foul_metadata", "foul_cohort",
            "possessions", "reconcile"} <= bound and set(foul_freeze.FREEZE_MODULES) <= bound
    assert foul_runner.TEST_SEASONS == foul_archives.TEST == ("2024-25", "2025-26")
    assert foul_freeze.FREEZE_TAG == foul_lock.FREEZE_TAG


def test_bound_modules_cover_internal_imports():
    """Every whistle_research module a bound module imports (transitively, lazy imports too) is bound."""
    bound = set(foul_freeze.bound_modules())
    for name in sorted(bound):
        path = PACKAGE / f"{name}.py"
        if not path.is_file():
            continue  # modules other Stage 4 agents are still writing
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("whistle_research"):
                names = [node.module.partition(".")[2]] if "." in node.module else [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name.partition(".")[2] for a in node.names if a.name.startswith("whistle_research.")]
            else:
                continue
            for imported in names:
                if imported and (PACKAGE / f"{imported}.py").is_file():
                    assert imported in bound, f"{name} imports unbound module {imported}"


def test_decision_hook_uses_the_approved_categories():
    foul_eval = pytest.importorskip("whistle_research.foul_eval")

    def bar(statistical, practical):
        return {"bar": {"skill": 0.03 if practical else 0.01, "delta_mean_log_loss": -0.001,
                        "delta_interval_95": [-0.002, -0.0005] if statistical else [-0.001, 0.001],
                        "statistical": statistical, "practical": practical}}
    cases = {((True, True), (True, True)): "useful", ((True, True), (True, False)): "real_but_below_bar",
             ((False, False), (False, True)): "unsupported", ((True, True), (False, False)): "inconclusive"}
    for (a, b), expected in cases.items():
        result = foul_runner.decide_category({"2024-25": bar(*a), "2025-26": bar(*b)})
        assert result["category"] == expected and result["label"] == foul_eval.CATEGORY_LABELS[expected]


def test_coverage_note_on_every_2025_26_result():
    assert foul_runner.coverage_note("2024-25") is None
    note = foul_runner.coverage_note("2025-26")
    assert "60 of the 85" in note and "2026-05-09" in note and "31 of the 60" in note and "Finals" in note


# --- prospective season (spec prospective_protocol()['runner'], amendment foul-predictor-v1.1) ---------------------

PROSPECTIVE_BUILD_REL = "output/foul-study/prospective/stage2"
PROSPECTIVE_METADATA_REL = "output/foul-study/prospective/stage1/metadata/games.csv"


def write_prospective(work: pathlib.Path) -> types.SimpleNamespace:
    """A complete synthetic registry under ``work`` (foul_prospective.declare/record_stage1) and a synthetic
    prospective Stage 2 build of 2026-27 (features, lineups, targets and an event store written through foul_lock,
    receipts chained to the registry) that ``foul_prospective.verify_stage2`` accepts. Needs foul_lock.REPO_ROOT =
    ``work``."""
    import hashlib

    from whistle_research import foul_prospective as fp, foul_sequences

    def sha(data):
        return hashlib.sha256(data).hexdigest()
    metadata = work / PROSPECTIVE_METADATA_REL
    metadata.parent.mkdir(parents=True)
    metadata.write_text("game_id,season,crew\n0022600001,2026-27,7|8|9\n0022600002,2026-27,\n")
    officials = metadata.parent / "pbp_officials.csv"
    officials.write_text("game_id\n")
    archives = [{"file": name, "commit": "1" * 40, "bytes": 1000 + i, "sha256": f"{i + 10:x}" * 64}
                for i, name in enumerate(sorted(fp.EXPECTED_ARCHIVES))]
    fp.declare(work, archives, cup_final={"date": "2026-12-15", "teams": [1610612737, 1610612738]},
               cup_final_source="synthetic registry (runner tests)")
    stage1 = {"parser_version": "canonical_candidate_v8", **{k: "0" * 64 for k in fp.STAGE1_HASH_KEYS},
              "metadata_sha256": sha(metadata.read_bytes()), "pbp_officials_sha256": sha(officials.read_bytes()),
              "builder_sha256": {m: "1" * 64 for m in fp.BUILDER_MODULES}}
    fp.record_stage1(work, stage1)
    info = fp.read_registry(work, require_stage1=True)
    features, lineups, targets = synthetic()
    keep = features["season"] == "2024-25"
    relabel = {"season": "2026-27", "date": lambda f: f["date"].str.replace("2024-", "2026-", regex=False),
               "game_id": lambda f: f["game_id"].str.replace("0022400", "0022600").str.replace("0042400", "0042600")}
    features, lineups, targets = (f[keep.to_numpy()].assign(**{k: v for k, v in relabel.items() if k in f.columns})
                                  for f in (features, lineups, targets))
    out = work / PROSPECTIVE_BUILD_REL
    state, sequences, feature_dir = (out / name for name in fp.STAGE2_DIRS)
    pad = {"pad_per_row": 4096}
    foul_lock.write_locked_frame(features, state, "state", **pad)
    foul_lock.write_targets(targets, state, **pad)
    foul_lock.write_locked_arrays(sequences, foul_sequences.EVENTS_TABLE,
                                  {"synthetic_2026": (fp.SEASON, b"\0" * 64, 1)}, **pad)
    foul_lock.write_locked_frame(features, feature_dir, foul_freeze.FEATURE_TABLE, **pad)
    foul_lock.write_locked_frame(lineups, feature_dir, foul_freeze.LINEUP_TABLE, **pad)
    foul_lock.write_targets(targets, feature_dir, **pad)
    here = pathlib.Path(fp.__file__).parent
    modules = lambda *names: {n: sha((here / f"{n}.py").read_bytes()) for n in names}  # noqa: E731
    file_sha = lambda path: sha(path.read_bytes())  # noqa: E731
    s1 = info["stage1"]
    common = {"ledger_file_sha256": s1["ledger_sha256"], "rows_selected_file_sha256": s1["selected_rows_file_sha256"],
              "metadata_sha256": s1["metadata_sha256"], "cohort_receipt_sha256": s1["cohort_receipt_sha256"],
              "archives": {n: {"sha256": r["sha256"], "bytes": r["bytes"]} for n, r in info["archives"].items()}}
    (state / "receipt.json").write_text(json.dumps({
        "ok": True, "module_sha256": modules("foul_state", "foul_lock"),
        "inputs": {**common, "team_foul_states_file_sha256": s1["team_foul_states_file_sha256"]},
        "outputs": {rel: file_sha(state / rel) for rel in ("locked/state/manifest.json", "targets/manifest.json")}}))
    (sequences / "receipt.json").write_text(json.dumps({
        "ok": True, "module_sha256": modules("foul_sequences"), "inputs": common,
        "events_manifest_sha256": foul_lock.locked_manifest_sha256(sequences, foul_sequences.EVENTS_TABLE)}))
    (feature_dir / "receipt.json").write_text(json.dumps({
        "ok": True, "module_sha256": modules("foul_features"),
        "inputs": {"state_dir_files_sha256": {"receipt.json": file_sha(state / "receipt.json")},
                   "metadata_sha256": s1["metadata_sha256"], "pbp_officials_sha256": s1["pbp_officials_sha256"]},
        "features_manifest_sha256": foul_lock.locked_manifest_sha256(feature_dir, foul_freeze.FEATURE_TABLE),
        "lineups_manifest_sha256": foul_lock.locked_manifest_sha256(feature_dir, foul_freeze.LINEUP_TABLE),
        "targets_manifest_sha256": file_sha(feature_dir / "targets" / "manifest.json")}))
    fp._write_build_record(info, out, {k: s1[k] for k in fp.STAGE1_PROVENANCE_KEYS}, [fp.SEASON])
    fp.verify_stage2(work, out)
    return types.SimpleNamespace(build=out, metadata=metadata, rows=len(features))


def _phase3_test_double(monkeypatch):
    """foul_lock.lock_state with phase 3 lifted (the dry-run requirement's test double); phases 1 and 2 as derived."""
    real = foul_lock.lock_state

    def lifted():
        state = real()
        state["phase3"] = {**state["phase3"], "lifted": True, "reason": "test double: phase 3 lifted"}
        state["locked_seasons"] = [s for s in state["locked_seasons"] if s != foul_runner.PROSPECTIVE_SEASON]
        if foul_runner.PROSPECTIVE_SEASON not in state["readable_seasons"]:
            state["readable_seasons"] = [*state["readable_seasons"], foul_runner.PROSPECTIVE_SEASON]
        return state
    monkeypatch.setattr(foul_lock, "lock_state", lifted)


def test_prospective_path_finds_2026_27_only_through_the_v1_1_interface():
    """No Stage 4 module reads foul_lock.SEASONS (which never lists 2026-27), and the runner has no registry reader
    of its own (spec prospective_protocol()['runner'])."""
    for name in ("foul_runner", "foul_model", "foul_analysis", "foul_eval", "foul_seqmodel", "foul_freeze",
                 "foul_crowd"):
        tree = ast.parse((PACKAGE / f"{name}.py").read_text())
        used = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "SEASONS"
                and isinstance(node.value, ast.Name) and node.value.id == "foul_lock"]
        assert not used, f"{name} reads foul_lock.SEASONS at lines {used}"
    text = (PACKAGE / "foul_runner.py").read_text()
    assert "def prospective_registry" not in text and "registry.json" not in text
    for call in ("foul_prospective.read_registry(root, require_stage1=True)", "foul_prospective.verify_stage2(",
                 "foul_lock.study_seasons()", '["phase3"]', "foul_lock.phase3_record(",
                 "foul_lock.prospective_output_problems(output)"):
        assert call in text.replace("lock.get(\"phase3\")", "lock[\"phase3\"]"), call


def test_prospective_scoring_fails_closed_without_a_verified_registry(monkeypatch, tmp_path):
    from whistle_research import foul_prospective

    monkeypatch.setattr(foul_lock, "REPO_ROOT", tmp_path)
    with pytest.raises(foul_runner.RunnerRefusal, match="no prospective registry"):
        foul_runner.score_prospective(tmp_path / "manifest.json", tmp_path / "out", tmp_path / "b", tmp_path / "m")

    def broken(root, require_stage1=False):
        raise foul_prospective.ProspectiveError("the registry is a draft")
    monkeypatch.setattr(foul_prospective, "read_registry", broken)
    with pytest.raises(foul_runner.RunnerRefusal, match="does not verify: the registry is a draft"):
        foul_runner.score_prospective(tmp_path / "manifest.json", tmp_path / "out", tmp_path / "b", tmp_path / "m")
    monkeypatch.setattr(foul_prospective, "read_registry", lambda root, require_stage1=False: {"stage1": {}})
    monkeypatch.setattr(foul_lock, "study_seasons", lambda: tuple(foul_lock.SEASONS))
    with pytest.raises(foul_runner.RunnerRefusal, match="not a study season"):
        foul_runner.score_prospective(tmp_path / "manifest.json", tmp_path / "out", tmp_path / "b", tmp_path / "m")
    assert not (tmp_path / "out").exists()
    assert foul_runner.prospective_state({"season": "2026-27", "bar": {
        "skill": 0.01, "delta_interval_95": [-0.01, -0.001], "statistical": True, "practical": False}})["state"] == \
        "statistical_only"


def test_prospective_scoring_once_from_the_verified_build(study, monkeypatch):
    """Spec freeze_protocol()['pre_freeze_requirements'][2] in miniature: a synthetic verified registry and build;
    refused while phase 3 is in force and before any record is written; completed with every output when a test
    double lifts phase 3, without moving HEAD off the tag; a second scoring is refused."""
    study.freeze()
    tag_commit = git(study.work, "rev-parse", "HEAD").strip()
    world = write_prospective(study.work)
    args = (study.manifest, study.out("2026-27"), world.build, world.metadata)
    # The build and metadata must verify: another metadata file is refused.
    other = world.metadata.with_name("other.csv")
    other.write_text("game_id,crew\n")
    with pytest.raises(foul_runner.RunnerRefusal, match="metadata"):
        foul_runner.score_prospective(study.manifest, study.out("x"), world.build, other)
    # Phase 3 in force (the registry is not on origin/main): refused before any record.
    with pytest.raises(foul_runner.RunnerRefusal, match="phase 3 holds 2026-27"):
        foul_runner.score_prospective(*args)
    # Output inside the checkout but outside output/: refused before the marker.
    with pytest.raises(foul_runner.RunnerRefusal, match="prospective output directory is not allowed"):
        foul_runner.score_prospective(study.manifest, study.work / "results-2026-27", world.build, world.metadata)
    assert not foul_runner._attempt_marker("2026-27").exists() and not foul_runner.ledger_path().exists()
    assert not study.out("2026-27").exists()

    _phase3_test_double(monkeypatch)
    analysis = sys.modules["whistle_research.foul_analysis"]
    stand_in = analysis.primary
    monkeypatch.setattr(analysis, "primary", lambda ctx: {**stand_in(ctx), "bar": {
        "skill": 0.01, "delta_interval_95": [-0.01, -0.002], "statistical": True, "practical": False}})
    before = len(foul_lock.access_log())
    receipt = foul_runner.score_prospective(*args)
    assert receipt["status"] == "completed", (receipt["failed_steps"], receipt["integrity_problems"])
    assert receipt["mode"] == "prospective" and receipt["season"] == "2026-27"
    assert receipt["prospective_state"]["state"] == "statistical_only"
    assert receipt["lock"]["phase3"]["lifted"] is True and receipt["ledger_ref"] == foul_runner.PROSPECTIVE_RECORD_REF
    assert receipt["registry"]["registry_sha256"] and receipt["prospective_build"]["seasons"] == ["2026-27"]
    written = json.loads((study.out("2026-27") / "receipt.json").read_text())
    assert written["registry"] == receipt["registry"] and written["prospective_build"] == receipt["prospective_build"]
    assert written["records"] == {"ref": foul_runner.PROSPECTIVE_RECORD_REF,
                                  "publish": list(foul_runner.PROSPECTIVE_PUBLISH_STEPS)}
    assert receipt["publish"] == list(foul_runner.PROSPECTIVE_PUBLISH_STEPS)
    assert receipt["ledger_before"]["remote_record_ref_checked"] == 0
    assert written["lock"]["phase3"]["lifted"] is True
    assert receipt["predictions"]["rows"] == world.rows
    reads = foul_lock.access_log()[before:]
    build = str(world.build / "features")
    scored = [r for r in reads if "2026-27" in r["seasons"]]
    assert scored and all(r["seasons"] == ["2026-27"] for r in scored)
    assert all(str(r.get("target_dir") or r.get("dir")).startswith(build) for r in scored)
    assert all(r.get("prospective_build_sha256") == receipt["prospective_build"]["build_sha256"] for r in scored)
    training = [r for r in reads if "2026-27" not in r["seasons"]]
    assert training and all(r["seasons"] == sorted(foul_archives.TRAINING) for r in training)
    assert not any(str(r.get("target_dir") or r.get("dir")).startswith(build) for r in training)
    # HEAD is still the tag commit (phase 3); the records are committed on the runner's ref and in HEAD's reflog.
    assert git(study.work, "rev-parse", "HEAD").strip() == tag_commit
    assert git(study.work, "symbolic-ref", "HEAD").strip() == "refs/heads/main"
    record_commits = git(study.work, "log", "--format=%H", foul_runner.PROSPECTIVE_RECORD_REF, "-2").split()
    assert set(record_commits) <= set(git(study.work, "log", "--walk-reflogs", "--format=%H", "HEAD").split())
    assert git(study.work, "log", "--format=%s", foul_runner.PROSPECTIVE_RECORD_REF, "-2").splitlines() == [
        f"foul-runner: scoring_completed 2026-27 completed ({receipt['attempt_id']})",
        f"foul-runner: scoring_started 2026-27 ({receipt['attempt_id']})"]
    assert [e["event"] for e in foul_runner.ledger_entries()] == ["scoring_started", "scoring_completed"]
    assert git(study.work, "show", f"{foul_runner.PROSPECTIVE_RECORD_REF}:{foul_runner.LEDGER_RELPATH}") == \
        foul_runner.ledger_path().read_text()
    assert git(study.work, "diff", "--cached", "--name-only") == ""
    # A second scoring is refused (marker, ledger and the committed record).
    with pytest.raises(foul_runner.RunnerRefusal, match="2026-27"):
        foul_runner.score_prospective(study.manifest, study.out("again"), world.build, world.metadata)
    foul_runner._attempt_marker("2026-27").unlink()
    git(study.work, "rm", "--quiet", "--cached", "--ignore-unmatch", foul_runner.LEDGER_RELPATH)
    foul_runner.ledger_path().unlink()
    with pytest.raises(foul_runner.RunnerRefusal, match=r"already has a scoring receipt.*commit"):
        foul_runner.score_prospective(study.manifest, study.out("again"), world.build, world.metadata)
    assert not study.out("again").exists()


def test_build_manifest_refuses_a_spec_with_another_analysis_list(study):
    spec = sys.modules["whistle_research.foul_spec"]
    spec.secondary_analyses = lambda: {a: {} for a in "ABCDEFGHIJKLMNOPQ"}
    with pytest.raises(foul_freeze.FreezeError, match="different ids"):
        study.build()
    spec.secondary_analyses = lambda: {a: {} for a in "ABCDEFGHIJKLMNOP"}
    assert study.build()["spec"]["spec_sha256"] == SPEC_HASH


def test_tabular_glue_predicts_every_frozen_model(tmp_path):
    """predict_tabular and the scikit-learn view reproduce foul_model.predict_variant on a tiny frozen model."""
    foul_model = pytest.importorskip("whistle_research.foul_model")
    from sklearn.ensemble import HistGradientBoostingClassifier

    rng = np.random.default_rng(5)
    n = 400
    frame = pd.DataFrame({c: rng.normal(size=n) for c in foul_model.POOL_COLUMNS})
    frame["prev_end"] = rng.choice(list(foul_model.PREV_END_CATEGORIES), size=n)
    for c in ("offense_team_id", "defense_team_id"):
        frame[c] = rng.integers(1, 30, size=n)
    frame.insert(0, "game_id", [f"00220{i // 40:05d}" for i in range(n)])
    frame.insert(1, "possession_number", [i % 40 + 1 for i in range(n)])
    frame.insert(2, "season", "2021-22")
    y = (rng.random(n) < 0.2).astype(int)
    features = ("clock", "period", "prev_end")
    design = foul_model.design_features("tree", features)  # prev_end as its indicator columns
    x = foul_model.pool_matrix(frame)[:, foul_model.column_indices(design)]
    est = HistGradientBoostingClassifier(max_iter=5).fit(x, y)
    train = {"seasons": ["2020-21"], "rows": n, "games": 10}
    models = tmp_path / "models"
    entries = {}
    for name, calibration in (("main", {"a": 0.1, "b": 0.9}), ("reference", None)):
        model = foul_model.FittedModel(name, "tree", "hgb", {}, features, "y_any", 5, est, calibration, train, {})
        entries[name] = foul_model.save_model(model, models / "models")
    (models / "manifest.json").write_text(json.dumps({"split": "dev", "models": entries}))
    ctx = foul_runner.ScoringContext(mode="dev", season="2021-22", split=foul_runner.DEV_SPLIT, model_dir=models,
                                     inputs={}, features=frame)
    out = foul_runner.predict_tabular(ctx)
    assert set(out.columns) == {"game_id", "possession_number", "p_main", "p_main@raw", "p_reference"}
    raw = est.predict_proba(x)[:, 1]
    assert np.allclose(out["p_main@raw"], foul_model.clip(raw)) and np.allclose(out["p_reference"], out["p_main@raw"])
    assert not np.allclose(out["p_main"], out["p_main@raw"])  # calibration applied to the frozen main model
    view = foul_runner.frozen_classifier("main", foul_runner.tabular_models(ctx)["main"])
    assert np.allclose(view.predict_proba(pd.DataFrame(x, columns=design))[:, 1], out["p_main@raw"])
    framed = foul_runner.model_frame(ctx, foul_runner.tabular_models(ctx)["main"])
    assert list(framed.columns) == ["game_id", "possession_number", "season", *design]
    bad = foul_runner.ScoringContext(mode="final", season="2024-25", split=foul_runner.final_split("2024-25"),
                                     model_dir=models, inputs={}, features=frame)
    with pytest.raises(foul_runner.ScoringError, match="split"):
        foul_runner.predict_tabular(bad)


def test_load_crowd_reads_the_locked_table_bound_by_its_report(tmp_path):
    """[K] input: foul-crowd-v2 stores the crowd table per season through foul_lock; the report binds it."""
    crowd = pd.DataFrame({"game_id": ["0022000001", "0022100001"], "season": ["2020-21", "2021-22"],
                          "l2m_subset": [1, 0], "attendance": [np.nan, 15000.0]})
    manifest = foul_lock.write_locked_frame(crowd, tmp_path, foul_runner.CROWD_TABLE)
    report = {"outputs": {foul_runner.CROWD_TABLE: {
        "manifest_sha256": foul_lock.locked_manifest_sha256(tmp_path, foul_runner.CROWD_TABLE)}}}
    (tmp_path / foul_runner.CROWD_REPORT).write_text(json.dumps(report))
    rows = foul_runner.load_crowd(tmp_path, "2021-22")
    assert list(rows["game_id"]) == ["0022100001"] and set(manifest["files"]) == {"2020-21.pkl", "2021-22.pkl"}
    report["outputs"][foul_runner.CROWD_TABLE]["manifest_sha256"] = "0" * 64
    (tmp_path / foul_runner.CROWD_REPORT).write_text(json.dumps(report))
    with pytest.raises(foul_runner.ScoringError, match="crowd_report"):
        foul_runner.load_crowd(tmp_path, "2021-22")


# --- review fixes: hardened git (L4), spec cross-check (S1), completeness (S9) ---------------------------------

def test_freeze_git_ignores_a_substitute_git_on_path(study, monkeypatch, tmp_path):
    shim = tmp_path / "shim"
    shim.mkdir()
    marker = tmp_path / "shim_was_run"
    (shim / "git").write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n")
    (shim / "git").chmod(0o755)
    study.freeze()  # the test's own git (on PATH) commits and pushes; then a substitute git shadows it
    monkeypatch.setenv("PATH", f"{shim}{os.pathsep}{os.environ.get('PATH', '')}")
    assert foul_freeze.origin_ok() == (True, "")
    assert foul_freeze.verify() is True
    assert not marker.exists()  # foul_lock's trusted git only, never the caller's PATH


def test_remote_branch_blob_reads_a_fresh_clone(study):
    found, data = foul_freeze.remote_branch_blob("main", foul_freeze.SPEC_RELPATH)
    assert found and data == (study.work / foul_freeze.SPEC_RELPATH).read_bytes()
    assert foul_freeze.remote_branch_blob("main", "no/such/file.txt") == (False, None)


def _spec_copy():
    """The real foul_spec's public names in a mutable namespace (its functions keep reading the real module)."""
    return types.SimpleNamespace(**{k: getattr(foul_spec, k) for k in dir(foul_spec) if not k.startswith("__")})


def test_spec_consistency_check_passes_on_the_real_declarations_and_fails_closed():
    pytest.importorskip("torch")
    assert foul_freeze.spec_consistency_problems() == []
    spec = _spec_copy()
    spec.SEASON_INDEX = {"2024-25": 2024, "2025-26": 2025}  # the pre-fix bootstrap stream would be refused
    spec.HGB_FIXED = {**foul_spec.HGB_FIXED, "tol": 1e-7}
    problems = foul_freeze.spec_consistency_problems(spec)
    assert any(p.startswith("SEASON_INDEX") for p in problems) and any("HGB_FIXED" in p for p in problems)
    spec = _spec_copy()
    del spec.LC_FRACTIONS  # a missing declaration is a problem, never a pass
    assert foul_freeze.spec_consistency_problems(spec)
    spec = _spec_copy()
    spec.stream = lambda name, *idx: (foul_spec.SEED, 99, *idx) if name == "oof_folds" else foul_spec.stream(name, *idx)
    assert any("fold" in p for p in foul_freeze.spec_consistency_problems(spec))


def test_frozen_inputs_problems_lists_every_missing_input(tmp_path):
    foul_model = pytest.importorskip("whistle_research.foul_model")
    models = tmp_path / "models"
    models.mkdir()
    (models / "manifest.json").write_text(json.dumps({"split": "real", "models": {"main": {}, "reference": {}}}))
    problems = foul_runner.frozen_inputs_problems(models, {"sequences": {}})
    text = " ".join(problems)
    assert "registry models" in text and "drop:referee_crew" in text and "threshold.json" in text
    assert "oof_predictions.pkl" in text and "'crowd'" in text and "'metadata'" in text
    assert all(f"seqmodel/{n}" in text for n in foul_model.SEQUENCE_VARIANTS)


def test_a_withheld_season_makes_the_decision_withheld():
    out = foul_runner.decide_category({"2024-25": {"withheld": True, "reason": "primary failed"},
                                       "2025-26": {"bar": {"statistical": True, "practical": True}}})
    assert out["category"] == "withheld" and out["withheld_seasons"] == {"2024-25": "primary failed"}
    assert "60 of the 85" in out["coverage_notes"]["2025-26"]


def test_clean_tag_checkout_allows_only_ledger_commits_after_the_tag(study):
    study.freeze()
    allowed = (foul_runner.LEDGER_RELPATH, foul_runner.ATTEMPTS_RELDIR)
    assert foul_freeze.clean_tag_checkout_problems(extra_allowed=allowed) == []
    ledger = study.work / foul_runner.LEDGER_RELPATH
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("{}\n")
    study.commit_all("ledger")
    assert foul_freeze.clean_tag_checkout_problems(extra_allowed=allowed) == []
    module = study.work / "src" / "whistle_research" / "foul_runner.py"
    module.write_text(module.read_text() + "# post-freeze edit\n")
    assert any("working tree differs" in p for p in foul_freeze.clean_tag_checkout_problems(extra_allowed=allowed))
    study.commit_all("post-freeze code change")
    problems = foul_freeze.clean_tag_checkout_problems(extra_allowed=allowed)
    assert any("committed after the tag" in p and "foul_runner.py" in p for p in problems)


# --- Stage 4 review fixes (2026-12-12) --------------------------------------------------------------------------

def _refreeze(study):
    """A deliberate re-freeze: rewrite a model file, rebuild the manifest and force-move the tag on origin."""
    _edit_model(study)
    study.manifest.unlink()
    study.build()
    study.commit_all("re-freeze")
    study.push()
    git(study.work, "tag", "-f", "-a", foul_freeze.FREEZE_TAG, "-m", "re-freeze")
    study.push(f"refs/tags/{foul_freeze.FREEZE_TAG}")


def test_a_refreeze_between_seasons_is_refused_and_never_decided(study):
    """L-2: every ledger entry must carry the verified freeze; the second season cannot be scored, and no decision
    can combine two freezes."""
    study.freeze()
    first = foul_runner.score("2024-25", study.manifest, study.out("2024-25"))
    assert first["status"] == "completed"
    _refreeze(study)
    assert foul_freeze.verify() is True  # the moved tag verifies on its own
    with pytest.raises(foul_runner.RunnerRefusal, match="another freeze"):
        foul_runner.score("2025-26", study.manifest, study.out("2025-26"))
    assert not study.out("2025-26").exists() and not foul_runner._attempt_marker("2025-26").exists()
    entries = foul_runner.ledger_entries()
    report = foul_freeze.verify_report()
    freeze = {"manifest_sha256": report["manifest_sha256"], "tag_commit": report["tag_commit"]}
    assert foul_runner.freeze_pin_problems(entries, freeze)
    done = [{**e, "season": "2025-26"} for e in entries]  # as if 2025-26 had been scored under the new freeze
    with pytest.raises(foul_runner.RunnerRefusal, match="not scored under the verified freeze"):
        foul_runner.completed_primary([*entries, *done], freeze)


def test_runner_then_replay_marker_then_next_season(study):
    """L-3/R2: the replay's one-time marker lives in the runner's attempt directory, untracked or committed, so the
    documented order (runner 2024-25, replay 2024-25, runner 2025-26) works in one checkout."""
    study.freeze()
    assert foul_runner.score("2024-25", study.manifest, study.out("2024-25"))["status"] == "completed"
    marker = study.work / foul_runner.ATTEMPTS_RELDIR / "replay-2024-25.json"
    marker.write_text('{"season": "2024-25"}\n')  # what independent_replay.create_markers writes
    allowed = (foul_runner.LEDGER_RELPATH, foul_runner.ATTEMPTS_RELDIR, "output/foul-study/stage5/2025-26")
    assert foul_freeze.clean_tag_checkout_problems(extra_allowed=allowed) == []  # untracked
    study.commit_all("replay marker")
    assert foul_freeze.clean_tag_checkout_problems(extra_allowed=allowed) == []  # committed after the tag
    assert foul_runner.score("2025-26", study.manifest, study.out("2025-26"))["status"] == "completed"


def test_a_reset_or_stash_cannot_reenable_a_scored_season(study):
    """L-8: scoring_started and the marker are committed before any row is read; a later reset, stash or marker
    deletion still refuses (committed versions reachable from any ref or reflog are checked)."""
    study.freeze()
    before = git(study.work, "rev-parse", "HEAD").strip()
    assert foul_runner.score("2024-25", study.manifest, study.out("2024-25"))["status"] == "completed"
    git(study.work, "stash", "--include-untracked")
    with pytest.raises(foul_runner.RunnerRefusal, match="already has a scoring receipt"):
        foul_runner.check_ledger("2024-25", remote=False)
    git(study.work, "reset", "--quiet", "--hard", before)  # the runner's commits are no longer on HEAD
    marker = foul_runner._attempt_marker("2024-25")
    assert not marker.exists() and not foul_runner.ledger_path().exists()
    with pytest.raises(foul_runner.RunnerRefusal, match=r"already has a scoring receipt in the ledger \(commit"):
        foul_runner.check_ledger("2024-25", remote=False)


def test_scoring_started_is_committed_before_any_row_is_read(study, monkeypatch):
    study.freeze()
    seen = {}

    def inspect(*args, **kwargs):
        seen["head_ledger"] = foul_runner._committed("HEAD")
        seen["marker_tracked"] = git(study.work, "ls-files", "--", foul_runner._marker_rel("2024-25")).strip()
        raise RuntimeError("stop before reading")
    monkeypatch.setattr(foul_runner, "load_run_inputs", inspect)
    with pytest.raises(RuntimeError, match="stop before reading"):
        foul_runner.score("2024-25", study.manifest, study.out("a"))
    started = json.loads(seen["head_ledger"])["entries"]
    assert [e["event"] for e in started] == ["scoring_started"] and seen["marker_tracked"]
    assert [e["status"] for e in foul_runner.ledger_entries() if e["event"] == "scoring_completed"] == ["aborted"]
    assert git(study.work, "status", "--porcelain", "--", foul_runner.LEDGER_RELPATH) == ""  # abort committed too


class _HardKill(BaseException):
    """Stands for SIGKILL / power loss: no handler of the runner runs after it."""


def test_a_hard_killed_scoring_is_abandoned_then_withheld(study, monkeypatch):
    """R8: a season with scoring_started and no scoring_completed cannot be decided until --abandon records it as
    aborted; the decision then withholds that season."""
    study.freeze()
    real_append = foul_runner.append_ledger

    def killed(*args, **kwargs):
        raise _HardKill()
    monkeypatch.setattr(foul_runner, "load_run_inputs", killed)
    monkeypatch.setattr(foul_runner, "append_ledger",
                        lambda entry: None if entry["event"] == "scoring_completed" else real_append(entry))
    monkeypatch.setattr(foul_runner, "commit_paths", lambda paths, message, real=foul_runner.commit_paths:
                        real(paths, message) if "scoring_started" in message else "skipped")
    with pytest.raises(_HardKill):
        foul_runner.score("2024-25", study.manifest, study.out("2024-25"))
    monkeypatch.undo()
    _fixture_patches(monkeypatch, study)
    assert [e["event"] for e in foul_runner.ledger_entries()] == ["scoring_started"]
    assert foul_runner.score("2025-26", study.manifest, study.out("2025-26"))["status"] == "completed"
    with pytest.raises(foul_runner.RunnerRefusal, match="--abandon 2024-25"):
        foul_runner.decide(study.manifest, study.out("decision"))
    monkeypatch.setattr(foul_runner, "_runner_process_alive", lambda pid: True)
    with pytest.raises(foul_runner.RunnerRefusal, match="may still be running"):
        foul_runner.abandon("2024-25")
    monkeypatch.setattr(foul_runner, "_runner_process_alive", lambda pid: False)
    with pytest.raises(foul_runner.RunnerRefusal, match="no single unfinished scoring"):
        foul_runner.abandon("2025-26")
    record = foul_runner.abandon("2024-25")
    assert record["status"] == "aborted" and len(record["commit"]) == 40
    with pytest.raises(foul_runner.RunnerRefusal, match="no single unfinished scoring"):
        foul_runner.abandon("2024-25")
    per_season = foul_runner.completed_primary(foul_runner.ledger_entries())
    assert per_season["2024-25"]["withheld"] and "never completed" in per_season["2024-25"]["reason"]
    with pytest.raises(foul_runner.RunnerRefusal):
        foul_runner.score("2024-25", study.manifest, study.out("again"))


def _fixture_patches(monkeypatch, study):
    """Re-apply the study fixture's patches after ``monkeypatch.undo()``."""
    for module in (foul_freeze, foul_lock):
        monkeypatch.setattr(module, "REPO_ROOT", study.work)
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", str(study.origin))
    monkeypatch.setattr(foul_freeze, "__file__", str(study.work / "src" / "whistle_research" / "foul_freeze.py"))
    fake_hooks(monkeypatch, study.work)
    for name in ("frozen_inputs_problems", "stage2_binding_problems", "freeze_binding_problems"):
        monkeypatch.setattr(foul_runner, name, lambda *args, **kwargs: [])
    monkeypatch.setattr(foul_freeze, "spec_consistency_problems", lambda *args, **kwargs: [])
    monkeypatch.setattr(foul_runner, "_load_sequence_store", lambda ctx: None)


def test_runner_process_check():
    assert foul_runner._runner_process_alive(None) is False
    assert foul_runner._runner_process_alive(2 ** 22 + 12345) is False  # no such process
    assert foul_runner._runner_process_alive(os.getpid()) == ("foul_runner" in " ".join(sys.argv))


def test_locked_reads_are_retried_after_the_marker_only(monkeypatch):
    """L-4: a refused lock evaluation (for example a transient git failure) is retried in final runs; dev runs and
    other errors are not retried."""
    monkeypatch.setattr(foul_runner, "LOCKED_READ_DELAYS", (0, 0, 0))
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise foul_lock.OutcomeLocked("git unavailable")
        return "rows"
    before = len(foul_runner._RETRIES)
    assert foul_runner.locked_read("final", "features", flaky) == "rows" and len(calls) == 3
    assert [r["attempt"] for r in foul_runner._RETRIES[before:]] == [1, 2]
    calls.clear()
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_runner.locked_read("dev", "features", flaky)
    assert len(calls) == 1
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_runner.locked_read("final", "x", lambda: (_ for _ in ()).throw(foul_lock.OutcomeLocked("always")))
    with pytest.raises(ValueError):
        foul_runner.locked_read("final", "x", lambda: (_ for _ in ()).throw(ValueError("not a lock refusal")))


def test_run_lock_scope_serves_summaries_without_git(monkeypatch):
    """L-4: inside the run's scope, foul_analysis.guard checks the lock state evaluated once (no git per summary)."""
    foul_analysis = pytest.importorskip("whistle_research.foul_analysis")
    monkeypatch.setattr(foul_lock, "lock_state", lambda: pytest.fail("lock re-derived from git inside the scope"))
    state = {"phase_in_force": None, "locked_seasons": [], "readable_seasons": list(foul_lock.SEASONS)}
    with foul_analysis.lock_scope(state) as scope:
        assert foul_analysis.guard("2024-25") == ("2024-25",)
        assert foul_analysis.guard(["2025-26", "2022-23"]) == ("2022-23", "2025-26")
        assert foul_analysis.guard("2021-22") == ("2021-22",)  # development: summarize_guard, no git
        with pytest.raises(foul_lock.OutcomeLocked, match="unknown"):
            foul_analysis.guard("2030-31")
    assert scope["checks"] == 2
    locked = {"phase_in_force": 2, "locked_seasons": ["2024-25", "2025-26"],
              "readable_seasons": ["2020-21", "2021-22", "2022-23", "2023-24"]}
    with foul_analysis.lock_scope(locked):
        with pytest.raises(foul_lock.OutcomeLocked, match="locked"):
            foul_analysis.guard("2024-25")
    with pytest.raises(foul_analysis.AnalysisError):
        with foul_analysis.lock_scope({"phase_in_force": None}):
            pass


def test_run_lock_scope_knows_2026_27_only_through_study_seasons(monkeypatch):
    """v1.1: the run scope's known seasons are foul_lock.study_seasons() (read once), never foul_lock.SEASONS."""
    foul_analysis = pytest.importorskip("whistle_research.foul_analysis")
    monkeypatch.setattr(foul_lock, "lock_state", lambda: pytest.fail("lock re-derived from git inside the scope"))
    state = {"phase_in_force": None, "locked_seasons": [], "readable_seasons": [*foul_lock.SEASONS, "2026-27"]}
    with foul_analysis.lock_scope(state):
        with pytest.raises(foul_lock.OutcomeLocked, match="unknown"):
            foul_analysis.guard("2026-27")  # no verified registry in this checkout: not a study season
    calls = []
    monkeypatch.setattr(foul_lock, "study_seasons", lambda: calls.append(1) or (*foul_lock.SEASONS, "2026-27"))
    with foul_analysis.lock_scope(state):
        assert foul_analysis.guard("2026-27") == ("2026-27",)
        assert foul_analysis.guard(["2026-27", "2023-24"]) == ("2023-24", "2026-27")
    assert calls == [1]
    with foul_analysis.lock_scope({**state, "readable_seasons": list(foul_lock.SEASONS),
                                   "locked_seasons": ["2026-27"]}):
        with pytest.raises(foul_lock.OutcomeLocked, match="locked"):
            foul_analysis.guard("2026-27")


def test_freeze_binding_checks_split_training_seasons_and_metadata(tmp_path):
    """L-6 / R10: models must come from split 'real' and the training seasons (tabular and network sidecars), and
    the metadata input must be the bound Stage 1 game_metadata.csv."""
    models = tmp_path / "models"
    (models / "models").mkdir(parents=True)
    sidecar = models / "models" / "main.json"
    sidecar.write_text(json.dumps({"train": {"seasons": list(foul_runner.FINAL_TRAIN_SEASONS)}}))
    entry = {"file": "main.pkl", "sidecar": "main.json", "sidecar_sha256": foul_freeze.sha256_file(sidecar)}
    (models / "manifest.json").write_text(json.dumps({"split": "real", "models": {"main": entry}}))
    for network in foul_runner.NETWORKS:
        (models / "seqmodel" / network).mkdir(parents=True)
        (models / "seqmodel" / network / "model.json").write_text(json.dumps(
            {"training": {"seasons": list(foul_runner.FINAL_TRAIN_SEASONS)}}))
    assert foul_runner.model_binding_problems(models) == []
    (models / "manifest.json").write_text(json.dumps({"split": "dev", "models": {"main": entry}}))
    assert any("split 'dev'" in p for p in foul_runner.model_binding_problems(models))
    sidecar.write_text(json.dumps({"train": {"seasons": ["2020-21"]}}))
    entry["sidecar_sha256"] = foul_freeze.sha256_file(sidecar)
    (models / "manifest.json").write_text(json.dumps({"split": "real", "models": {"main": entry}}))
    assert any("main was trained on ['2020-21']" in p for p in foul_runner.model_binding_problems(models))
    sidecar.write_text("{}")
    assert any("sidecar" in p for p in foul_runner.model_binding_problems(models))
    (models / "seqmodel" / "nn_features" / "model.json").write_text(json.dumps({"training": {"seasons": ["2020-21"]}}))
    assert any("seqmodel/nn_features was trained" in p for p in foul_runner.model_binding_problems(models))
    real = foul_freeze._repo_root() / foul_runner.STAGE1_RECEIPT_RELPATH
    metadata = real.parent / foul_runner.METADATA_FILE
    assert foul_runner.metadata_binding_problems(metadata) == []
    assert foul_runner.metadata_binding_problems(metadata.parent) == []  # a directory holding it
    copy = tmp_path / foul_runner.METADATA_FILE
    copy.write_bytes(metadata.read_bytes() + b"0022499999,2024-25\n")
    assert foul_runner.metadata_binding_problems(copy)


def test_build_manifest_refuses_unbound_inputs_and_ignored_model_files(study, monkeypatch):
    """L-6 / R4: the freeze refuses unbound inputs or models before writing anything, and refuses model files the
    commit policy requires but git ignores (they could not be in the freeze commit)."""
    monkeypatch.setattr(foul_runner, "freeze_binding_problems", lambda *a, **k: ["models were fitted under 'dev'"])
    with pytest.raises(foul_freeze.FreezeError, match="not the bound ones"):
        study.build()
    assert not study.manifest.exists()
    monkeypatch.setattr(foul_runner, "freeze_binding_problems", lambda *a, **k: [])
    ignored = study.work / "output" / "foul-study" / "models"
    shutil.copytree(study.models, ignored)
    with pytest.raises(foul_freeze.FreezeError, match="ignored by git"):
        foul_freeze.build_manifest(ignored, study.features_dir,
                                   inputs={"sequences": study.sequences, "metadata": study.metadata})
    assert not study.manifest.exists()


def test_verify_requires_the_model_files_the_commit_policy_names(study):
    """R4: verify fails when the tagged commit lacks a model file the manifest's commit policy requires."""
    manifest = study.build()
    commit = manifest["model_commit"]
    assert commit["policy"] == "all" and commit["committed"] == sorted(manifest["models"]["files"])
    assert {"manifest.json", "models/main.pkl", "models/main.json"} <= set(commit["committed"])
    git(study.work, "rm", "--quiet", "--cached", f"{MODELS_REL}/models/main.pkl")
    (study.work / ".gitignore").write_text("output/\nmain.pkl\n")
    study.commit_all("freeze without the main model file")
    study.push()
    git(study.work, "tag", "-a", foul_freeze.FREEZE_TAG, "-m", "freeze")
    study.push(f"refs/tags/{foul_freeze.FREEZE_TAG}")
    report = foul_freeze.verify_report()
    assert failed_checks(report) == ["tagged_tree"]
    assert any("lacks model file" in p and "main.pkl" in p for p in report["checks"]["tagged_tree"]["problems"])


def test_required_policy_needs_the_sha_only_model_files_ignored_and_verifies(study, monkeypatch):
    """Freeze-prep dry run (2026-12-12): over the size limit, the files bound by sha256 only are restored into the tag
    checkout before scoring, so the freeze refuses unless git ignores them or the freeze commit holds them (the
    runner's clean-checkout check would refuse them otherwise); with them ignored, the freeze verifies against its
    tag."""
    monkeypatch.setattr(foul_freeze, "MODEL_COMMIT_LIMIT_BYTES", 10)
    sha_only = f"{MODELS_REL}/models/drop_referee_crew.bin"
    git(study.work, "rm", "--quiet", "--cached", sha_only)  # the study fixture committed it; a new model dir is not
    with pytest.raises(foul_freeze.FreezeError, match="bound by sha256 only must be ignored") as refused:
        study.build()
    assert sha_only in str(refused.value)
    assert not study.manifest.exists()
    files = foul_freeze.hash_tree(study.models)
    commit = foul_freeze.model_commit_block(study.models, files)
    assert foul_freeze.sha_only_not_ignored(MODELS_REL, files, commit) == [sha_only]
    git(study.work, "add", "--", sha_only)  # staged: the freeze commit would hold it
    assert foul_freeze.sha_only_not_ignored(MODELS_REL, files, commit) == []
    git(study.work, "rm", "--quiet", "--cached", sha_only)
    (study.work / ".gitignore").write_text(f"output/\n/{sha_only}\n")
    assert foul_freeze.sha_only_not_ignored(MODELS_REL, files, commit) == []
    manifest = study.freeze()
    commit = manifest["model_commit"]
    assert commit["policy"] == "required" and "models/drop_referee_crew.bin" not in commit["committed"]
    assert set(manifest["models"]["files"]) - set(commit["committed"]) == {"models/drop_referee_crew.bin"}
    assert git(study.work, "ls-files", "--", sha_only).strip() == ""
    assert foul_freeze.verify_report()["ok"] is True
    assert foul_freeze.clean_tag_checkout_problems() == []


def test_model_commit_policy_over_the_limit_keeps_the_irreproducible_files(study, monkeypatch):
    monkeypatch.setattr(foul_freeze, "MODEL_COMMIT_LIMIT_BYTES", 10)
    files = {**foul_freeze.hash_tree(study.models), "seqmodel/nn_features/model.json": {"bytes": 5, "sha256": "0"}}
    block = foul_freeze.model_commit_block(study.models, files)
    assert block["policy"] == "required"
    assert block["committed"] == ["manifest.json", "models/main.json", "models/main.pkl",
                                  "seqmodel/nn_features/model.json"]
    # Stage 4 review P1: the fit-all run metadata (the receipt records timings) is committed; the other variants and
    # the prediction frames are bound by sha256 only.
    extra = {name: {"bytes": 5, "sha256": "0"} for name in (
        "receipt.json", "iterations.json", "tuning_curve.json", "threshold.json", "oof_predictions.pkl",
        "tuning_predictions.pkl", "models/hgb_best.pkl", "models/hgb_best.json")}
    block = foul_freeze.model_commit_block(study.models, {**files, **extra})
    assert block["committed"] == ["iterations.json", "manifest.json", "models/main.json", "models/main.pkl",
                                  "receipt.json", "seqmodel/nn_features/model.json", "threshold.json",
                                  "tuning_curve.json"]
    assert "canonical_pickle" in block["rule"] and "receipt" in block["rule"]


def test_withheld_fits_are_accepted_and_reported_as_withheld(tmp_path, monkeypatch):
    """R6: a recorded withheld reference or logistic fit is a complete freeze input; every comparison that needs it is
    reported as withheld (the decision too), never as a failed step or an aborted run."""
    foul_model = pytest.importorskip("whistle_research.foul_model")
    models = tmp_path / "models"
    models.mkdir()
    listed = {n: {} for n in foul_model.default_variant_names() if n not in ("reference", "logistic_all")}
    (models / "manifest.json").write_text(json.dumps({"split": "real", "models": listed, "withheld": {
        "reference": "reference fit withheld: did not converge", "logistic_all": "C=0.01 did not converge"}}))
    problems = " ".join(foul_runner.frozen_inputs_problems(models, {"sequences": 1, "crowd": 1, "metadata": 1}))
    assert "registry models" not in problems
    (models / "manifest.json").write_text(json.dumps({"split": "real", "models": listed, "withheld": {
        "main": "x", "reference": "y"}}))
    assert any("only logistic and reference" in p for p in foul_runner.frozen_inputs_problems(models, {}))
    (models / "manifest.json").write_text(json.dumps({"split": "real", "models": listed,
                                                      "withheld": {"reference": "did not converge"}}))
    frame = pd.DataFrame({"game_id": ["0022400001"] * 4, "possession_number": [1, 2, 3, 4], "season": "2024-25"})
    ctx = foul_runner.ScoringContext(mode="final", season="2024-25", split=foul_runner.final_split("2024-25"),
                                     model_dir=models, inputs={}, features=frame,
                                     predictions=frame[["game_id", "possession_number"]].assign(p_main=0.2),
                                     targets=frame[["game_id", "possession_number"]].assign(y_any=[0, 1, 0, 0]))
    out = tmp_path / "out"
    out.mkdir()

    def needs_reference(view):
        return {"delta": float(foul_runner._p(view, "reference").mean())}
    steps = foul_runner.run_analyses(ctx, [(foul_runner.Hook("primary", "x:y", ("5",)), needs_reference)], out)
    assert steps["primary"]["status"] == "withheld" and "did not converge" in steps["primary"]["reason"]
    result = json.loads((out / "primary" / "result.json").read_text())
    assert result["withheld"] is True
    monkeypatch.setattr(foul_freeze, "REPO_ROOT", tmp_path)  # completed_primary reads results inside the repository
    entries = [{"event": "scoring_started", "season": s, "attempt_id": s} for s in foul_runner.TEST_SEASONS]
    sha = foul_freeze.sha256_file(out / "primary" / "result.json")
    entries += [{"event": "scoring_completed", "season": s, "attempt_id": s, "status": "completed",
                 "output": "out", "output_files": {"primary/result.json": sha}} for s in foul_runner.TEST_SEASONS]
    per_season = foul_runner.completed_primary(entries)
    assert per_season["2024-25"] == {"withheld": True, "reason": result["reason"]}
    assert foul_runner.decide_category(per_season)["category"] == "withheld"


# --- prospective single-scoring records (review findings F1-F3, ENG-1, ENG-2, ENG-5) -------------------------------

def _entry(event, season, **extra):
    return {"event": event, "season": season, "attempt_id": f"{season}-a", **extra}


def _test_season_ledger():
    return _ledger_bytes([_entry("scoring_started", "2024-25"), _entry("scoring_completed", "2024-25"),
                          _entry("scoring_started", "2025-26"), _entry("scoring_completed", "2025-26")])


def _use_checkout(monkeypatch, work):
    for module in (foul_freeze, foul_lock):
        monkeypatch.setattr(module, "REPO_ROOT", work)


def _record_prospective(events=("scoring_started",)):
    """Append 2026-27 entries to the working-tree ledger and commit them with the attempt marker on the runner's
    record ref, as ``_score_season`` does (``append_ledger`` then ``_record``)."""
    marker = foul_runner._attempt_marker("2026-27")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('{"attempt_id": "2026-27-a"}\n')
    commit = None
    for event in events:
        foul_runner.append_ledger(_entry(event, "2026-27"))
        commit = foul_runner._record("2026-27", [foul_runner.LEDGER_RELPATH, foul_runner._marker_rel("2026-27")],
                                     f"foul-runner: {event} 2026-27 (a)")
    return commit


def _tag_clone(study, root, name, *, ledger_from_main=True):
    """A fresh full clone of origin detached at the freeze tag (the phase-3 setup), with origin/main's ledger copied
    into its working tree when origin/main has one."""
    clone = root / name
    git(root, "clone", "--quiet", str(study.origin), str(clone))
    git(clone, "checkout", "--quiet", "--detach", foul_freeze.FREEZE_TAG)
    if ledger_from_main:
        shown = subprocess.run(["git", "show", f"origin/main:{foul_runner.LEDGER_RELPATH}"], cwd=clone,
                               capture_output=True)
        if shown.returncode == 0:
            path = clone / foul_runner.LEDGER_RELPATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(shown.stdout)
    return clone


def test_prospective_record_survives_deleting_its_ref(study):
    """F2: the record ref has no reflog of its own, so each record commit is also entered in HEAD's reflog; HEAD
    (symbolic or detached), the index and the working tree stay as they were, and deleting the ref plus the
    working-tree records still refuses a rescore."""
    study.freeze()
    head = git(study.work, "rev-parse", "HEAD").strip()
    for detached in (False, True):
        if detached:
            git(study.work, "checkout", "--quiet", "--detach")
        commit = _record_prospective(("scoring_started", "scoring_completed"))
        assert git(study.work, "rev-parse", "HEAD").strip() == head
        symbolic = subprocess.run(["git", "symbolic-ref", "--quiet", "HEAD"], cwd=study.work, capture_output=True,
                                  text=True).stdout.strip()
        assert symbolic == ("" if detached else "refs/heads/main")
        assert git(study.work, "diff", "--cached", "--name-only") == ""
        assert commit in git(study.work, "log", "--walk-reflogs", "--format=%H", "HEAD").split()
        assert git(study.work, "reflog", "show", foul_runner.PROSPECTIVE_RECORD_REF) == ""  # no reflog of its own
        foul_runner.ledger_path().unlink()
        foul_runner._attempt_marker("2026-27").unlink()
        git(study.work, "update-ref", "-d", foul_runner.PROSPECTIVE_RECORD_REF)
        assert "2026-27" not in git(study.work, "for-each-ref")
        with pytest.raises(foul_runner.RunnerRefusal, match=r"2026-27 already has a scoring receipt.*\(commit"):
            foul_runner.check_ledger("2026-27", remote=False, prospective=True)
        if not detached:  # the second round records again, as a fresh start of the test
            git(study.work, "reflog", "expire", "--expire=now", "--all")
            git(study.work, "gc", "--quiet", "--prune=now")


def test_prospective_run_starts_from_origin_mains_ledger(study):
    """F3, ENG-5: in the tag checkout (no committed ledger) the working-tree ledger must be origin/main's committed
    ledger, which holds the test seasons; an absent or other ledger is refused before anything is written."""
    study.freeze()
    tag = git(study.work, "rev-parse", "HEAD").strip()
    path = foul_runner.ledger_path()
    path.parent.mkdir(parents=True)
    main_ledger = _test_season_ledger()
    path.write_text(main_ledger)
    study.commit_all("test seasons scored")
    study.push()
    git(study.work, "checkout", "--quiet", "--detach", tag)
    assert not path.exists()
    with pytest.raises(foul_runner.RunnerRefusal, match="differs from origin/main's committed ledger"):
        foul_runner.check_ledger("2026-27", remote=True, prospective=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_ledger_bytes([_entry("scoring_started", "2024-25")]))
    with pytest.raises(foul_runner.RunnerRefusal, match="differs from origin/main's committed ledger"):
        foul_runner.check_ledger("2026-27", remote=True, prospective=True)
    path.write_text(main_ledger)
    state = foul_runner.check_ledger("2026-27", remote=True, prospective=True)
    assert state["entries"] == 4 and state["remote_record_ref_checked"] == 0
    # The records then extend main's ledger (append, never a replacement).
    _record_prospective()
    recorded = json.loads(git(study.work, "show", f"{foul_runner.PROSPECTIVE_RECORD_REF}:{foul_runner.LEDGER_RELPATH}"))
    assert [(e["event"], e["season"]) for e in recorded["entries"]][:4] == [
        (e["event"], e["season"]) for e in json.loads(main_ledger)["entries"]]
    assert recorded["entries"][4]["season"] == "2026-27"


def test_a_shallow_checkout_is_refused(study):
    """F3 (optional part): history-based protection needs the full history."""
    study.freeze()
    shallow = study.work / ".git" / "shallow"
    shallow.write_text(git(study.work, "rev-parse", "HEAD"))
    with pytest.raises(foul_runner.RunnerRefusal, match="shallow clone"):
        foul_runner.check_ledger("2024-25", remote=False)
    shallow.unlink()
    foul_runner.check_ledger("2024-25", remote=False)


def test_published_prospective_records_refuse_a_second_scoring_in_any_fresh_clone(study, tmp_path, monkeypatch):
    """F1, R-PROSP-1, ENG-1: a fresh clone of the tag does not fetch the record ref. Publish step 1 (push the ref)
    makes check_ledger refuse in any fresh tag clone (it reads origin's ref); publish step 2
    (publish_prospective in a main checkout, then push) appends the records to main's ledger, which refuses on its
    own once the ref is gone."""
    study.freeze()
    tag = git(study.work, "rev-parse", "HEAD").strip()
    path = foul_runner.ledger_path()
    path.parent.mkdir(parents=True)
    main_ledger = _test_season_ledger()
    path.write_text(main_ledger)
    study.commit_all("test seasons scored")
    study.push()
    git(study.work, "checkout", "--quiet", "--detach", tag)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(main_ledger)
    foul_runner.check_ledger("2026-27", remote=True, prospective=True)
    record = _record_prospective(("scoring_started", "scoring_completed"))
    # Before step 1, a fresh tag clone sees nothing of the scoring (the gap the publish steps close).
    _use_checkout(monkeypatch, _tag_clone(study, tmp_path, "fresh1"))
    assert foul_runner.check_ledger("2026-27", remote=True, prospective=True)["remote_record_ref_checked"] == 0
    # Step 1: push the record ref; any fresh tag clone now refuses.
    git(study.work, "push", "--quiet", "origin", foul_runner.PROSPECTIVE_RECORD_REF)
    with pytest.raises(foul_runner.RunnerRefusal, match=r"already has a scoring receipt in the ledger \(origin "
                                                        r"refs/foul-runner/prospective"):
        foul_runner.check_ledger("2026-27", remote=True, prospective=True)
    assert foul_freeze.remote_ref_blob(foul_runner.PROSPECTIVE_RECORD_REF, "no/such/file")[0] == record
    with pytest.raises(foul_freeze.FreezeError, match="not a runner record ref"):
        foul_freeze.remote_ref_blob("refs/heads/main", foul_runner.LEDGER_RELPATH)
    # Step 2: append the records to main in a main checkout, then push.
    main = tmp_path / "main"
    git(tmp_path, "clone", "--quiet", str(study.origin), str(main))
    _use_checkout(monkeypatch, main)
    with pytest.raises(foul_runner.RunnerRefusal, match="fetch it first"):
        foul_runner.publish_prospective()
    ref = foul_runner.PROSPECTIVE_RECORD_REF
    git(main, "fetch", "--quiet", "origin", f"{ref}:{ref}")
    published = foul_runner.publish_prospective()
    assert published["record_commit"] == record
    assert [e["event"] for e in published["entries_added"]] == ["scoring_started", "scoring_completed"]
    entries = json.loads((main / foul_runner.LEDGER_RELPATH).read_text())["entries"]
    assert entries[:4] == json.loads(main_ledger)["entries"] and len(entries) == 6
    assert git(main, "status", "--porcelain") == ""
    assert git(main, "show", "--name-only", "--format=", "HEAD").split() == sorted(
        [foul_runner.LEDGER_RELPATH, foul_runner._marker_rel("2026-27")])
    with pytest.raises(foul_runner.RunnerRefusal, match="already published"):
        foul_runner.publish_prospective()
    git(main, "push", "--quiet", "origin", "HEAD:main")
    git(main, "push", "--quiet", "origin", f":{ref}")  # even without the ref, origin/main now refuses
    for name, copy in (("fresh2", True), ("fresh3", False)):
        _use_checkout(monkeypatch, _tag_clone(study, tmp_path, name, ledger_from_main=copy))
        with pytest.raises(foul_runner.RunnerRefusal, match="2026-27 already has a scoring receipt"):
            foul_runner.check_ledger("2026-27", remote=True, prospective=True)


def test_publish_prospective_appends_only_a_2026_27_scoring(study, tmp_path, monkeypatch):
    """The publish step refuses anything but an append of one 2026-27 scoring to the ledger the run started from."""
    study.freeze()
    path = foul_runner.ledger_path()
    path.parent.mkdir(parents=True)
    path.write_text(_test_season_ledger())
    study.commit_all("test seasons scored")
    study.push()
    tag = git(study.work, "rev-parse", "HEAD~1").strip()
    git(study.work, "checkout", "--quiet", "--detach")
    with pytest.raises(foul_runner.RunnerRefusal, match="HEAD is detached"):
        _record_prospective() and foul_runner.publish_prospective()
    git(study.work, "checkout", "--quiet", "main")
    foul_runner._attempt_marker("2026-27").unlink()
    ref = foul_runner.PROSPECTIVE_RECORD_REF

    def refused(match):
        with pytest.raises(foul_runner.RunnerRefusal, match=match):
            foul_runner.publish_prospective()
        assert not foul_runner._attempt_marker("2026-27").exists()
        assert git(study.work, "status", "--porcelain", "--", foul_runner.LEDGER_RELPATH) == ""

    # main's ledger gained an entry the ref lacks: not an append
    path.write_text(_ledger_bytes([*json.loads(_test_season_ledger())["entries"],
                                   {"event": "decision_recorded", "season": None}]))
    study.commit_all("decision")
    refused("not the ledger the prospective run started from")
    git(study.work, "reset", "--quiet", "--hard", "HEAD~1")
    # the ref adds an entry of another season
    git(study.work, "update-ref", "-d", ref)
    path.write_text(_ledger_bytes([*json.loads(_test_season_ledger())["entries"], _entry("scoring_started", "2024-25"),
                                   _entry("scoring_started", "2026-27")]))
    marker = foul_runner._attempt_marker("2026-27")
    marker.write_text("{}\n")
    foul_runner.record_paths([foul_runner.LEDGER_RELPATH, foul_runner._marker_rel("2026-27")], "bad", ref)
    git(study.work, "checkout", "--quiet", "--", foul_runner.LEDGER_RELPATH)
    marker.unlink()
    refused("must add only one 2026-27 scoring")
    # made under another freeze than the test seasons
    git(study.work, "update-ref", "-d", ref)
    pinned = [_entry(e, s, manifest_sha256="m" * 64, tag_commit=tag) for e, s in (
        ("scoring_started", "2024-25"), ("scoring_completed", "2024-25"))]
    path.write_text(_ledger_bytes(pinned))
    study.commit_all("pinned")
    path.write_text(_ledger_bytes([*pinned, _entry("scoring_started", "2026-27", manifest_sha256="n" * 64,
                                                   tag_commit=tag)]))
    marker.write_text("{}\n")
    foul_runner.record_paths([foul_runner.LEDGER_RELPATH, foul_runner._marker_rel("2026-27")], "other", ref)
    git(study.work, "checkout", "--quiet", "--", foul_runner.LEDGER_RELPATH)
    marker.unlink()
    refused("not made under the freeze of the test seasons")


def test_an_incomplete_prospective_build_is_refused_before_the_marker(study, monkeypatch):
    """ENG-2: verify_stage2 hashes the manifests only; a listed table file that is missing (a partial copy of the
    build) or a symlink refuses the run before the attempt marker or any record."""
    study.freeze()
    world = write_prospective(study.work)
    _phase3_test_double(monkeypatch)
    checked = foul_prospective_verify(study.work, world.build)
    assert foul_runner.build_file_problems(world.build, checked["manifests"]) == []
    lineups = world.build / "features" / "locked" / "lineups" / "2026-27.pkl"
    moved = lineups.with_name("moved.bin")  # never opened: only moved
    lineups.rename(moved)
    problems = foul_runner.build_file_problems(world.build, checked["manifests"])
    assert problems == ["features/locked/lineups/2026-27.pkl (listed in features/locked/lineups/manifest.json) is "
                        "missing or not a regular file"]
    with pytest.raises(foul_runner.RunnerRefusal, match="prospective build is incomplete"):
        foul_runner.score_prospective(study.manifest, study.out("2026-27"), world.build, world.metadata)
    lineups.symlink_to(moved)
    with pytest.raises(foul_runner.RunnerRefusal, match="prospective build is incomplete"):
        foul_runner.score_prospective(study.manifest, study.out("2026-27"), world.build, world.metadata)
    lineups.unlink()
    targets = world.build / "state" / "targets" / "2026-27.pkl"
    moved.rename(lineups)
    targets.rename(targets.with_name("gone.bin"))
    assert foul_runner.build_file_problems(world.build, checked["manifests"]) == [
        "state/targets/2026-27.pkl (listed in state/targets/manifest.json) is missing or not a regular file"]
    assert not foul_runner._attempt_marker("2026-27").exists() and not foul_runner.ledger_path().exists()
    assert not study.out("2026-27").exists()
    assert "2026-27" not in git(study.work, "for-each-ref")


def foul_prospective_verify(root, build):
    from whistle_research import foul_prospective

    return foul_prospective.verify_stage2(root, build)
