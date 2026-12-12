"""foul-predictor-v1 pre-registration: hash binding, verbatim bar, document line, analysis constants.

These tests check the specification's software contract, not scientific validity. They read no outcome.
"""

import ast
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from whistle_research import foul_guard, foul_spec

ROOT = foul_spec.ROOT
DOC = ROOT / foul_spec.SPEC_DOC
BAR = ROOT / foul_spec.BAR_PATH
PARSER_CHAIN = {"src/whistle_research/foul_parser.py", "src/whistle_research/possessions.py"}


@pytest.fixture(scope="module")
def spec():
    return foul_spec.specification()


@pytest.fixture(scope="module")
def digest():
    return foul_spec.specification_sha256()


def _bound_paths(spec):
    paths = foul_spec.bound_paths(spec)
    assert set(paths) >= {*spec["modules_sha256"], *spec["files_sha256"], foul_spec.SPEC_DOC, foul_spec.STAGE1_RECEIPT,
                          *foul_spec.STAGE1_EXTRA, *spec["data_binding"]["stage1_artifacts_sha256"],
                          *foul_spec.STAGE2_FILES}
    return paths


@pytest.fixture(scope="module")
def bound_copy(tmp_path_factory, spec):
    """A copy of every bound file under a fresh root (the specification relocates to it)."""
    root = tmp_path_factory.mktemp("bound")
    for rel in _bound_paths(spec):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    return root


def _mutated(root, rel, data):
    path = root / rel
    original = path.read_bytes()
    path.write_bytes(data(original))
    return path, original


# --- determinism and canonical form -------------------------------------------------------------

def test_hash_is_deterministic_and_canonical(spec, digest):
    assert foul_spec.specification_sha256() == digest
    assert foul_spec.specification() == spec
    text = foul_spec.canonical_json(spec)
    assert text == json.dumps(json.loads(text), sort_keys=True, separators=(",", ":"), allow_nan=False)
    assert hashlib.sha256(text.encode("ascii")).hexdigest() == digest
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert spec["spec_id"] == foul_spec.SPEC_ID == "foul-predictor-v1"


def test_hash_is_identical_in_a_fresh_interpreter(digest):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    out = subprocess.run([sys.executable, "-m", "whistle_research.foul_spec", "--print-hash"], cwd=ROOT, env=env,
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == digest


def test_relocated_copy_has_the_same_hash(bound_copy, digest):
    assert foul_spec.specification_sha256(bound_copy) == digest


# --- verbatim bar --------------------------------------------------------------------------------

def test_bar_section_is_byte_equal_to_proposed_bar(spec):
    doc, bar = DOC.read_bytes(), BAR.read_bytes()
    assert foul_spec.bar_block(doc) == bar
    assert (foul_spec.BAR_BEGIN + "\n").encode() + bar + foul_spec.BAR_END.encode() in doc
    assert spec["bar"]["sha256"] == hashlib.sha256(bar).hexdigest()
    assert spec["bar"]["restatement"]["practical_condition"]["threshold"] == 0.02
    assert spec["bar"]["restatement"]["statistical_condition"]["resamples"] == 2000


def test_altered_bar_copy_fails_closed(bound_copy):
    doc = bound_copy / foul_spec.SPEC_DOC
    original = doc.read_bytes()
    try:
        doc.write_bytes(original.replace(b"McFadden skill \xe2\x89\xa5 0.02", b"McFadden skill \xe2\x89\xa5 0.01", 1))
        assert doc.read_bytes() != original
        with pytest.raises(foul_spec.SpecError, match="not byte-equal"):
            foul_spec.specification(bound_copy)
    finally:
        doc.write_bytes(original)


def test_altered_bar_file_fails_closed(bound_copy):
    path, original = _mutated(bound_copy, foul_spec.BAR_PATH, lambda b: b + b"\n")
    try:
        with pytest.raises(foul_spec.SpecError, match="not byte-equal"):
            foul_spec.specification(bound_copy)
    finally:
        path.write_bytes(original)


# --- the document's hash line -----------------------------------------------------------------------

def test_markdown_hash_line_matches(digest):
    # Same selection rule as foul_lock._phase1: lines starting with spec_sha256, exactly one, full match.
    lines = [line.strip() for line in DOC.read_text(encoding="utf-8").splitlines()
             if line.strip().lower().startswith("spec_sha256")]
    assert len(lines) == 1
    match = re.fullmatch(r"spec_sha256:\s*([0-9a-f]{64})", lines[0])
    assert match and match.group(1) == digest
    assert foul_spec.check() == []


def test_cli_check_passes_from_repository_root():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    out = subprocess.run([sys.executable, "-m", "whistle_research.foul_spec", "--check", foul_spec.SPEC_DOC],
                         cwd=ROOT, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "OK" in out.stdout


def test_hash_line_is_excluded_and_write_hash_rewrites_only_it(bound_copy, digest):
    path = bound_copy / foul_spec.SPEC_DOC
    original = path.read_bytes()
    stale = re.sub(rb"(?m)^spec_sha256: [0-9a-f]{64}$", b"spec_sha256: " + b"0" * 64, original)
    try:
        path.write_bytes(stale)
        assert foul_spec.specification_sha256(bound_copy) == digest
        assert any("differs" in p for p in foul_spec.check(foul_spec.SPEC_DOC, root=bound_copy))
        assert foul_spec.write_hash(foul_spec.SPEC_DOC, root=bound_copy) == digest
        rewritten = path.read_bytes()
        assert rewritten == original
        changed = [i for i, (a, b) in enumerate(zip(stale.splitlines(), rewritten.splitlines())) if a != b]
        assert len(changed) == 1 and len(stale.splitlines()) == len(rewritten.splitlines())
        assert foul_spec.check(foul_spec.SPEC_DOC, root=bound_copy) == []
    finally:
        path.write_bytes(original)


def test_second_hash_line_is_refused(bound_copy):
    path, original = _mutated(bound_copy, foul_spec.SPEC_DOC, lambda b: b + b"spec_sha256: " + b"1" * 64 + b"\n")
    try:
        assert any("exactly one" in p for p in foul_spec.check(foul_spec.SPEC_DOC, root=bound_copy))
        with pytest.raises(foul_spec.SpecError, match="exactly one"):
            foul_spec.write_hash(foul_spec.SPEC_DOC, root=bound_copy)
    finally:
        path.write_bytes(original)


def test_check_refuses_another_path(tmp_path):
    other = tmp_path / "FOUL_PREDICTOR_SPEC.md"
    shutil.copyfile(DOC, other)
    assert any("not the bound document" in p for p in foul_spec.check(str(other)))


# --- analyses and features --------------------------------------------------------------------------

def test_every_secondary_analysis_has_constants(spec):
    analyses = spec["secondary_analyses"]
    assert list(analyses) == [chr(c) for c in range(ord("A"), ord("P") + 1)]
    text = DOC.read_text(encoding="utf-8")
    for key, entry in analyses.items():
        assert entry["title"]
        assert isinstance(entry["constants"], dict) and entry["constants"], key
        assert all(value not in (None, "", [], {}) for value in entry["constants"].values()), key
        assert f"\n### {key}. " in text
    assert analyses["A"]["constants"]["groups"] == list(foul_spec.MAIN_GROUPS)
    assert analyses["A"]["constants"]["family_size"] == 11
    assert analyses["C"]["constants"]["repeats"] == 5
    assert analyses["D"]["constants"]["sample_rows"] == 50000
    assert analyses["I"]["constants"]["bootstrap_refits"] == 200
    assert analyses["I"]["constants"]["lambda_grid"] == [10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0]
    assert analyses["L"]["constants"]["paired_test"].count("recent_foul") == 1
    assert analyses["M"]["constants"]["fractions"] == [0.1, 0.2, 0.35, 0.5, 0.75, 1.0]
    assert analyses["P"]["constants"]["agreement"] == {"decision_category": "identical",
                                                      "abs_delta_mcfadden_max": 0.002,
                                                      "interval_endpoint_abs_diff_max": 0.0005,
                                                      "float_slack": 1e-12}


def test_declared_constants(spec):
    learner = spec["main_learner"]
    assert len(list(itertools.product(*learner["hgb"]["grid"].values()))) == 36
    assert len(list(itertools.product(*learner["lightgbm"]["grid"].values()))) == 72
    assert learner["calibration"]["band"] == [0.9, 1.1]
    assert learner["probability_clip"] == [1e-6, 1 - 1e-6]
    assert spec["reference_model"]["C"] == 0.1
    assert spec["splits"]["training"]["seasons"] == ["2020-21", "2021-22", "2022-23", "2023-24"]
    assert spec["splits"]["tuning_fold"]["evaluate"]["season"] == "2023-24"
    assert [t["season"] for t in spec["splits"]["test"]] == ["2024-25", "2025-26"]
    assert spec["seeds"]["SEED"] == 20261211
    assert spec["lock_phases"]["phase_1"]["locked"] == ["2022-23", "2023-24", "2024-25", "2025-26"]
    assert spec["lock_phases"]["phase_2"]["locked"] == ["2024-25", "2025-26"]
    assert spec["data_binding"]["parser"]["version"] == "canonical_candidate_v8"


def test_feature_binding_matches_feature_module(spec):
    from whistle_research import foul_features

    decl = spec["feature_binding"]["declarations"]
    assert decl["group_map"] == [[g, list(c)] for g, c in foul_features.FEATURE_GROUPS.items()]
    assert decl["main_tree_features"] == list(foul_features.MAIN_TREE_FEATURES)
    assert decl["feature_list_sha256"] == foul_features.feature_list_sha256()
    text = DOC.read_text(encoding="utf-8")
    assert foul_spec.feature_table(spec) in text


def test_binding_covers_features_reference_and_import_closure(spec):
    from whistle_research import plan_stage5

    modules = spec["modules_sha256"]
    for name in (*foul_spec.FEATURE_MODULES, *foul_spec.REFERENCE_MODULES, "foul_spec", "__init__"):
        assert f"src/whistle_research/{name}.py" in modules
    for source in plan_stage5.SOURCES:
        assert f"src/whistle_research/{source}" in modules
    for rel in modules:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "whistle_research":
                for alias in node.names:
                    assert f"src/whistle_research/{alias.name}.py" in modules, (rel, alias.name)
    for rel, value in modules.items():
        assert value == hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


# --- mutation and missing files ---------------------------------------------------------------------

def test_mutating_any_bound_module_changes_the_hash_or_fails_closed(bound_copy, spec, digest):
    assert foul_spec.specification_sha256(bound_copy) == digest
    for rel in spec["modules_sha256"]:
        path, original = _mutated(bound_copy, rel, lambda b: b + b"\n# mutation\n")
        try:
            if rel in PARSER_CHAIN:
                with pytest.raises(foul_spec.SpecError, match="Stage 1 binding"):
                    foul_spec.specification(bound_copy)
            else:
                assert foul_spec.specification_sha256(bound_copy) != digest, rel
        finally:
            path.write_bytes(original)
    assert foul_spec.specification_sha256(bound_copy) == digest


def test_mutating_other_bound_files(bound_copy, spec, digest):
    changes_hash = [*foul_spec.ENVIRONMENT_FILES, *foul_spec.STAGE1_EXTRA, foul_spec.SPEC_DOC, *foul_spec.STAGE2_FILES]
    for rel in changes_hash:
        path, original = _mutated(bound_copy, rel, lambda b: b + b"\n")
        try:
            assert foul_spec.specification_sha256(bound_copy) != digest, rel
        finally:
            path.write_bytes(original)
    for rel in [*spec["data_binding"]["stage1_artifacts_sha256"], foul_spec.STAGE1_RECEIPT]:
        path, original = _mutated(bound_copy, rel, lambda b: b + b" ")
        try:
            if rel == foul_spec.STAGE1_RECEIPT:
                assert foul_spec.specification_sha256(bound_copy) != digest
            else:
                with pytest.raises(foul_spec.SpecError, match="Stage 1 binding"):
                    foul_spec.specification(bound_copy)
        finally:
            path.write_bytes(original)


def test_missing_bound_files_are_listed(bound_copy):
    removed = ["src/whistle_research/foul_state.py", "src/whistle_research/foul_lock.py"]
    saved = {rel: (bound_copy / rel).read_bytes() for rel in removed}
    try:
        for rel in removed:
            (bound_copy / rel).unlink()
        with pytest.raises(foul_spec.SpecError) as err:
            foul_spec.specification(bound_copy)
        assert "missing bound files" in str(err.value)
        for rel in removed:
            assert rel in str(err.value)
    finally:
        for rel, data in saved.items():
            (bound_copy / rel).write_bytes(data)


def test_unresolved_import_fails_closed(bound_copy):
    rel = "src/whistle_research/foul_features.py"
    path, original = _mutated(bound_copy, rel, lambda b: b + b"\nfrom whistle_research import foul_not_there\n")
    try:
        with pytest.raises(foul_spec.SpecError, match="foul_not_there"):
            foul_spec.specification(bound_copy)
    finally:
        path.write_bytes(original)


def test_specification_reads_nothing_the_guard_refuses():
    foul_guard.install()
    try:
        before = len(foul_guard.violations())
        foul_spec.specification_sha256()
        assert len(foul_guard.violations()) == before
    finally:
        foul_guard.uninstall()


# --- decision rules ---------------------------------------------------------------------------------

@pytest.mark.parametrize("s1,p1,s2,p2", list(itertools.product([True, False], repeat=4)))
def test_decision_category(s1, p1, s2, p2):
    result = foul_spec.decision_category({"2024-25": {"statistical": s1, "practical": p1},
                                          "2025-26": {"statistical": s2, "practical": p2}})
    if s1 and s2 and p1 and p2:
        assert result == "useful"
    elif s1 and s2:
        assert result == "real_but_below_bar"
    elif not s1 and not s2:
        assert result == "unsupported"
    else:
        assert result == "inconclusive"


def test_decision_needs_both_test_seasons():
    with pytest.raises(foul_spec.SpecError):
        foul_spec.decision_category({"2024-25": {"statistical": True, "practical": True}})


def test_season_conditions_boundaries():
    assert foul_spec.season_conditions(0.02, (-0.01, -1e-12)) == {"statistical": True, "practical": True}
    assert foul_spec.season_conditions(0.0199999, (-0.01, 0.0)) == {"statistical": False, "practical": False}
    with pytest.raises(foul_spec.SpecError):
        foul_spec.season_conditions(0.03, (0.1, -0.1))


def test_withheld_season_gives_the_withheld_state():
    ok = {"statistical": True, "practical": True}
    assert foul_spec.decision_category({"2024-25": ok, "2025-26": {"withheld": "reference did not converge"}}) \
        == foul_spec.WITHHELD
    assert foul_spec.WITHHELD not in foul_spec.DECISION_CATEGORIES


@pytest.mark.parametrize("stat,prac,expected", [(True, True, "prospectively_confirmed"),
                                                (True, False, "statistical_only"),
                                                (False, True, "not_confirmed"), (False, False, "not_confirmed")])
def test_prospective_state(stat, prac, expected):
    assert foul_spec.prospective_state({"statistical": stat, "practical": prac}) == expected
    assert foul_spec.prospective_state({"withheld": "row sets differ"}) == foul_spec.WITHHELD


# --- review fixes: declared rules -------------------------------------------------------------------

def test_extra_pins_are_bound_and_checked(bound_copy, spec):
    assert "requirements-foul.lock" in spec["files_sha256"]
    rel = "requirements-foul.lock"
    path, original = _mutated(bound_copy, rel, lambda b: b.replace(b"shap==0.54.1", b"shap==0.54.0"))
    try:
        with pytest.raises(foul_spec.SpecError, match="requirements-foul.lock pins"):
            foul_spec.specification(bound_copy)
    finally:
        path.write_bytes(original)


def test_prose_constants_are_checked(bound_copy):
    assert foul_spec.check(foul_spec.SPEC_DOC, root=bound_copy) == []
    rel = foul_spec.SPEC_DOC
    path, original = _mutated(bound_copy, rel, lambda b: b.replace(b"SEED = 20261211", b"SEED = 1"))
    try:
        assert any("constants missing from the prose" in p for p in foul_spec.check(rel, root=bound_copy))
    finally:
        path.write_bytes(original)


def test_prev_end_is_one_hot_not_native_categorical(spec):
    from whistle_research import foul_state

    assert spec["feature_binding"]["declarations"]["prev_end_categories"] == list(foul_state.PREV_END)
    text = spec["main_learner"]["categorical"]
    assert "indicator" in text and "No native categorical" in text
    additivity = spec["secondary_analyses"]["D"]["constants"]["additivity_check"]
    assert additivity["tolerance"] == 1e-6 and "fail closed" in additivity["on_failure"]


def test_history_models_separate_recent_foul_from_lags(spec):
    models = spec["secondary_analyses"]["L"]["constants"]["models"]
    assert models["stage5_comparable"] == ["foul_differential", "recent_foul"]
    assert "recent_foul" not in models["lags"] and "lag_1" in models["lags"] and "lag_2" in models["lags"]


def test_crowd_model_has_no_empty_arena_term_and_no_2025_26_fit(spec):
    k = spec["secondary_analyses"]["K"]["constants"]
    assert not any("empty_arena" in term for term in k["terms"])
    assert "2025-26 has no L2M attendance" in k["fit_sets"]
    assert "mostly empty" not in json.dumps(spec)


def test_playoff_gap_is_stated_everywhere(spec):
    gap = foul_spec.PLAYOFF_GAP_2025_26
    for fact in ("60 of the 85", "cut by date", "CLE-DET missing 4", "MIN-SAS 3", "LAL-OKC 1", "NYK-PHI 1",
                 "ends 2026-05-09", "2026-05-10 to 2026-06-13", "25 games in all", "31 of the 60",
                 "completeness_report.md", "accept for now"):
        assert fact in gap
    assert spec["splits"]["coverage_2025_26_playoffs"] == gap
    assert spec["secondary_analyses"]["O"]["constants"]["coverage"] == gap
    assert gap in spec["limits"]
    text = DOC.read_text(encoding="utf-8")
    assert text.count("CLE–DET is missing 4 games") == 1 and "31 of the 60 archived games" in text


def test_declared_claim_is_scoped_and_exposure_is_listed(spec):
    assert "Within foul-predictor-v1" in spec["declared"]
    assert set(spec["prior_exposure"]) >= {"2024-25", "2025-26", "2026-27"}
    text = DOC.read_text(encoding="utf-8")
    assert "Only the development seasons 2020-21 and 2021-22 have been examined" not in text
    assert "**Prior exposure**" in text
    assert "category of the two retrospective test seasons is not re-derived" not in text
    # Stage 3 review LL-1: the lineup audit's recoverable playoff foul counts are listed as exposure everywhere.
    audit = spec["prior_exposure"]["lineup audit, 2022-23 to 2025-26 playoffs"]
    assert "7724afb" in audit and "integer search" in audit and "3 decimals" in audit
    assert "The 2025-26 playoffs have no recorded exposure" not in text and "7724afb" in text
    assert "lineup_audit.csv" in (ROOT / "docs" / "EXPOSURE_INVENTORY.md").read_text(encoding="utf-8")


def test_replay_forbids_every_analysis_module(spec):
    p = spec["secondary_analyses"]["P"]["constants"]
    assert set(p["allowed_whistle_research_imports"]) == {"foul_guard", "foul_lock", "foul_archives",
                                                          "foul_parser, possessions, reconcile"}
    # Stage 3 review F4: the team-foul rules feed main-model and reference columns, so the replay writes its own.
    for name in ("team_fouls", "foul_eval", "foul_analysis", "foul_runner", "foul_spec", "plan_stage5", "foul_state",
                 "foul_features", "foul_seqmodel", "foul_model"):
        assert name in p["forbidden_imports"]
    assert "team-foul, penalty and fouls-to-give" in p["features"]
    assert foul_spec.REPLAY_SCRIPT == "research/foul_predictors_2026_12_11/stage5/independent_replay.py"
    text = DOC.read_text(encoding="utf-8")
    assert "replay/replay.py" not in text and text.count(foul_spec.REPLAY_SCRIPT) >= 2
    assert "not reproduced" in p["on_failure"]
    assert "re-derived from the raw archive events" in p["targets"] and "never from foul_state" in p["targets"]
    assert p["agreement"]["abs_delta_mcfadden_max"] == foul_spec.REPLAY_SKILL_TOLERANCE == 0.002
    assert p["agreement"]["interval_endpoint_abs_diff_max"] == foul_spec.REPLAY_INTERVAL_TOLERANCE == 0.0005
    assert foul_spec.REPLAY_SCRIPT in p["implementation"]


def test_freeze_binds_gatekeepers_and_reads_the_tag(spec):
    freeze = spec["freeze_protocol"]
    bound = " ".join(freeze["bound_at_freeze"])
    for name in ("foul_freeze", "foul_lock", "foul_guard", foul_spec.REPLAY_SCRIPT):
        assert name in bound
    assert "fresh temporary repository" in freeze["verify"] and "mode 'x'" in freeze["single_scoring"]
    assert "Before foul_lock.load_targets" in freeze["single_scoring"]
    assert "go-ahead" in freeze["when"] and "go-ahead" in spec["freeze_timing"]
    assert spec["prospective_protocol"]["function"] == "foul_spec.prospective_state"
    assert spec["lock_phases"]["phase_3"]["locked"] == ["2026-27"]
    phase1 = spec["lock_phases"]["phase_1"]
    assert "bound_repository_paths" in phase1["lifts_when"] and "unpublished_files" in phase1["lifts_when"]
    assert "hash-object --no-filters" in phase1["comparison"]
    # Stage 3 review LL-3/LL-4: foul_lock verifies the tag itself, and a tag checkout is self-sufficient.
    assert "freeze tag is verified" in phase1["lifts_when"]
    tag = spec["lock_phases"]["freeze_tag"]
    assert tag["verified_by"].startswith("foul_lock itself") and foul_spec.FREEZE_MANIFEST in tag["conditions"]
    assert all(path in tag["conditions"] for path in foul_spec.FREEZE_GATEKEEPER_PATHS)
    assert "imported from this checkout's src/whistle_research/foul_freeze.py" in spec["lock_phases"]["phase_2"][
        "lifts_when"]
    assert "evaluates phases 1 and 2 against the verified tag" in spec["prospective_protocol"]["code"]


def test_freeze_has_one_tag_and_pre_freeze_requirements(spec):
    """Stage 3 review F1/LL-5/F3: no re-freeze tag; the dry run and the prospective path come before the freeze."""
    freeze = spec["freeze_protocol"]
    assert "pre_scoring_defects" not in freeze and "-r1" not in json.dumps(spec)
    assert freeze["tag"] == foul_spec.FREEZE_TAG and "no re-freeze" in freeze["single_tag"]
    assert "reported, never fixed by new code" in freeze["after_freeze"]
    dry_run, prospective, prospective_dry_run = freeze["pre_freeze_requirements"]
    assert "dry run" in dry_run and "synthetic test-season tables" in dry_run
    for piece in ("phase 3", "registry", "build path", "foul-predictor-v1.1", "refuses 2026-27"):
        assert piece in prospective
    # v1.1 recheck: the runner's prospective path is a declared dry-run requirement, never claimed as met.
    assert "met by" not in prospective and "neither changes nor verifies the Stage 5 runner" in prospective
    for piece in ("dry run", "prospective_protocol()['runner']", "synthetic verified prospective registry",
                  "foul_lock.SEASONS", "met only when that dry run passes"):
        assert piece in prospective_dry_run
    assert "foul-predictor-v1.1" in spec["prospective_protocol"]["data"]
    scope = spec["amendment_rule"]["scope"]
    assert "lock, data-path" in scope and "bound only because a study module imports it" in scope
    text = DOC.read_text(encoding="utf-8")
    assert "foul-spec-v1-freeze-r1" not in text and "**Before the freeze commit.**" in text


def test_lock_freeze_constants_must_match_the_spec(spec, monkeypatch):
    from whistle_research import foul_lock

    assert foul_lock.FREEZE_TAG == foul_spec.FREEZE_TAG and foul_lock.FREEZE_MANIFEST == foul_spec.FREEZE_MANIFEST
    assert tuple(foul_lock.FREEZE_GATEKEEPER_PATHS) == foul_spec.FREEZE_GATEKEEPER_PATHS
    monkeypatch.setattr(foul_lock, "FREEZE_MANIFEST", "research/elsewhere/freeze_manifest.json")
    with pytest.raises(foul_spec.SpecError, match="freeze tag, gatekeeper paths or manifest path"):
        foul_spec.specification()


def test_new_streams_do_not_move_existing_subset_indices(spec):
    assert foul_spec.SUBSETS.index("playoffs") == 8
    for era in ("era_2020_21", "era_2021_22", "era_2022_23_to_shift", "era_post_shift"):
        assert era in foul_spec.SUBSETS and era in foul_spec.SUBSET_DEFINITIONS
    assert spec["seeds"]["streams"]["training_subset_bootstrap"]["entropy"] == "[SEED, 0, 1000+j]"
    assert foul_spec.stream("training_subset_bootstrap", 3) == [foul_spec.SEED, 0, 1003]


def _git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env,
                          text=True).stdout


def test_unpublished_bound_files_compares_every_blob(tmp_path, spec, monkeypatch):
    """Object ids only, against a local bare repository (no network)."""
    from whistle_research import foul_lock

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "repo"
    for rel in foul_spec.bound_paths(spec):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "bound files")
    bare = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(root), str(bare))
    commit = _git(bare, "rev-parse", "main").strip()
    monkeypatch.setattr(foul_lock, "REPO_ROOT", root)
    assert foul_spec.bound_repository_paths(root) == foul_spec.bound_paths(spec)
    assert foul_spec.unpublished_bound_files(bare, commit, root) == []
    rel = "src/whistle_research/foul_crowd.py"
    (root / rel).write_bytes((root / rel).read_bytes() + b"\n# local edit\n")
    problems = foul_lock.unpublished_files(bare, commit, foul_spec.bound_paths(spec))
    assert problems == [f"{rel} (differs from origin/main)"]


def test_bound_repository_files_are_never_gitignored(spec):
    """Phase 1 requires every bound repository file on main, so none may be ignored by git."""
    paths = foul_spec.bound_paths(spec)
    done = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "--no-index", *paths], capture_output=True,
                          text=True)
    assert done.returncode == 1 and done.stdout == "", done.stdout
    assert not any(p.startswith("output/") for p in paths)


# --- Stage 3 final decisions ------------------------------------------------------------------------

def test_streams_are_distinct_and_seeded_from_seed():
    assert foul_spec.stream("primary_bootstrap", 1) == [20261211, 1]
    assert foul_spec.stream("subset_bootstrap", 2, foul_spec.SUBSETS.index("playoffs")) == [20261211, 2, 1008]
    assert foul_spec.stream("early_stopping_holdout") == [20261211, 11]
    assert foul_spec.stream("sequence_batches", 4) == [20261211, 7000, 2, 4]
    samples = {name: foul_spec.stream(name, *([1] * sum(not isinstance(t, int) for t in layout)))
               for name, layout in foul_spec.STREAM_LAYOUT.items()}
    assert len({tuple(v) for v in samples.values()}) == len(samples)
    for bad in (("primary_bootstrap",), ("primary_bootstrap", 1, 2), ("primary_bootstrap", -1), ("nope", 1)):
        with pytest.raises(foul_spec.SpecError):
            foul_spec.stream(*bad)
    assert [foul_spec.holdout_size(n) for n in (2, 9, 15, 2300)] == [1, 1, 2, 230]
    assert len(foul_spec.grid_configurations("hgb")) == 36 and len(foul_spec.grid_configurations("lightgbm")) == 72
    assert foul_spec.grid_configurations("hgb")[0] == {"learning_rate": 0.03, "max_leaf_nodes": 15,
                                                       "min_samples_leaf": 100, "l2_regularization": 0.0}


# Every declared index range (Stage 3 review S8): k = SEASON_INDEX (0 = training / tuning fold), j = subset,
# i = training season, s = learning-curve seed, e = epoch (at most the step-(b) epoch cap).
_INDEX_RANGES = {"k": range(0, 4), "1000+j": range(len(foul_spec.SUBSETS)),
                 "1100+i": range(len(foul_spec.TRAINING_SEASONS)), "s": range(foul_spec.LC_SEEDS),
                 "e": range(foul_spec.SEQUENCE_SEARCH["step_b_max_epochs"])}


def _all_streams():
    for name, layout in foul_spec.STREAM_LAYOUT.items():
        slots = [t for t in layout if not isinstance(t, int)]
        for ix in itertools.product(*(_INDEX_RANGES[t] for t in slots)):
            if name == "primary_bootstrap" and ix[0] == 0:
                continue                                         # k >= 1: test and prospective seasons only
            yield name, ix, foul_spec.stream(name, *ix)


def test_streams_give_distinct_generator_states():
    """numpy pads a short entropy list with zeros ([SEED, x] == [SEED, x, 0]), so compare generator states, not
    lists, over every declared index. The one intended identity: training_subset_bootstrap(j) is
    subset_bootstrap(0, j)."""
    import numpy as np

    seen = {}
    for name, ix, entropy in _all_streams():
        state = tuple(np.random.SeedSequence(entropy).generate_state(8).tolist())
        seen.setdefault(state, []).append((name, ix))
    collisions = [users for users in seen.values() if len(users) > 1]
    intended = [users for users in collisions
                if sorted(n for n, _ in users) == ["subset_bootstrap", "training_subset_bootstrap"]
                and len({ix[-1] for _, ix in users}) == 1]
    assert collisions == intended, [c for c in collisions if c not in intended]
    assert len(intended) == len(foul_spec.SUBSETS)
    # The padding the test guards against is real.
    assert (np.random.SeedSequence([foul_spec.SEED, 11]).generate_state(4).tolist()
            == np.random.SeedSequence([foul_spec.SEED, 11, 0]).generate_state(4).tolist())


def test_calibration_fit_recovers_the_era_adjusted_map():
    """Stage 3 review S2: y ~ a + c * era_2024b + b * logit(p); the decision uses b, the map a and b (c dropped)."""
    import numpy as np

    rng = np.random.default_rng(7)
    n = 200_000
    p = rng.uniform(0.05, 0.4, n)
    era = (rng.uniform(size=n) < 0.45).astype(float)
    a, c, b = -0.05, -0.12, 0.8
    logit = np.log(p) - np.log1p(-p)
    y = (rng.uniform(size=n) < 1 / (1 + np.exp(-(a + c * era + b * logit)))).astype(float)
    fa, fc, fb = foul_spec.calibration_fit(y, p, era)
    assert abs(fa - a) < 0.03 and abs(fc - c) < 0.03 and abs(fb - b) < 0.03
    assert foul_spec.needs_platt(fb) and not foul_spec.needs_platt(0.9) and not foul_spec.needs_platt(1.1)
    mapped = foul_spec.platt_map(p, fa, fb)
    expected = 1 / (1 + np.exp(-(fa + fb * logit)))
    assert np.allclose(mapped, np.clip(expected, foul_spec.CLIP, 1 - foul_spec.CLIP))
    assert np.allclose(foul_spec.platt_map([0.0, 1.0], 0.0, 1.0), [foul_spec.CLIP, 1 - foul_spec.CLIP],
                       rtol=1e-9, atol=0)
    # Without the era term the slope fit absorbs the level shift differently; with it, a constant era fails closed.
    with pytest.raises(foul_spec.SpecError, match="constant"):
        foul_spec.calibration_fit(y, p, np.zeros(n))
    with pytest.raises(foul_spec.SpecError, match="0/1"):
        foul_spec.calibration_fit(y * 2, p, era)
    rule = foul_spec.main_learner()["calibration"]
    assert "a + c * era_2024b + b * logit(p)" in rule["statistic"] and "c dropped" in rule["rule"]
    assert "45.3%" in rule["statistic"] and "decide nothing" in rule["descriptive"]


def test_pd_grid_never_evaluates_missing():
    """Stage 3 review S3: scikit-learn's own grid includes NaN; foul_spec.pd_grid uses non-missing values only."""
    import numpy as np

    rng = np.random.default_rng(3)
    v = rng.normal(size=10_000)
    v[rng.uniform(size=v.size) < 0.2] = np.nan                  # 20% missing, continuous
    grid = foul_spec.pd_grid(v)
    known = v[~np.isnan(v)]
    assert len(grid) == 20 and np.isfinite(grid).all()
    assert np.allclose([grid[0], grid[-1]], np.quantile(known, foul_spec.PD_PERCENTILES))
    low = np.array([0, 1, 2, 3, np.nan, 2, 1, -4], dtype=float)  # fewer than 20 distinct values
    assert foul_spec.pd_grid(low) == [-4.0, 0.0, 1.0, 2.0, 3.0]
    spiky = np.concatenate([np.zeros(9_700), np.linspace(1, 50, 300), [np.nan] * 50])  # q05 == q95
    spiky_grid = foul_spec.pd_grid(spiky)
    assert 1 < len(spiky_grid) <= 20 and np.isfinite(spiky_grid).all() and spiky_grid[-1] == 50.0
    with pytest.raises(foul_spec.SpecError):
        foul_spec.pd_grid([np.nan, np.nan])
    e = foul_spec.secondary_analyses()["E"]["constants"]
    assert "foul_spec.pd_grid" in e["grid"] and "custom_values" in e["kind"] and "never part of" in e[
        "missing_point"]
    i = foul_spec.secondary_analyses()["I"]["constants"]
    assert "E sample" in i["pdp_rows"] and "computed on those filtered rows" in i["pdp_rows"]
    d = foul_spec.secondary_analyses()["D"]["constants"]
    assert "off-diagonal pairs only" in d["pair_ranking"] and "excluded from the top-5" in d["pair_ranking"]
    assert "|Phi_ijk + Phi_ikj|" in d["pair_statistic"] and "prev_end is one" in d["pair_statistic"]


def test_learner_and_thread_settings(spec):
    assert foul_spec.THREADS == 8
    assert foul_spec.LIGHTGBM_FIXED["num_threads"] == 8 and foul_spec.LIGHTGBM_FIXED["deterministic"] is True
    assert foul_spec.HGB_FIXED["random_state"] == foul_spec.LIGHTGBM_FIXED["seed"] == foul_spec.SEED
    assert "sklearn/.dylibs" in spec["environment"]["lightgbm_openmp"]
    assert "nothing is downloaded" in spec["environment"]["lightgbm_openmp"]
    learner = spec["main_learner"]
    assert "refit on ALL tuning-fold training rows" in learner["tuning_score"]
    assert "out-of-fold on training seasons only" in learner["calibration"]["statistic"]


def test_sequence_models_match_the_decisions(spec):
    seq = spec["sequence_models"]
    assert seq["grid"] == {"k": [50, 100, 200], "layers": [1, 2], "hidden": [64, 128]}
    assert "each (head, architecture) separately" in seq["search"]["unit"]
    assert "whole held-out tuning-fold training games" in seq["search"]["early_stopping"]
    assert seq["final_networks"] == ["seq_only_gru", "seq_only_transformer", "nn_features", "nn_fused_gru",
                                     "nn_fused_transformer"]
    assert seq["device"].startswith("training on MPS") and "CPU" in seq["device"]
    assert "torch.manual_seed(SEED)" in seq["determinism"]


def test_referee_model_uses_an_exact_offset(spec):
    j = spec["secondary_analyses"]["J"]["constants"]
    vc = j["variance_component"]
    assert "Laplace" in vc["fit"] and "offset entered exactly" in vc["fit"]
    assert "profile-likelihood" in vc["interval"] and "cross-check" in vc["cross_check"]
    assert "free covariate" not in json.dumps(j) and "deviation" not in j
    assert "crew_defense_bias" in j["feature_columns_used"] and "crew_defense_bias_pbp" in j["feature_columns_used"]


def test_crew_rule_is_the_owner_rule(spec, monkeypatch):
    from whistle_research import foul_features

    rule = spec["crew_rule"]
    assert "assignments.csv" in rule["current_game"] and "exactly 3 officials" in rule["current_game"]
    assert "box-score file is never used" in rule["current_game"] and "0.9931" in rule["availability"]
    assert "15 of the 7,712" in rule["remaining_limit"]
    # Stage 3 review F7/F9: the real causes, the attribution of the >3 rule, and v1's alias and history choices.
    assert "a 4th official" in rule["remaining_limit"] and "No play-by-play game has fewer than 3" in rule[
        "remaining_limit"]
    assert "all three officials appear" not in json.dumps(spec)
    assert "fewer than 3 officials -> unknown is the owner's rule" in rule["unknown_rule"]
    assert "26672 -> 1630886" in rule["aliases"] and "league prior" in rule["aliases"]
    assert "included games only" in rule["history_games"]
    assert any(rule["aliases"] in item for item in spec["limits"])
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    for stale in ("Open for the owner: further id aliases", "Open for the owner: one crew definition",
                  "Open for the owner:** whether player, team and referee history"):
        assert stale not in decisions, stale
    assert "alias" in DOC.read_text(encoding="utf-8")
    assert spec["feature_binding"]["declarations"]["crew_rule"] == foul_features.CURRENT_CREW_RULE
    monkeypatch.setattr(foul_features, "pregame_crews", lambda meta: {}, raising=False)
    with pytest.raises(foul_spec.SpecError, match="crew rule"):
        foul_spec.specification()


def test_history_group_holds_recent_foul_and_lags(spec, monkeypatch):
    from whistle_research import foul_features

    groups = dict((g, c) for g, c in spec["feature_binding"]["declarations"]["group_map"])
    assert groups["history_lags"] == ["recent_foul", *(f"lag_{j}" for j in range(1, 11))]
    assert "recent_foul" not in spec["feature_binding"]["declarations"]["main_tree_features"]
    altered = dict(foul_features.FEATURE_GROUPS)
    altered["history_lags"] = tuple(f"lag_{j}" for j in range(1, 11))
    monkeypatch.setattr(foul_features, "FEATURE_GROUPS", altered)
    with pytest.raises(foul_spec.SpecError, match="history group"):
        foul_spec.specification()


def test_stage2_report_must_match_the_feature_declarations(bound_copy, spec):
    binding = spec["stage2_binding"]
    assert set(binding["files_sha256"]) == set(foul_spec.STAGE2_FILES)
    assert binding["authoritative_runs"][-3:] == ["output/foul-study/stage2/features_v5",
                                                  "output/foul-study/stage2/report_v5",
                                                  "output/foul-study/stage2/dev_sanity_v5"]
    assert "features_v5/receipt.json" in binding["rule"] and "3 decimals" in binding["lineup_audit_rule"]
    # Stage 3 review LL-1: a protected fouler/drawer rate published finer than 3 decimals fails closed.
    audit = f"{foul_spec.STAGE2_DIR}/lineup_audit.csv"

    def finer(data: bytes) -> bytes:
        lines = data.decode().split("\n")
        header = lines[0].split(",")
        column = header.index("prefix_fouler_in_def_lineup_rate")
        for i, line in enumerate(lines[1:], 1):
            cells = line.split(",")
            if len(cells) == len(header) and cells[0] == "2024-25":
                cells[column] = "0.5"
                cells[column] += "0001"                     # a synthetic value: 5 decimals
                lines[i] = ",".join(cells)
                break
        return "\n".join(lines).encode()

    for mutate, match in ((finer, "finer than 3 decimals"),
                          (lambda b: b.replace(b"prefix_window_sides_checked", b"window_sides", 1), "LINEUP_AUDIT")):
        path, original = _mutated(bound_copy, audit, mutate)
        try:
            with pytest.raises(foul_spec.SpecError, match=match):
                foul_spec.specification(bound_copy)
        finally:
            path.write_bytes(original)
    coverage = f"{foul_spec.STAGE2_DIR}/feature_coverage.csv"
    for mutate, match in ((lambda b: b.replace(b",game_flow,", b",history_lags,", 1), "not in group"),
                          (lambda b: b.replace(b"\nclock,", b"\nclockx,", 1), "not in group"),
                          (lambda b: b.rsplit(b"\n", 2)[0] + b"\n", "exactly the reportable")):
        path, original = _mutated(bound_copy, coverage, mutate)
        try:
            with pytest.raises(foul_spec.SpecError, match=match):
                foul_spec.specification(bound_copy)
        finally:
            path.write_bytes(original)
    path, original = _mutated(bound_copy, f"{foul_spec.STAGE2_DIR}/alignment.json",
                              lambda b: b.replace(b'"ok": true', b'"ok": false'))
    try:
        with pytest.raises(foul_spec.SpecError, match="alignment.json"):
            foul_spec.specification(bound_copy)
    finally:
        path.write_bytes(original)


def test_unresolved_markers_are_refused(bound_copy):
    rel = foul_spec.SPEC_DOC
    for marker in (b"TODO: decide", b"TBD", b"an open decision for the owner"):
        path, original = _mutated(bound_copy, rel, lambda b: b + b"\n" + marker + b"\n")
        try:
            assert any("unresolved markers" in p for p in foul_spec.check(rel, root=bound_copy)), marker
        finally:
            path.write_bytes(original)


def test_2025_26_gap_is_stated_where_test_2_appears(spec):
    gap = foul_spec.PLAYOFF_GAP_2025_26
    assert spec["primary_analysis"]["test_2_coverage"] == gap
    text = DOC.read_text(encoding="utf-8")
    for section in ("### Structured restatement", "## 5. Splits", "## 8. Primary analysis", "### O. ",
                    "## 15. Limits"):
        body = text[text.index(section):]
        body = body[:body.index("\n## ", 5) if "\n## " in body[5:] else len(body)]
        for fact in ("CLE–DET", "MIN–SAS 3", "LAL–OKC 1", "NYK–PHI 1", "2026-05-09", "2026-05-10", "not by outcome"):
            assert fact in body, (section, fact)
