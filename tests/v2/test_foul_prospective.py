"""Prospective registry and registry-driven build path (`foul-prospective-v1`, amendment foul-predictor-v1.1).

Synthetic registries and archives only (no network). Outcome-lock phase 3 against local bare repositories is
tested in ``test_foul_lock.py``.
"""
from collections import Counter
import csv
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil

import pandas as pd
import pytest

from whistle_research import (
    foul_archives, foul_cohort, foul_features, foul_guard, foul_lock, foul_metadata, foul_prospective as fp,
    foul_sequences, foul_spec, foul_stage1, foul_stage2, foul_state,
)

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "1" * 40
REGULAR, PLAYOFFS = sorted(fp.EXPECTED_ARCHIVES, key=lambda n: fp.EXPECTED_ARCHIVES[n] != "regular_season")
FAKE_STAGE1 = {"parser_version": "canonical_candidate_v8", **{k: "0" * 64 for k in fp.STAGE1_HASH_KEYS},
               "builder_sha256": {m: "1" * 64 for m in fp.BUILDER_MODULES}}
HOME, AWAY = 100, 200
CUP = {"date": "2026-12-15", "teams": [HOME, AWAY]}
CUP_SOURCE = "synthetic registry (tests)"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_registry(root, *, complete=True, stage1=None, regular=(1000, "a" * 64), playoffs=(500, "b" * 64),
                   commit=COMMIT, cup_final=CUP, cup_final_source=CUP_SOURCE):
    """A synthetic registry under ``root`` (draft, or complete with a receipt); returns ``read_registry``."""
    archives = [{"file": REGULAR, "commit": commit, "bytes": regular[0], "sha256": regular[1]},
                {"file": PLAYOFFS, "commit": commit, "bytes": playoffs[0], "sha256": playoffs[1]}]
    info = fp.declare(root, archives, cup_final=cup_final, cup_final_source=cup_final_source)
    if complete:
        info = fp.record_stage1(root, stage1 or FAKE_STAGE1)
    return info


def _dir(root):
    return root / fp.REGISTRY_DIR


def _edit_json(path, change):
    value = json.loads(path.read_text())
    change(value)
    path.write_text(json.dumps(value))


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True))


def synthetic_build(root, out, frame) -> dict:
    """A minimal prospective Stage 2 build of ``frame`` (2026-27 key rows) that ``verify_stage2`` accepts for the
    complete registry under ``root``: tables through foul_lock, receipts chained to the registry, the build record."""
    info = fp.read_registry(root, require_stage1=True)
    s1 = info["stage1"]
    here = Path(fp.__file__).parent

    def modules(*names):
        return {n: _sha((here / f"{n}.py").read_bytes()) for n in names}

    def sha(path):
        return _sha(path.read_bytes())
    state, sequences, features = (out / name for name in fp.STAGE2_DIRS)
    pad = {"pad_per_row": 4096}
    foul_lock.write_locked_frame(frame, state, "state", **pad)
    foul_lock.write_targets(frame, state, **pad)
    foul_lock.write_locked_arrays(sequences, foul_sequences.EVENTS_TABLE, {"part": (fp.SEASON, b"\0" * 64, 1)}, **pad)
    for table in (foul_features.FEATURE_TABLE, foul_features.LINEUP_TABLE):
        foul_lock.write_locked_frame(frame, features, table, **pad)
    foul_lock.write_targets(frame, features, **pad)
    common = {"ledger_file_sha256": s1["ledger_sha256"], "rows_selected_file_sha256": s1["selected_rows_file_sha256"],
              "metadata_sha256": s1["metadata_sha256"], "cohort_receipt_sha256": s1["cohort_receipt_sha256"],
              "archives": {n: {"sha256": r["sha256"], "bytes": r["bytes"]} for n, r in info["archives"].items()}}
    _write_json(state / "receipt.json", {
        "ok": True, "module_sha256": modules("foul_state", "foul_lock"),
        "inputs": {**common, "team_foul_states_file_sha256": s1["team_foul_states_file_sha256"]},
        "outputs": {rel: sha(state / rel) for rel in ("locked/state/manifest.json", "targets/manifest.json")}})
    _write_json(sequences / "receipt.json", {
        "ok": True, "module_sha256": modules("foul_sequences"), "inputs": common,
        "events_manifest_sha256": foul_lock.locked_manifest_sha256(sequences, foul_sequences.EVENTS_TABLE)})
    _write_json(features / "receipt.json", {
        "ok": True, "module_sha256": modules("foul_features"),
        "inputs": {"state_dir_files_sha256": {"receipt.json": sha(state / "receipt.json")},
                   "metadata_sha256": s1["metadata_sha256"], "pbp_officials_sha256": s1["pbp_officials_sha256"]},
        "features_manifest_sha256": foul_lock.locked_manifest_sha256(features, foul_features.FEATURE_TABLE),
        "lineups_manifest_sha256": foul_lock.locked_manifest_sha256(features, foul_features.LINEUP_TABLE),
        "targets_manifest_sha256": sha(features / "targets" / "manifest.json")})
    return fp._write_build_record(info, out, {k: s1[k] for k in fp.STAGE1_PROVENANCE_KEYS}, [fp.SEASON])


# --- the registry reader -----------------------------------------------------------------------------

def test_absent_registry_means_no_prospective_season(tmp_path):
    assert fp.read_registry(tmp_path) is None and fp.archive_entries(tmp_path) == {}
    assert not any(e["season"] == fp.SEASON for e in foul_archives.ARCHIVES.values())
    with pytest.raises(fp.ProspectiveError, match="no prospective registry"):
        fp.stage1_archive_names(tmp_path)
    with pytest.raises(fp.ProspectiveError, match="no prospective registry"):
        with fp.registry_overlay(tmp_path):
            pass


def test_draft_then_complete_registry(tmp_path):
    draft = write_registry(tmp_path, complete=False)
    assert draft["complete"] is False and draft["receipt_sha256"] is None and draft["stage1"] is None
    assert sorted(draft["archives"]) == sorted(fp.EXPECTED_ARCHIVES) and draft["cup_final"] == ("2026-12-15", 100, 200)
    assert draft["files"] == [f"{fp.REGISTRY_DIR}/registry.json", f"{fp.REGISTRY_DIR}/source_manifest.json"]
    with pytest.raises(fp.ProspectiveError, match="draft"):
        fp.read_registry(tmp_path, require_stage1=True)
    entries = fp.archive_entries(tmp_path)
    assert entries[REGULAR] == {"file": REGULAR, "season": "2026-27", "game_type": "regular_season",
                                "manifest": Path(fp.REGISTRY_DIR) / "source_manifest.json",
                                "cache": Path(fp.REGISTRY_DIR) / "cache"}
    names = fp.stage1_archive_names(tmp_path)
    assert names[-2:] == [PLAYOFFS, REGULAR] and set(names) == set(foul_archives.ARCHIVES) | set(entries)
    complete = fp.record_stage1(tmp_path, FAKE_STAGE1)
    assert complete["complete"] and complete["stage1"] == FAKE_STAGE1
    receipt = json.loads((_dir(tmp_path) / "receipt.json").read_text())
    assert receipt == {"schema": fp.RECEIPT_SCHEMA, "season": "2026-27",
                       "registry_sha256": _sha((_dir(tmp_path) / "registry.json").read_bytes())}
    manifest = json.loads((_dir(tmp_path) / "source_manifest.json").read_text())
    assert [e["file"] for e in manifest] == sorted(fp.EXPECTED_ARCHIVES)
    assert manifest[0]["url"] == foul_archives.archive_url(manifest[0]["file"], COMMIT)
    assert fp.read_registry(tmp_path, require_stage1=True) == complete
    with pytest.raises(fp.ProspectiveError, match="draft registry"):
        fp.record_stage1(tmp_path, FAKE_STAGE1)              # never twice
    with pytest.raises(fp.ProspectiveError, match="already holds"):
        write_registry(tmp_path)


@pytest.mark.parametrize("tamper,match", [
    (lambda d: (d / "registry.json").write_bytes((d / "registry.json").read_bytes() + b"\n"), "differs from the sha256"),
    (lambda d: (d / "source_manifest.json").write_bytes((d / "source_manifest.json").read_bytes() + b" "),
     "differs from the sha256"),
    (lambda d: (d / "receipt.json").unlink(), "receipt.json is missing"),
    (lambda d: (d / "registry.json").unlink(), "without both"),
    (lambda d: _edit_json(d / "receipt.json", lambda r: r.__setitem__("extra", 1)), "exactly"),
    (lambda d: (d / "receipt.json").write_text('{"schema": 1, "schema": 2}'), "repeats a key"),
    (lambda d: (d / "receipt.json").write_text('{"schema": NaN}'), "not JSON"),
])
def test_complete_registry_fails_closed(tmp_path, tamper, match):
    write_registry(tmp_path)
    tamper(_dir(tmp_path))
    with pytest.raises(fp.ProspectiveError, match=match):
        fp.read_registry(tmp_path, require_stage1=True)
    with pytest.raises(fp.ProspectiveError):
        fp.archive_entries(tmp_path)                        # builders get nothing from a broken registry


@pytest.mark.parametrize("change,match", [
    (lambda r: r["archives"].pop(), "exactly"),                                    # an incomplete season
    (lambda r: r["archives"][0].__setitem__("file", "cdnnba_2025.tar.xz"), "not one of"),
    (lambda r: r["archives"][1].__setitem__("file", r["archives"][0]["file"]), "listed twice"),
    (lambda r: r["archives"][0].__setitem__("game_type", "playoffs"), "must be 2026-27"),
    (lambda r: r["archives"][0].__setitem__("season", "2025-26"), "must be 2026-27"),
    (lambda r: r["archives"][0].__setitem__("upstream", "someone/else"), "must come from"),
    (lambda r: r["archives"][0].__setitem__("url", "https://example.invalid/x.tar.xz"), "pinned-commit url"),
    (lambda r: r["archives"][0].__setitem__("commit", "ABC"), "40-character"),
    (lambda r: r["archives"][0].__setitem__("bytes", 0), "positive integer"),
    (lambda r: r["archives"][0].__setitem__("bytes", True), "positive integer"),
    (lambda r: r["archives"][0].__setitem__("sha256", "A" * 64), "lowercase hex"),
    (lambda r: r["archives"][0].__setitem__("path", "../../etc"), "exactly"),
    (lambda r: r.__setitem__("season", "2025-26"), "is not a 2026-27"),
    (lambda r: r.__setitem__("schema", "other"), "is not a 2026-27"),
    (lambda r: r.__setitem__("stage1", {"parser_version": "x"}), "exactly"),
    (lambda r: r["stage1"].__setitem__("ledger_sha256", "z" * 64), "lowercase hex"),
    (lambda r: r.pop("stage1"), "exactly"),
    (lambda r: r.pop("cup_final"), "exactly"),
    (lambda r: r.__setitem__("cup_final_source", " "), "cup_final_source"),
    (lambda r: r.__setitem__("cup_final", {"date": "2026-02-30", "teams": [1, 2]}), "date"),
    (lambda r: r.__setitem__("cup_final", {"date": "2027-12-15", "teams": [1, 2]}), "date"),
    (lambda r: r.__setitem__("cup_final", {"date": "2026-12-15", "teams": [1, 1]}), "teams"),
    (lambda r: r.__setitem__("cup_final", {"date": "2026-12-15", "teams": [True, 2]}), "teams"),
    (lambda r: r.__setitem__("cup_final", {"date": "2026-12-15", "teams": [1, 2], "x": 1}), "exactly"),
])
def test_registry_schema_is_exact(tmp_path, change, match):
    write_registry(tmp_path)
    path = _dir(tmp_path) / "registry.json"
    _edit_json(path, change)
    receipt = _dir(tmp_path) / "receipt.json"         # keep the receipt consistent: only the schema is wrong
    _edit_json(receipt, lambda r: r.__setitem__("registry_sha256", _sha(path.read_bytes())))
    with pytest.raises(fp.ProspectiveError, match=match):
        fp.read_registry(tmp_path)


def test_a_season_without_a_cup_final_needs_a_reason(tmp_path):
    info = write_registry(tmp_path, cup_final=None, cup_final_source="no Cup final was played (source: ...)")
    assert info["cup_final"] is None
    with pytest.raises(fp.ProspectiveError, match="cup_final_source"):
        write_registry(tmp_path / "other", cup_final=None, cup_final_source="")


def test_draft_states_and_regular_files(tmp_path):
    write_registry(tmp_path, complete=False)
    directory = _dir(tmp_path)
    (directory / "receipt.json").write_text("{}")
    with pytest.raises(fp.ProspectiveError, match="records no Stage 1"):
        fp.read_registry(tmp_path)
    (directory / "receipt.json").unlink()
    _edit_json(directory / "registry.json", lambda r: r.__setitem__("stage1", FAKE_STAGE1))
    with pytest.raises(fp.ProspectiveError, match="receipt.json is missing"):
        fp.read_registry(tmp_path)
    other = tmp_path / "other"
    write_registry(other, complete=False)
    link_root = tmp_path / "linked"
    (link_root / fp.REGISTRY_DIR).mkdir(parents=True)
    for name in ("registry.json", "source_manifest.json"):
        os.symlink(_dir(other) / name, link_root / fp.REGISTRY_DIR / name)
    with pytest.raises(fp.ProspectiveError, match="not a regular file"):
        fp.read_registry(link_root)


def test_manifest_must_list_exactly_the_registry_archives(tmp_path):
    write_registry(tmp_path, complete=False)
    directory = _dir(tmp_path)
    manifest = json.loads((directory / "source_manifest.json").read_text())
    manifest[0]["sha256"] = "c" * 64
    data = json.dumps(manifest).encode()
    (directory / "source_manifest.json").write_bytes(data)
    _edit_json(directory / "registry.json", lambda r: r.__setitem__("source_manifest_sha256", _sha(data)))
    with pytest.raises(fp.ProspectiveError, match="differs from the registry"):
        fp.read_registry(tmp_path)


def test_declare_refuses_bound_or_unknown_archives(tmp_path):
    with pytest.raises(fp.ProspectiveError):
        fp.declare(tmp_path, [{"file": "cdnnba_2024.tar.xz", "commit": COMMIT, "bytes": 1, "sha256": "a" * 64}],
                   cup_final=CUP, cup_final_source=CUP_SOURCE)
    with pytest.raises(fp.ProspectiveError):
        fp.declare(tmp_path, [{"file": REGULAR, "commit": COMMIT, "bytes": 1, "sha256": "a" * 64}],
                   cup_final=CUP, cup_final_source=CUP_SOURCE)
    assert fp.read_registry(tmp_path) is None


def test_the_archive_cache_is_gitignored_and_never_committed(tmp_path):
    """Review F2: the 2026-27 archives sit in the registry directory's cache/, which the root .gitignore ignores."""
    line = foul_spec.PROSPECTIVE_CACHE_IGNORE
    assert line in (ROOT / ".gitignore").read_text().splitlines()
    shutil.copy(ROOT / ".gitignore", tmp_path / ".gitignore")
    git = shutil.which("git")
    assert git
    import subprocess

    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull}                      # the repository's .gitignore alone decides
    subprocess.run([git, "init", "--quiet", str(tmp_path)], check=True, env=env)

    def ignored(rel):
        return subprocess.run([git, "-C", str(tmp_path), "check-ignore", "--no-index", "-q", rel],
                              env=env).returncode == 0
    assert ignored(f"{fp.REGISTRY_DIR}/{fp.CACHE_DIR}/{REGULAR}")
    assert not any(ignored(rel) for rel in fp.registry_paths().values())


def test_spec_declares_the_registry_and_the_amendment():
    assert (fp.SEASON, fp.REGISTRY_DIR) == (foul_spec.PROSPECTIVE_SEASON, foul_spec.PROSPECTIVE_DIR)
    assert (foul_lock.PROSPECTIVE_SEASON, foul_lock.PROSPECTIVE_DIR) == (fp.SEASON, fp.REGISTRY_DIR)
    assert "foul_prospective" in foul_spec.FEATURE_MODULES and foul_spec.SPEC_VERSION == "foul-predictor-v1.1"
    amendments = foul_spec.amendment_rule()["amendments"]
    assert [a["version"] for a in amendments] == ["foul-predictor-v1.1"] and amendments[0]["date"] == "2026-12-11"
    protocol = foul_spec.prospective_protocol()
    assert protocol["registry"]["files"] == ["registry.json", "source_manifest.json", "receipt.json"]
    assert foul_spec.PROSPECTIVE_CACHE_IGNORE in protocol["registry"]["cache"]
    for name in ("read_registry", "verify_stage2", "study_seasons", "lock_state()['phase3']['lifted']",
                 "phase3_record", "prospective_output_problems"):
        assert name in protocol["runner"]
    assert "never foul_lock.SEASONS" in protocol["runner"]
    # One rule for the checkout (review compliance F3): the protocol states the exception phase 3 implements.
    assert "phase3_record" in protocol["code"] and foul_spec.RESULTS_ATTEMPTS in protocol["code"]
    assert "phase3_record" in foul_spec.lock_phases()["phase_3"]["implementation"]
    assert "_phase3" in foul_spec.lock_phases()["phase_3"]["implementation"]
    text = (foul_spec.ROOT / foul_spec.SPEC_DOC).read_text(encoding="utf-8")
    assert "### foul-predictor-v1.1 (2026-12-11)" in text and "\nNone.\n" not in text.split("## Amendment log")[1]
    # v1.1 recheck: the declarations name what the code does (no home/away split; .DS_Store may be ignored;
    # the bound cohort and feature reproduction gates; the Cup-final source).
    for declared in (protocol["build_path"], text, foul_lock.__doc__):
        assert "41 at home" not in declared and "41 home" not in declared
    assert ".DS_Store" in foul_spec.lock_phases()["phase_3"]["implementation"] and ".DS_Store" in foul_lock.__doc__
    for name in ("cohort_selected_subset_sha256", "bound_features_problems", "no home/away split"):
        assert name in protocol["build_path"]
    assert "CUP_FINALS_SOURCE" in protocol["registry"]["overlay"]
    supersedes = text.split("**Supersedes.**")[1].split("\n")[0]
    assert "Section 11's phase-3 bullet said the phase-3 code is a pre-freeze requirement" in supersedes
    assert "the bytes of every Stage 1 and Stage 2 builder" not in text


def test_spec_declares_the_stage2_copy_rule_and_fails_closed_on_a_mismatch(monkeypatch):
    """v1.1 addition of 2026-12-12: the amendment, the declaration and the consistency check of foul_guard's refusal
    of Stage 2 copies outside the bound runs."""
    addition = foul_spec.amendment_rule()["amendments"][0]["additions"][0]
    assert addition["date"] == "2026-12-12" and "output/foul-study/stage4dev" in addition["reason"]
    assert any("Stage2CopyAccess" in change for change in addition["changes"])
    rule = foul_spec._stage2_copy_rule()
    assert rule["allowed_files"] == [f"{foul_spec.STAGE2_RUN_DIR}/{run}.console.log"
                                     for run in foul_guard.CURRENT_STAGE2_RUNS]
    assert foul_spec.STAGE2_DIR in rule["allowed_dirs"] and foul_spec.STAGE1_DIR in rule["allowed_dirs"]
    assert set(rule["names"]) >= {"index*.npz*", "lineups*.pkl*", "crowd_report*.json*", "alignment*.json*"}
    assert rule["allowed_layouts"][foul_spec.STAGE1_DIR] == "source"
    assert rule["prospective_receipts"] == ["foul_prospective.py:verify_stage2", "foul_sequences.py:load_index"]
    review = foul_spec.amendment_rule()["amendments"][0]["additions"][1]
    assert review["date"] == "2026-12-12" and "location" in " ".join(review["changes"])
    text = (foul_spec.ROOT / foul_spec.SPEC_DOC).read_text(encoding="utf-8")
    log = text.split("## Amendment log")[1]
    assert "2026-12-12" in log and "output/foul-study/stage4dev" in log and "Stage2CopyAccess" in log
    decisions = (foul_spec.ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    assert "2026-12-12" in decisions and "Stage2CopyAccess" in decisions
    guard, prospective = foul_guard, fp
    foul_spec._check_stage2_copy_rule(guard, prospective)
    for name, value in (("STAGE2_ALLOWED_DIRS", (*guard.STAGE2_ALLOWED_DIRS, "output/foul-study/stage2/features_v4")),
                        ("STAGE2_ALLOWED_FILES", guard.STAGE2_ALLOWED_FILES[:-1]),
                        ("STAGE2_REPORT_DIR", "research/elsewhere"),
                        ("PROSPECTIVE_STAGE2_DIRS", ("state", "features")),
                        ("PROSPECTIVE_BUILD_SCHEMA", "other"),
                        ("STAGE2_BUILDERS", (*guard.STAGE2_BUILDERS, ("foul_lock.py", "load_targets"))),
                        ("STAGE2_BUILDERS", (*guard.STAGE2_BUILDERS, ("foul_state.py", "absent"))),
                        ("STAGE2_ALLOWED_LAYOUTS", {**guard.STAGE2_ALLOWED_LAYOUTS, foul_spec.STAGE1_DIR: "run"}),
                        ("PROSPECTIVE_RECEIPT_READERS", (*guard.PROSPECTIVE_RECEIPT_READERS,
                                                         ("foul_lock.py", "load_targets")))):
        with monkeypatch.context() as patch:
            patch.setattr(guard, name, value)
            with pytest.raises(foul_spec.SpecError):
                foul_spec._check_stage2_copy_rule(guard, prospective)
    with monkeypatch.context() as patch:   # the build record must carry its location
        patch.setattr(prospective, "BUILD_KEYS", tuple(k for k in prospective.BUILD_KEYS if k != "location"))
        with pytest.raises(foul_spec.SpecError):
            foul_spec._check_stage2_copy_rule(guard, prospective)


def test_2026_27_is_protected_before_phase_3_in_the_guard_and_the_report():
    """Review lock F5: the guard's phase-1/2 sets and the Stage 2 report's coarsening cover 2026-27."""
    for phase in (1, 2):
        assert fp.SEASON in foul_guard.protected_seasons(phase)
        with pytest.raises(foul_guard.ProtectedOutcomeSummary):
            foul_guard.assert_no_protected_summary(None, [fp.SEASON], phase=phase)
    assert fp.SEASON in foul_stage2.PROTECTED_AUDIT_SEASONS


# --- the bound Stage 1 is untouched (review compliance F1) --------------------------------------------

def test_bound_stage1_cohort_still_passes_the_parser_check():
    """The amendment changes no byte that the bound Stage 1 receipt records for the cohort, so the frozen Stage 2
    builders (foul_state.verify_cohort, foul_sequences.load_cohort) still accept the bound cohort."""
    receipt = json.loads((ROOT / foul_archives.STUDY_SOURCE_DIR / "stage1_receipt.json").read_text())
    here = Path(foul_cohort.__file__).parent
    recorded = {m: receipt["module_sha256"][m] for m in foul_cohort.MODULES}
    assert {m: _sha((here / f"{m}.py").read_bytes()) for m in foul_cohort.MODULES} == recorded
    for name in ("foul_metadata", "foul_archives", "foul_cohort", "foul_parser", "foul_stage1"):
        assert _sha((here / f"{name}.py").read_bytes()) == receipt["module_sha256"][name], name
    cohort_like = {"parser_version": receipt["parser_version"], "schema_version": foul_cohort.COHORT_VERSION,
                   "parser": receipt["parser"], "module_sha256": recorded,
                   "parser_sha256": receipt["parser"]["module_sha256"]}
    assert foul_stage1.check_cohort_parser(cohort_like) == receipt["parser_version"]
    bound = ROOT / "output" / "foul-study" / "stage1" / "cohort_v8_r2" / "receipt.json"   # gitignored, if present
    if bound.is_file():
        data = bound.read_bytes()
        assert _sha(data) == receipt["inputs"]["cohort_receipt_sha256"]
        assert foul_stage1.check_cohort_parser(json.loads(data)) == receipt["parser_version"]


# --- the overlay ------------------------------------------------------------------------------------

def _overlay_targets():
    pools = {name: importlib.import_module(f"whistle_research.{name}").ProcessPoolExecutor for name in fp.POOL_MODULES}
    return (foul_archives.ARCHIVES, pools, foul_features.CUP_FINALS, foul_features.check_cup_finals,
            foul_features.schedule_features)


def test_registry_overlay_is_scoped_restored_and_not_nested(tmp_path):
    write_registry(tmp_path, complete=False)
    before = _overlay_targets()
    with fp.registry_overlay(tmp_path) as info:
        assert info["complete"] is False
        assert set(foul_archives.ARCHIVES) == set(before[0]) | set(fp.EXPECTED_ARCHIVES)
        assert foul_archives.ARCHIVES[REGULAR]["season"] == fp.SEASON and list(foul_archives.ARCHIVES)[-1] == REGULAR
        pools = _overlay_targets()[1]
        assert all(pools[name] is not before[1][name] for name in fp.POOL_MODULES)
        assert ("2026-12-15", HOME, AWAY) in foul_features.CUP_FINALS
        assert set(before[2]) < set(foul_features.CUP_FINALS)
        assert fp.SEASON not in foul_lock.SEASONS and fp.SEASON not in foul_lock.study_seasons()
        with pytest.raises(fp.ProspectiveError, match="already active"):
            with fp.registry_overlay(tmp_path):
                pass
    after = _overlay_targets()
    assert after[0] is before[0] and after[1] == before[1] and after[2:] == before[2:]
    with pytest.raises(RuntimeError):
        with fp.registry_overlay(tmp_path):
            raise RuntimeError("a failing build")
    assert _overlay_targets()[0] is before[0] and _overlay_targets()[1] == before[1]
    with pytest.raises(fp.ProspectiveError, match="draft"):
        with fp.registry_overlay(tmp_path, require_stage1=True):
            pass


# --- the frozen builders take 2026-27 archives from the registry, inside the overlay only --------------

DEV_ARCHIVE = "cdnnba_2020.tar.xz"
DEV_GID, NEW_GID, NEW_GID2, PO_GID = "0022000001", "0022600001", "0022600002", "0042600101"
TRICODES = {HOME: "HOM", AWAY: "AWY"}


def _game(day, *, mirrored=False):
    """``test_foul_state.synthetic_game`` stamped on ``day`` (metadata date) with tricodes; ``mirrored`` swaps the
    two teams, so the other team is at home (its scoring events then increment scoreHome)."""
    from test_foul_state import synthetic_game

    swap = {HOME: AWAY, AWAY: HOME} if mirrored else {}
    out = []
    for action in synthetic_game():
        action = dict(action)
        for key in ("teamId", "possession"):
            if action.get(key) in swap:
                action[key] = swap[action[key]]
        if action.get("teamId") in TRICODES:
            action["teamTricode"] = TRICODES[action["teamId"]]
        action["timeActual"] = f"{day}T23:30:00Z"
        out.append(action)
    return out


@pytest.fixture
def stage1_world(tmp_path):
    """A development game in a bound archive and 2026-27 games in the registry's cache; hand-written metadata."""
    from test_foul_state import _write_archive

    dev = foul_archives.ARCHIVES[DEV_ARCHIVE]
    (tmp_path / dev["cache"]).mkdir(parents=True)
    dev_bytes = _write_archive(tmp_path / dev["cache"] / DEV_ARCHIVE, [(DEV_GID, _game("2020-12-22"))])
    (tmp_path / dev["manifest"]).write_text(json.dumps(
        [{"file": DEV_ARCHIVE, "bytes": len(dev_bytes), "sha256": _sha(dev_bytes)}]))
    cache = _dir(tmp_path) / "cache"
    cache.mkdir(parents=True)
    new_bytes = _write_archive(cache / REGULAR, [(NEW_GID, _game("2026-10-27")),
                                                 (NEW_GID2, _game("2026-11-03", mirrored=True))])
    po_bytes = _write_archive(cache / PLAYOFFS, [(PO_GID, _game("2027-04-20"))])
    metadata = tmp_path / "games.csv"
    with metadata.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(foul_metadata.COLUMNS), lineterminator="\n")
        writer.writeheader()
        for gid, season, date, archive, data, home, away in (
                (DEV_GID, "2020-21", "2020-12-22", DEV_ARCHIVE, dev_bytes, HOME, AWAY),
                (NEW_GID, "2026-27", "2026-10-27", REGULAR, new_bytes, HOME, AWAY),
                (NEW_GID2, "2026-27", "2026-11-03", REGULAR, new_bytes, AWAY, HOME),
                (PO_GID, "2026-27", "2027-04-20", PLAYOFFS, po_bytes, HOME, AWAY)):
            playoff = archive == PLAYOFFS
            writer.writerow({"game_id": gid, "season": season, "game_type": "playoffs" if playoff else "regular_season",
                             "postseason": int(playoff), "date": date, "home_team_id": home, "away_team_id": away,
                             "home_tricode": TRICODES[home], "away_tricode": TRICODES[away], "crew": "1|2|3",
                             "crew_known": 1, "crew_source": "assignments", "crew_assignments": "1|2|3",
                             "archive": archive, "archive_sha256": _sha(data)})
    return {"root": tmp_path, "metadata": metadata, "new": new_bytes, "po": po_bytes, "dev": dev_bytes}


def test_frozen_builders_know_2026_27_only_inside_the_overlay(stage1_world, monkeypatch):
    root, metadata, new, po = (stage1_world[k] for k in ("root", "metadata", "new", "po"))
    monkeypatch.setattr(foul_lock, "REPO_ROOT", root)
    # No registry: the 2026-27 archive is undeclared everywhere.
    with pytest.raises(foul_cohort.CohortError, match="unknown archive in metadata"):
        foul_cohort.run(metadata, root / "refused", root, workers=1)
    with pytest.raises(ValueError, match="undeclared archives"):
        foul_metadata.build(root, root / "meta_refused", [REGULAR], workers=1)
    # A registry alone changes nothing in the frozen builders: only an overlay gives them its archives.
    write_registry(root, complete=False, regular=(len(new), _sha(new)), playoffs=(len(po), _sha(po)))
    with pytest.raises(foul_cohort.CohortError, match="unknown archive"):
        foul_cohort.verify_archive(REGULAR, root)
    with fp.registry_overlay(root):
        assert foul_cohort.verify_archive(REGULAR, root)["sha256"] == _sha(new)
        receipt = foul_cohort.run(metadata, root / "cohort", root, workers=1)   # spawned pool workers
    assert receipt["ok"], receipt["failures"]
    assert receipt["archives"][REGULAR]["season"] == "2026-27"
    assert {(c["season"], c["game_type"]) for c in receipt["counts"] if c["included"]} == {
        ("2020-21", "regular_season"), ("2026-27", "regular_season"), ("2026-27", "playoffs")}
    assert foul_stage1.check_cohort_parser(receipt) == receipt["parser_version"]   # built by the bound bytes
    # Stage 2 needs the complete registry: with a draft, foul_lock refuses to store 2026-27.
    with fp.registry_overlay(root), pytest.raises(foul_lock.TargetsError, match="unknown or no seasons"):
        foul_state.run(root / "cohort", metadata, root / "state_refused", root, workers=1)
    fp.record_stage1(root, FAKE_STAGE1)
    with pytest.raises(foul_cohort.CohortError, match="unknown archive"):        # outside the overlay: refused
        foul_state.run(root / "cohort", metadata, root / "state_outside", root, workers=1)
    with fp.registry_overlay(root, require_stage1=True):
        state = foul_state.run(root / "cohort", metadata, root / "state", root, workers=1)
    assert state["ok"], state["failures"]
    assert sorted(state["targets"]) == ["2020-21", "2026-27"]
    assert sorted(p.name for p in (root / "state" / "locked" / "state").iterdir()) == [
        "2020-21.pkl", "2026-27.pkl", "manifest.json"]
    # The 2026-27 targets stay locked (phase 3: no origin, no freeze tag) while 2020-21 is readable.
    with pytest.raises(foul_lock.OutcomeLocked, match="phase 3"):
        foul_lock.load_targets(root / "state", ["2026-27"], purpose="must refuse")
    assert len(foul_lock.load_targets(root / "state", ["2020-21"], purpose="development")) > 0
    # Removing the registry makes 2026-27 unknown again: even the stored manifest is refused.
    for name in ("receipt.json", "registry.json", "source_manifest.json"):
        (_dir(root) / name).unlink()
    with pytest.raises(foul_lock.TargetsError, match="not <season>"):
        foul_lock.locked_manifest(root / "state", "state")
    with pytest.raises(foul_lock.OutcomeLocked, match="unknown seasons"):
        foul_lock.load_targets(root / "state", ["2026-27"], purpose="must refuse")


# --- completeness ------------------------------------------------------------------------------------

def _bracket(rounds=(8, 4, 2, 1), games=4, first=1000):
    """Metadata rows of a complete synthetic bracket: in each series the lower team id advances."""
    rows, teams = [], list(range(first, first + 2 * rounds[0]))
    for rnd, count in enumerate(rounds, start=1):
        winners = []
        for index in range(count):
            a, b = teams[2 * index], teams[2 * index + 1]
            winners.append(min(a, b))
            for number in range(1, games + 1):
                rows.append({"game_id": f"00426{0:02d}{rnd}{index}{number}", "season": fp.SEASON,
                             "game_type": "playoffs", "date": f"2027-0{3 + rnd}-{10 + number:02d}",
                             "home_team_id": str(a), "away_team_id": str(b)})
        teams = winners
    return rows


def _regular_season(teams=30, per_team=82, first=1000):
    rows, n = [], 0
    ids = list(range(first, first + teams))
    for k in range(per_team // 2):                      # a round robin of home and away games (never self-play)
        offset = k % (teams - 1) + 1
        for i, team in enumerate(ids):
            n += 1
            rows.append({"game_id": f"00226{n:05d}", "season": fp.SEASON, "game_type": "regular_season",
                         "date": "2026-11-01", "home_team_id": str(team),
                         "away_team_id": str(ids[(i + offset) % teams])})
    return rows


def test_season_completeness_on_a_full_synthetic_season():
    rows = _regular_season() + _bracket()
    result = fp.season_completeness(rows, fp.SEASON)
    assert result["ok"], result["problems"]
    assert result["regular_season"] == {"games": 1230, "teams": 30} and result["playoffs"] == {"games": 60,
                                                                                                "series": 15}


@pytest.mark.parametrize("cut,match", [
    (lambda rows: [r for r in rows if r["game_id"] != "0022600001"], "do not have 82"),
    (lambda rows: [r for r in rows if not r["game_id"].startswith("004260040")], "round 4 has series"),
    (lambda rows: [r for r in rows if not r["game_id"].startswith("004260030")], "round 3 has series"),
    (lambda rows: [r for r in rows if r["game_id"] != "0042600404"], "series 40 has games"),
    (lambda rows: [r for r in rows if r["game_id"] != "0042600102"], "series 10 has games"),
    (lambda rows: [{**r, "date": "2027-05-01"} if r["game_id"] == "0042600202" else r for r in rows],
     "increasing dates"),
    (lambda rows: [{**r, "home_team_id": "1001"} if r["game_id"] == "0042600201" else r for r in rows],
     "two regular-season teams|one team plays"),
])
def test_season_completeness_fails_closed(cut, match):
    """A date-truncated archive (Section 15's 2025-26 playoffs) or a short schedule is refused."""
    result = fp.season_completeness(cut(_regular_season() + _bracket()), fp.SEASON)
    assert not result["ok"] and any(__import__("re").search(match, p) for p in result["problems"]), result


def test_season_completeness_needs_no_home_split_and_a_season_label():
    """Swapping home and away in one game leaves two teams with 40 and 42 home games (the NBA Cup schedule
    since 2023-24): still complete. The season is an argument and must be a season label."""
    rows = _regular_season() + _bracket()
    first = rows[0]
    rows[0] = {**first, "home_team_id": first["away_team_id"], "away_team_id": first["home_team_id"]}
    assert fp.season_completeness(rows, fp.SEASON)["ok"]
    assert not fp.season_completeness(rows, "2025-26")["ok"]          # rows of another season count for nothing
    for label in ("2026-28", "2026", None):
        with pytest.raises(fp.ProspectiveError, match="not a season label"):
            fp.season_completeness(rows, label)


def test_season_completeness_on_the_published_schedules():
    """Regression (v1.1 recheck): on the published, outcome-free game_metadata.csv (game ids, dates and teams; game
    counts only) the complete seasons 2021-22..2024-25 pass, although since the NBA Cup (2023-24) two teams play 40
    home games and two play 42; 2025-26, whose playoff archive is cut by date (Section 15), fails on the bracket."""
    path = ROOT / foul_archives.STUDY_SOURCE_DIR / "game_metadata.csv"
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, strict=True))
    for season in ("2021-22", "2022-23", "2023-24", "2024-25"):
        result = fp.season_completeness(rows, season)
        assert result["ok"], (season, result["problems"])
        assert result["regular_season"] == {"games": 1230, "teams": 30} and result["playoffs"]["series"] == 15
    for season in ("2023-24", "2024-25", "2025-26"):
        home = Counter(r["home_team_id"] for r in rows if (r["season"], r["game_type"]) == (season, "regular_season"))
        assert sorted(Counter(home.values()).items()) == [(40, 2), (41, 26), (42, 2)], season
    truncated = fp.season_completeness(rows, "2025-26")
    assert not truncated["ok"] and truncated["regular_season"] == {"games": 1230, "teams": 30}
    assert truncated["problems"] and all(p.startswith("playoff") for p in truncated["problems"])


# --- the registry-driven build path, end to end (review compliance F6) ---------------------------------

@pytest.fixture
def prospective_world(stage1_world, monkeypatch):
    """The stage1_world archives plus what the real Stage 1 builders need: a (header-only) assignments file, the
    published bound Stage 1 files (from a bound-only build) and a draft registry. One bound archive; completeness
    constants scaled to the synthetic season (2 teams, 2 games each, a one-series bracket)."""
    root, new, po, dev = (stage1_world[k] for k in ("root", "new", "po", "dev"))
    monkeypatch.setattr(foul_lock, "REPO_ROOT", root)
    monkeypatch.setattr(foul_archives, "ARCHIVES", {DEV_ARCHIVE: foul_archives.ARCHIVES[DEV_ARCHIVE]})
    monkeypatch.setattr(fp, "REGULAR_SEASON_TEAMS", 2)
    monkeypatch.setattr(fp, "REGULAR_SEASON_GAMES_PER_TEAM", 2)
    monkeypatch.setattr(fp, "PLAYOFF_SERIES_PER_ROUND", (1,))
    monkeypatch.setattr(fp, "SERIES_GAME_RANGE", (1, 7))
    monkeypatch.setattr(foul_features, "CUP_FINALS", ())    # the bound finals name teams absent from this world
    header = ["game_id", "game_date", "season", "home_team_id", "away_team_id",
              *(f"official{i}_code" for i in range(1, 5))]
    assignments = (",".join(header) + "\n").encode()
    legacy = root / foul_metadata.ASSIGNMENTS_DIR
    (legacy / "cache" / "assignments.csv").write_bytes(assignments)
    (legacy / "source_manifest.json").write_text(json.dumps(
        [{"file": DEV_ARCHIVE, "bytes": len(dev), "sha256": _sha(dev)},
         {"file": "assignments.csv", "bytes": len(assignments), "sha256": _sha(assignments)}]))
    reference = root / "bound_reference"
    foul_metadata.build(root, reference / "metadata", [DEV_ARCHIVE], workers=1)
    bound = foul_cohort.run(reference / "metadata" / "games.csv", reference / "cohort", root, workers=1)
    assert bound["ok"], bound["failures"]
    published = root / foul_archives.STUDY_SOURCE_DIR
    published.mkdir(parents=True, exist_ok=True)
    shutil.copy(reference / "metadata" / "games.csv", published / "game_metadata.csv")
    for name in ("cohort_ledger.csv", "exclusion_table.csv"):
        shutil.copy(reference / "cohort" / name, published / name)
    _write_json(published / "stage1_receipt.json", {"inputs": {
        "archives": {DEV_ARCHIVE: {"sha256": _sha(dev)}},
        **{theirs: bound[ours] for ours, theirs in fp.BOUND_COHORT_HASHES.items()}}})
    # The bound Stage 2 feature run and the committed report binding its manifests (bound archives only).
    state = foul_state.run(reference / "cohort", reference / "metadata" / "games.csv", reference / "state", root,
                           workers=1)
    assert state["ok"], state["failures"]
    features = root / fp.BOUND_FEATURES_RUN
    foul_features.run(reference / "state", reference / "metadata" / "games.csv",
                      reference / "metadata" / foul_metadata.PBP_DIAGNOSTICS_FILE, features)
    _write_json(root / fp.BOUND_ALIGNMENT, {"ok": True, "inputs": {
        key: _sha((features / rel).read_bytes()) for rel, key in fp.BOUND_FEATURE_MANIFESTS.items()}})
    write_registry(root, complete=False, regular=(len(new), _sha(new)), playoffs=(len(po), _sha(po)))
    return root


def test_build_stage1_record_build_stage2_and_verify_end_to_end(prospective_world, monkeypatch, capsys):
    root = prospective_world
    bound_source = foul_features.CUP_FINALS_SOURCE
    block = fp.build_stage1(root, root / "s1", workers=1)
    checks = json.loads((root / "s1" / fp.CHECKS_FILE).read_text())
    assert checks["ok"] and checks["builder_sha256"] == fp.builder_hashes() == block["builder_sha256"]
    assert sorted(e["archive"] for e in checks["label_census"]) == sorted(fp.EXPECTED_ARCHIVES)
    assert checks["completeness"]["regular_season"] == {"games": 2, "teams": 2}
    assert checks["bound_reproduction"] == {"ok": True, "problems": []}
    with pytest.raises(FileExistsError):
        fp.build_stage1(root, root / "s1", workers=1)
    foul_guard.uninstall()
    try:
        assert fp.main(["--root", str(root), "--record-stage1", str(root / "s1")]) == 0
        recorded = json.loads(capsys.readouterr().out)
        info = fp.read_registry(root, require_stage1=True)
        assert recorded["registry_sha256"] == info["registry_sha256"] and info["stage1"] == block
        # A rebuild reproduces the content hashes (the receipts may embed another environment).
        again = fp.build_stage1(root, root / "s1_again", workers=1)
        assert {k: again[k] for k in fp.STAGE1_REPRODUCED_KEYS} == {k: block[k] for k in fp.STAGE1_REPRODUCED_KEYS}
        assert fp.verify_stage1(root, root / "s1_again")["stage1"]["ledger_sha256"] == block["ledger_sha256"]
        # The real Stage 2 builders (foul_features included, with the registry's Cup final) through the CLI.
        out = root / "s2"
        assert fp.main(["--root", str(root), "--build-stage2", str(root / "s1"), str(out)]) == 0
        record = json.loads(capsys.readouterr().out)
        assert record["seasons"] == ["2020-21", "2026-27"] and record["stage1"] == block
        foul_guard.uninstall()   # the test inspects its synthetic receipt (foul_guard admits only registered readers)
        features_receipt = json.loads((out / "features" / "receipt.json").read_text())
        foul_guard.install()
        assert ["2026-12-15", HOME, AWAY] in features_receipt["constants"]["cup_finals"]
        source = features_receipt["constants"]["cup_finals_source"]
        assert source.startswith(bound_source) and source.endswith(CUP_SOURCE) and "2026-27" in source
        assert foul_features.CUP_FINALS == () and foul_features.CUP_FINALS_SOURCE == bound_source   # restored
        assert fp.bound_features_problems(root, out / "features") == []
        assert fp.main(["--root", str(root), "--verify-stage2", str(out)]) == 0
        assert json.loads(capsys.readouterr().out)["seasons"] == ["2020-21", "2026-27"]
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()
    checked = fp.verify_stage2(root, out)
    assert set(checked["manifests"]) >= {"state/targets/manifest.json", "features/targets/manifest.json",
                                         "features/locked/features/manifest.json",
                                         "sequences/locked/events/manifest.json"}
    # 2026-27 is read only from this build once phase 3 lifts (the lock itself is tested in test_foul_lock).
    monkeypatch.setattr(foul_lock, "_check", lambda seasons: {"lock_evaluated": True, "phase_in_force": None,
                                                              "locked_seasons": []})
    frame = foul_lock.load_targets(out / "features", ["2026-27"], purpose="prospective scoring (synthetic)")
    assert set(frame["season"]) == {"2026-27"}
    assert frame.attrs["foul_lock"]["prospective_build_sha256"] == checked["build_sha256"]
    features = foul_lock.load_locked_frame(out / "features", foul_features.FEATURE_TABLE, ["2026-27"],
                                           purpose="prospective scoring (synthetic)")
    assert set(features["season"]) == {"2026-27"}
    copy = root / "copied"
    shutil.copytree(out / "features", copy / "features")
    with pytest.raises(foul_lock.TargetsError, match="verified prospective Stage 2 build"):
        foul_lock.load_targets(copy / "features", ["2026-27"], purpose="must refuse")
    assert len(foul_lock.load_targets(copy / "features", ["2020-21"], purpose="development")) > 0
    manifest = out / "features" / "targets" / "manifest.json"
    manifest.write_bytes(manifest.read_bytes() + b"\n")
    with pytest.raises(foul_lock.TargetsError, match="manifests differ"):
        foul_lock.load_targets(out / "features", ["2026-27"], purpose="must refuse")


def test_stage2_copy_guard_lets_the_frozen_builders_build_and_refuses_copies(prospective_world, monkeypatch):
    """foul-predictor-v1.1, 2026-12-12: with this world as the guarded repository, the frozen Stage 2 builders write
    their own new runs and the prospective build verifies and loads under foul_guard, while a copy of the build, the
    unbound reference run and a cross-run read by a builder of an unbound run are refused."""
    root = prospective_world
    block = fp.build_stage1(root, root / "s1", workers=1)
    fp.record_stage1(root, block)
    monkeypatch.setattr(foul_guard, "_REPO_ROOT", Path(os.path.realpath(root)))
    out = root / "output" / "foul-study" / "prospective" / "s2"
    foul_guard.uninstall()
    foul_guard.reset_violations()
    foul_guard.install()
    try:
        record = fp.build_stage2(root, root / "s1", out, workers=1)
        assert record["seasons"] == ["2020-21", "2026-27"]
        checked = fp.verify_stage2(root, out)
        for rel in ("state/receipt.json", "sequences/receipt.json", "sequences/index.npz", "features/receipt.json"):
            assert foul_guard.stage2_artifact_kind(out / rel) is not None
            assert foul_guard.stage2_location_allowed(out / rel)
        monkeypatch.setattr(foul_lock, "_check", lambda seasons: {"lock_evaluated": True, "phase_in_force": None,
                                                                  "locked_seasons": []})
        frame = foul_lock.load_targets(out / "features", ["2026-27"], purpose="prospective scoring (synthetic)")
        assert frame.attrs["foul_lock"]["prospective_build_sha256"] == checked["build_sha256"]
        assert foul_guard.violations() == []
        # The bound feature run stays readable; the fixture's full reference run (unbound) is refused.
        (root / fp.BOUND_FEATURES_RUN / "receipt.json").read_bytes()
        with pytest.raises(foul_guard.Stage2CopyAccess):
            (root / "bound_reference" / "state" / "receipt.json").read_bytes()
        # A registered builder writes only its own new run: reading another unbound run is refused.
        with pytest.raises(foul_guard.Stage2CopyAccess):
            foul_features.run(root / "bound_reference" / "state", root / "bound_reference" / "metadata" / "games.csv",
                              root / "bound_reference" / "metadata" / foul_metadata.PBP_DIAGNOSTICS_FILE,
                              root / "output" / "features_from_unbound_state")
        assert not (root / "output" / "features_from_unbound_state").exists()
        # v1.1 guard review (COV-6): the record binds the build's place, and its receipts are read only by the
        # registered readers (verify_stage2 above, SequenceStore.load_index here, the builders while writing).
        assert record["location"] == "output/foul-study/prospective/s2" == foul_guard.checkout_location(out)
        assert len(foul_sequences.SequenceStore.load_index(out / "sequences", verify=True)) > 0
        for rel in ("state/receipt.json", "features/receipt.json"):
            with pytest.raises(foul_guard.Stage2CopyAccess, match="read only by"):
                (out / rel).read_bytes()
        foul_guard.uninstall()
        copy = root / "output" / "copied_build"
        shutil.copytree(out / "state", copy / "state")
        shutil.copytree(out / "sequences", copy / "sequences")
        whole = root / "output" / "foul-study" / "prospective" / "s2_copy"
        shutil.copytree(out, whole)                     # the record comes along
        foul_guard.install()
        for rel in ("state/receipt.json", "sequences/receipt.json", "sequences/index.npz"):
            for build in (copy, whole):
                with pytest.raises(foul_guard.Stage2CopyAccess, match="outside the bound"):
                    (build / rel).read_bytes()
        with pytest.raises(fp.ProspectiveError, match="copied or moved"):
            fp.verify_stage2(root, whole)
        # A record that is not a build record, or a forged one without location and receipts, binds nothing.
        for forged in ({"schema": "other", "season": fp.SEASON, "registry_dir": fp.REGISTRY_DIR},
                       {"schema": fp.BUILD_SCHEMA, "season": fp.SEASON, "registry_dir": fp.REGISTRY_DIR}):
            foul_guard.uninstall()
            (copy / fp.BUILD_FILE).write_text(json.dumps(forged))
            foul_guard.install()
            with pytest.raises(foul_guard.Stage2CopyAccess, match="outside the bound"):
                (copy / "sequences" / "index.npz").read_bytes()
        assert len(foul_guard.violations()) == 2 + 2 + 6 + 2
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()


def test_stage1_gates_stop_a_truncated_season(prospective_world, monkeypatch):
    """The playoffs need two series here; the archive has one: completeness fails closed and nothing is recorded."""
    root = prospective_world
    monkeypatch.setattr(fp, "PLAYOFF_SERIES_PER_ROUND", (2,))
    with pytest.raises(fp.ProspectiveError, match="round 1 has series"):
        fp.build_stage1(root, root / "s1", workers=1)
    checks = json.loads((root / "s1" / fp.CHECKS_FILE).read_text())
    assert checks["ok"] is False and checks["completeness"]["ok"] is False
    with pytest.raises(fp.ProspectiveError, match="not an ok"):
        fp.stage1_block(root / "s1")
    assert not fp.read_registry(root)["complete"]


def test_stage1_must_reproduce_the_published_bound_stage1(prospective_world):
    """Review compliance F1: the rebuilt bound archives must reproduce the published Stage 1 rows exactly."""
    root = prospective_world
    ledger = root / foul_archives.STUDY_SOURCE_DIR / "cohort_ledger.csv"
    lines = ledger.read_text().splitlines(keepends=True)
    ledger.write_text(lines[0] + lines[1].replace("included", "excluded", 1))
    with pytest.raises(fp.ProspectiveError, match="does not reproduce the published rows"):
        fp.build_stage1(root, root / "s1", workers=1)


@pytest.mark.parametrize("key", sorted(fp.BOUND_COHORT_HASHES.values()))
def test_stage1_must_reproduce_the_bound_selected_rows_and_states(prospective_world, key):
    """v1.1 recheck: the bound archives' selected rows and team-foul states, by the published receipt's sha256s."""
    root = prospective_world
    receipt = root / foul_archives.STUDY_SOURCE_DIR / "stage1_receipt.json"
    _edit_json(receipt, lambda value: value["inputs"].__setitem__(key, "e" * 64))
    with pytest.raises(fp.ProspectiveError, match=f"selected rows or team-foul states differ.*{key}"):
        fp.build_stage1(root, root / "s1", workers=1)
    checks = json.loads((root / "s1" / fp.CHECKS_FILE).read_text())
    assert checks["ok"] is False and checks["bound_reproduction"]["ok"] is False
    _edit_json(receipt, lambda value: value["inputs"].pop(key))
    with pytest.raises(fp.ProspectiveError, match="lacks the bound cohort's selected-row sha256s"):
        fp.build_stage1(root, root / "s1_missing", workers=1)


def _cohort_lines(directory, rows):
    """A synthetic rows.selected.jsonl / team_foul_states.jsonl pair (identity fields and one dummy field)."""
    directory.mkdir(parents=True, exist_ok=True)
    row_lines = [json.dumps({"archive": a, "game_id": g, "possession_number": n, "x": n * 0.5}, sort_keys=True)
                 + "\n" for a, g, n in rows]
    state_lines = [json.dumps({"game_id": g, "possession_number": n, "team_fouls": 0}, sort_keys=True) + "\n"
                   for _a, g, n in rows]
    (directory / "rows.selected.jsonl").write_text("".join(row_lines))
    (directory / "team_foul_states.jsonl").write_text("".join(state_lines))
    return row_lines, state_lines


def test_cohort_selected_subset_sha256_hashes_only_the_kept_archives(tmp_path):
    rows = [("a.tar.xz", "1", 1), ("b.tar.xz", "2", 1), ("a.tar.xz", "3", 1), ("b.tar.xz", "3", 2)]
    row_lines, state_lines = _cohort_lines(tmp_path / "both", rows)
    _cohort_lines(tmp_path / "only_a", [r for r in rows if r[0] == "a.tar.xz"])
    got = foul_lock.cohort_selected_subset_sha256(tmp_path / "both" / "rows.selected.jsonl",
                                                  tmp_path / "both" / "team_foul_states.jsonl", {"a.tar.xz"})
    kept = [i for i, r in enumerate(rows) if r[0] == "a.tar.xz"]
    content = "[" + ",".join(json.dumps(json.loads(row_lines[i]), sort_keys=True, separators=(",", ":"))
                             for i in kept) + "]"
    assert got == {"selected_rows_sha256": _sha(content.encode()),
                   "rows_selected_file_sha256": _sha((tmp_path / "only_a" / "rows.selected.jsonl").read_bytes()),
                   "team_foul_states_file_sha256": _sha(
                       (tmp_path / "only_a" / "team_foul_states.jsonl").read_bytes())}
    # Misaligned or short state files and other file names are refused.
    states = tmp_path / "both" / "team_foul_states.jsonl"
    states.write_text("".join(reversed(state_lines)))
    with pytest.raises(foul_lock.TargetsError, match="not aligned"):
        foul_lock.cohort_selected_subset_sha256(tmp_path / "both" / "rows.selected.jsonl", states, {"a.tar.xz"})
    states.write_text("".join(state_lines[:-1]))
    with pytest.raises(foul_lock.TargetsError, match="cannot be hashed"):
        foul_lock.cohort_selected_subset_sha256(tmp_path / "both" / "rows.selected.jsonl", states, {"a.tar.xz"})
    with pytest.raises(foul_lock.TargetsError, match="needs rows.selected.jsonl"):
        foul_lock.cohort_selected_subset_sha256(states, tmp_path / "both" / "rows.selected.jsonl", {"a.tar.xz"})


def test_stage2_must_reproduce_the_bound_feature_tables(prospective_world):
    """v1.1 recheck: before anything is written, the bound feature manifests must be the ones alignment.json binds;
    after foul_features.run, the build's bound seasons must have the bound rows and content, or no build record is
    written (and verify_stage2 accepts nothing)."""
    root = prospective_world
    assert fp.BOUND_FEATURE_MANIFESTS == {
        fp.foul_lock_rel(foul_features.FEATURE_TABLE): "features_manifest_sha256",
        f"{foul_lock.TARGET_SUBDIR}/manifest.json": "features_targets_manifest_sha256"}
    block = fp.build_stage1(root, root / "s1", workers=1)
    fp.record_stage1(root, block)
    alignment = root / fp.BOUND_ALIGNMENT
    original = alignment.read_bytes()
    _edit_json(alignment, lambda value: value["inputs"].__setitem__("features_targets_manifest_sha256", "e" * 64))
    with pytest.raises(fp.ProspectiveError, match="targets/manifest.json is missing or differs"):
        fp.build_stage2(root, root / "s1", root / "s2_unbound", workers=1)
    assert not (root / "s2_unbound").exists()                    # refused before anything is written
    alignment.write_bytes(original)
    # A bound run (bound by alignment.json) whose 2020-21 targets hold other content than the build reproduces.
    bound = root / fp.BOUND_FEATURES_RUN
    frame = foul_lock.load_targets(bound, ["2020-21"], purpose="synthetic test: alter the bound targets")
    frame.loc[0, "y_any"] = 1 - frame.loc[0, "y_any"]
    padding = json.loads((bound / "targets" / "manifest.json").read_text())["padding"]["per_row"]
    shutil.rmtree(bound / "targets")
    foul_lock.write_targets(frame, bound, pad_per_row=padding)
    _edit_json(alignment, lambda v: v["inputs"].__setitem__(
        "features_targets_manifest_sha256", _sha((bound / "targets" / "manifest.json").read_bytes())))
    with pytest.raises(fp.ProspectiveError, match=r"targets/manifest.json: the content of \['2020-21'\] differs"):
        fp.build_stage2(root, root / "s1", root / "s2", workers=1)
    assert (root / "s2" / "features").is_dir() and not (root / "s2" / fp.BUILD_FILE).exists()
    with pytest.raises(fp.ProspectiveError, match="prospective_build.json is missing"):
        fp.verify_stage2(root, root / "s2")


def test_stored_content_sha256_is_the_feature_content_digest(tmp_path, monkeypatch):
    """foul_lock's hash-only reader gives foul_features.content_digest per season, whatever bytes stored the rows."""
    monkeypatch.setattr(foul_lock, "REPO_ROOT", tmp_path)
    frame = pd.DataFrame({"game_id": ["0022000002", "0022000001", "0022100001"], "possession_number": [1, 2, 1],
                          "season": ["2020-21", "2020-21", "2021-22"], "game_type": ["regular_season"] * 3,
                          "date": ["2020-12-23", "2020-12-22", "2021-10-19"], "y_any": [1, 0, 1],
                          "fouler_ids": [[1], [], [2, 3]], "rate": [0.5, float("nan"), 0.25]})
    foul_lock.write_targets(frame, tmp_path / "a", pad_per_row=512)
    foul_lock.write_targets(frame.iloc[::-1].reset_index(drop=True), tmp_path / "b", pad_per_row=640)
    foul_lock.write_locked_frame(frame, tmp_path / "a", "features", pad_per_row=512)
    expected = {s: foul_features.content_digest(frame[frame["season"] == s]) for s in ("2020-21", "2021-22")}
    for outdir, table in ((tmp_path / "a", "targets"), (tmp_path / "b", "targets"), (tmp_path / "a", "features")):
        assert foul_lock.stored_content_sha256(outdir, table, ["2020-21", "2021-22"]) == expected
    a, b = (json.loads((tmp_path / d / "targets" / "manifest.json").read_text()) for d in ("a", "b"))
    assert a["files"]["2020-21"]["sha256"] != b["files"]["2020-21"]["sha256"]   # other bytes, same content
    with pytest.raises(foul_lock.OutcomeLocked, match="unknown seasons"):
        foul_lock.stored_content_sha256(tmp_path / "a", "targets", ["2026-27"])
    write_registry(tmp_path)
    with pytest.raises(foul_lock.TargetsError, match="bound seasons only"):
        foul_lock.stored_content_sha256(tmp_path / "a", "targets", ["2026-27"])


def test_verify_stage1_refuses_other_content_or_bytes(prospective_world, monkeypatch):
    root = prospective_world
    block = fp.build_stage1(root, root / "s1", workers=1)
    fp.record_stage1(root, {**block, "builder_sha256": {**block["builder_sha256"], "foul_cohort": "9" * 64}})
    with pytest.raises(fp.ProspectiveError, match="builder_sha256"):
        fp.verify_stage1(root, root / "s1")
    with pytest.raises(fp.ProspectiveError, match="builder_sha256"):
        fp.build_stage2(root, root / "s1", root / "s2", workers=1)
    assert not (root / "s2").exists()


def test_stage2_build_record_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(foul_lock, "REPO_ROOT", tmp_path)
    write_registry(tmp_path)
    frame = pd.DataFrame({"game_id": ["0022600001"], "possession_number": [1], "season": [fp.SEASON],
                          "game_type": ["regular_season"], "date": ["2026-10-27"], "y_any": [0]})
    out = tmp_path / "build"
    synthetic_build(tmp_path, out, frame)
    assert fp.verify_stage2(tmp_path, out)["record"]["seasons"] == [fp.SEASON]
    assert fp.verify_stage2_manifest(tmp_path, out / "features" / "targets" / "manifest.json")
    with pytest.raises(fp.ProspectiveError, match="not inside a prospective Stage 2 build"):
        fp.verify_stage2_manifest(tmp_path, tmp_path / "elsewhere" / "targets" / "manifest.json")
    receipt = out / "sequences" / "receipt.json"
    original = receipt.read_bytes()
    receipt.write_bytes(original + b"\n")
    with pytest.raises(fp.ProspectiveError, match="differs from prospective_build.json"):
        fp.verify_stage2(tmp_path, out)
    receipt.write_bytes(original)
    record_path = out / fp.BUILD_FILE
    record = json.loads(record_path.read_text())
    for change, match in ((lambda r: r.__setitem__("registry_sha256", "f" * 64), "verified registry"),
                          (lambda r: r["builder_sha256"].__setitem__("foul_cohort", "f" * 64), "builder bytes"),
                          (lambda r: r.__setitem__("extra", 1), "exactly"),
                          (lambda r: r["manifests"].popitem(), "manifests differ")):
        changed = json.loads(json.dumps(record))
        change(changed)
        record_path.write_text(json.dumps(changed))
        with pytest.raises(fp.ProspectiveError, match=match):
            fp.verify_stage2(tmp_path, out)
    record_path.write_text(json.dumps(record))
    # A build whose state receipt does not chain to the registry is refused.
    state = out / "state" / "receipt.json"
    value = json.loads(state.read_text())
    value["inputs"]["ledger_file_sha256"] = "e" * 64
    state.write_text(json.dumps(value))
    record["receipts"]["state/receipt.json"] = _sha(state.read_bytes())
    record_path.write_text(json.dumps(record))
    with pytest.raises(fp.ProspectiveError, match="ledger_file_sha256 is not the registry's"):
        fp.verify_stage2(tmp_path, out)


def test_cli_verify_installs_the_guard(tmp_path, capsys):
    foul_guard.uninstall()
    try:
        assert fp.main(["--root", str(tmp_path), "--verify"]) == 0
        assert json.loads(capsys.readouterr().out) == {"registry": None}
        declaration = tmp_path / "declaration.json"
        declaration.write_text(json.dumps({"archives": [
            {"file": REGULAR, "commit": COMMIT, "bytes": 1000, "sha256": "a" * 64},
            {"file": PLAYOFFS, "commit": COMMIT, "bytes": 500, "sha256": "b" * 64}],
            "cup_final": CUP, "cup_final_source": CUP_SOURCE}))
        assert fp.main(["--root", str(tmp_path), "--declare", str(declaration)]) == 0
        assert json.loads(capsys.readouterr().out)["complete"] is False
        assert fp.main(["--root", str(tmp_path), "--declare", str(declaration)]) == 1   # never twice
        fp.record_stage1(tmp_path, FAKE_STAGE1)
        assert fp.main(["--root", str(tmp_path), "--verify"]) == 0
        assert json.loads(capsys.readouterr().out)["complete"] is True
        (_dir(tmp_path) / "receipt.json").write_text("{}")
        assert fp.main(["--root", str(tmp_path), "--verify"]) == 1
        assert foul_guard.is_installed()
    finally:
        foul_guard.uninstall()
        foul_guard.reset_violations()
