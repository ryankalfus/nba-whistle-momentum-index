"""Stage 6 results ingest: hash-verified bundle from the Stage 5 layout, and the paper, artifact and explorer reading it.

Every test runs on the sealed synthetic fixture (tests/v2/foul_results_fixture.py): synthetic runner results with
fictitious far-future season labels, so no synthetic number ever sits beside a real season label. Nothing here reads a
protected season or a legacy outcome file.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import foul_results_fixture as fx  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
STAGE6 = ROOT / "research" / "foul_predictors_2026_12_11" / "stage6"
PAPER = ROOT / "docs" / "paper" / "FOUL_PAPER.md"


def _module(path: Path, name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ingest():
    return fx.ingest_module()


@pytest.fixture(scope="module")
def artifact():
    return _module(STAGE6 / "artifact" / "build_artifact.py", "foul_build_artifact_ingest_test")


@pytest.fixture(scope="module")
def exporter():
    return _module(ROOT / "scripts" / "export_predictor_site.py", "foul_export_predictor_ingest_test")


@pytest.fixture()
def layout(tmp_path):
    return fx.build(tmp_path / "layout")


def _fiction(artifact_module, ingest_module):
    note = ingest_module.CONTRACT["coverage_notes"][ingest_module.CONTRACT["test_seasons"][-1]]
    return {"test_seasons": fx.TEST, "declared_coverage": {fx.TEST[1]: note}}


def _edit_json(path: Path, edit, *, runner=True) -> str:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    edit(obj)
    return fx.write_json(Path(path), obj, runner=runner)


def _set_ledger(paths, edit):
    _edit_json(paths["ledger"], lambda led: edit(led["entries"]))
    fx.commit_ledger(paths)


# ------------------------------------------------------------------------------------------- the happy path

def test_ingest_verifies_every_file_and_writes_one_deterministic_bundle(layout, ingest, tmp_path):
    _, results = fx.run_ingest(layout)
    assert results["schema"] == ingest.RESULTS_SCHEMA and results["meta"]["sample"] is False
    assert results["bar"]["decision"] == "useful"
    assert [r["season"] for r in results["bar"]["seasons"]] == list(fx.TEST)
    bundle = results["bundle"]
    assert bundle["kind"] == "study" and bundle["replay"]["agreement"] == "reproduced"
    # Every runner output file is an input with the sha256 its ledger entry records.
    ledger = json.loads(layout["ledger"].read_text(encoding="utf-8"))
    recorded = {(e["season"], rel): sha for e in ledger["entries"] if e["event"] == "scoring_completed"
                for rel, sha in e["output_files"].items()}
    seen = {(i["role"].split(":", 1)[1], i["path"]): i["sha256"] for i in bundle["inputs"]
            if i["role"].startswith("runner:") and i["path"] != "receipt.json"}
    assert seen == recorded
    roles = {i["role"] for i in bundle["inputs"]}
    assert {"freeze_manifest", "results_ledger", "decision", "metadata", *(f"replay:{s}" for s in fx.TEST)} <= roles
    assert [g["game_id"] for g in bundle["games"]] == fx.game_ids(fx.TEST[0]) + fx.game_ids(fx.TEST[1])
    assert set(bundle["predictions"]) == set(fx.TEST)
    one = ingest.write_bundle(results, tmp_path / "b1")
    _, again = fx.run_ingest(layout)
    two = ingest.write_bundle(again, tmp_path / "b2")
    assert (one / "results.json").read_bytes() == (two / "results.json").read_bytes()
    data, loaded = ingest.verify_bundle(one)
    assert loaded == json.loads(data) and loaded["bar"] == results["bar"]
    with pytest.raises(ingest.IngestError, match="already exists"):
        ingest.write_bundle(results, one)


def test_bundle_sections_follow_the_runner_results(layout):
    _, R = fx.run_ingest(layout)
    src = fx.source()["seasons"]
    for row in R["bar"]["seasons"]:
        bar = src[row["season"]]["steps"]["primary"]["bar"]
        assert row["mcfadden"] == bar["skill"] and row["delta_logloss_ci95"] == bar["delta_interval_95"]
        assert row["possessions"] == bar["rows"] and row["mcfadden_reference"] == bar["reference_skill"]
    assert [r["group"] for r in R["ablation"]["rows"]] == list(fx.ingest_module().MAIN_GROUPS)
    assert {(p["model"], p["versus"]) for p in R["models"]["paired"]} == set(fx.ingest_module().PAIRED)
    assert R["crowd"]["l2m_fits"][0]["season"] is None and R["crowd"]["l2m_fits"][-1].get("missing")
    assert R["playoffs_descriptive"]["label"].startswith(fx.TEST[1])
    assert R["model"] == {"family": "LightGBM", "config": fx.source()["manifest"]["main_model"]["params"],
                          "best_iteration": fx.source()["manifest"]["main_model"]["n_iter"], "tuning_season": fx.TUNING,
                          "tuning_logloss": None, "tuning_calibration_slope":
                              fx.source()["manifest"]["main_model"]["calibration_decision"]["b"],
                          "platt_applied": False}


# ------------------------------------------------------------------------------------------- fail closed

def _tamper_step(paths):
    path = paths["seasons"][fx.TEST[0]] / "analysis_A" / "result.json"
    path.write_bytes(path.read_bytes().replace(b'"group"', b'"group" ', 1))


def _extra_file(paths):
    (paths["seasons"][fx.TEST[1]] / "notes.txt").write_text("added later", encoding="utf-8")


def _missing_file(paths):
    (paths["seasons"][fx.TEST[0]] / "analysis_C" / "result.json").unlink()


def _receipt_bytes(paths):
    path = paths["seasons"][fx.TEST[0]] / "receipt.json"
    path.write_bytes(path.read_bytes() + b" ")


def _receipt_other_season(paths):
    fx.reseal_receipt(paths, fx.TEST[0], lambda r: r.update(season=fx.TEST[1]))


def _receipt_other_freeze(paths):
    fx.reseal_receipt(paths, fx.TEST[0], lambda r: r["freeze"].update(tag_commit="ab" * 20))


def _receipt_integrity(paths):
    fx.reseal_receipt(paths, fx.TEST[1], lambda r: r.update(integrity_problems=["a bound module changed"]))


def _second_scoring(paths):
    def edit(entries):
        entries.append({**next(e for e in entries if e["event"] == "scoring_started"), "attempt_id": "f" * 32})
    _set_ledger(paths, edit)


def _invalid_status(paths):
    def edit(entries):
        for e in entries:
            if e["event"] == "scoring_completed" and e["season"] == fx.TEST[0]:
                e["status"] = "invalid"
    _set_ledger(paths, edit)


def _manifest_changed(paths):
    _edit_json(paths["manifest"], lambda m: m["libraries"].update(numpy="0.0.0"))


def _decision_bytes(paths):
    _edit_json(paths["decision"] / "decision.json", lambda d: d["decision"].update(category="unsupported"))


def _decision_forged(paths):
    sha = _edit_json(paths["decision"] / "decision.json", lambda d: d["decision"].update(category="unsupported"))

    def edit(entries):
        for e in entries:
            if e["event"] == "decision_recorded":
                e["decision_sha256"] = sha
    _set_ledger(paths, edit)


def _replay_other_script(paths):
    _edit_json(paths["replays"][fx.TEST[0]] / "replay_receipt.json",
               lambda r: r["module_sha256"].update({"replay.py": "99" * 32}), runner=False)


def _replay_unrecorded_runner_file(paths):
    _edit_json(paths["replays"][fx.TEST[0]] / "replay_receipt.json",
               lambda r: r["inputs"]["runner_results"][0].update(sha256="98" * 32), runner=False)


def _replay_broken_chain(paths):
    _edit_json(paths["replays"][fx.TEST[1]] / "replay_receipt.json",
               lambda r: r["inputs"]["prior_receipt"].update(sha256="97" * 32), runner=False)


def _replay_other_freeze(paths):
    _edit_json(paths["replays"][fx.TEST[1]] / "replay_receipt.json",
               lambda r: r["final_preconditions"].update(tag_commit="ab" * 20), runner=False)


def _replay_decision_lie(paths):
    _edit_json(paths["replays"][fx.TEST[1]] / "replay_receipt.json",
               lambda r: r["comparison"]["decision"].update(same=False), runner=False)


def _metadata_changed(paths):
    with open(paths["metadata"], "a", encoding="utf-8") as stream:
        stream.write("9990000099,2099-00,regular_season,2099-12-01,HHH,AAA\n")


def _spec_line(paths):
    paths["spec_doc"].write_text("spec_sha256: " + "11" * 32 + "\n", encoding="utf-8")


@pytest.mark.parametrize("tamper, message", [
    (_tamper_step, "but results ledger scoring_completed"),
    (_extra_file, "unrecorded"),
    (_missing_file, "missing"),
    (_receipt_bytes, "receipt_sha256"),
    (_receipt_other_season, "receipt season"),
    (_receipt_other_freeze, "receipt freeze.tag_commit"),
    (_receipt_integrity, "integrity problems"),
    (_second_scoring, "exactly one started and one completed"),
    (_invalid_status, "marked invalid"),
    (_manifest_changed, "another freeze manifest"),
    (_decision_bytes, "decision_sha256"),
    (_decision_forged, "decision.json) has a sha256 the ledger does not record"),
    (_replay_other_script, "replay script's sha256"),
    (_replay_unrecorded_runner_file, "the ledger does not record"),
    (_replay_broken_chain, "prior receipt"),
    (_replay_other_freeze, "another freeze or script"),
    (_replay_decision_lie, "decision comparison"),
    (_metadata_changed, "inputs.metadata"),
    (_spec_line, "spec hash line"),
], ids=lambda v: v.__name__.strip("_") if callable(v) else None)
def test_ingest_fails_closed(layout, ingest, tamper, message):
    tamper(layout)
    with pytest.raises(ingest.IngestError, match=re.escape(message)):
        fx.run_ingest(layout)


def test_missing_inputs_and_replays_are_refused(layout, ingest):
    with pytest.raises(ingest.IngestError, match="runner directories are required"):
        fx.run_ingest(layout, seasons={fx.TEST[0]: layout["seasons"][fx.TEST[0]]})
    with pytest.raises(ingest.IngestError, match="exactly one --replay or --replay-missing"):
        fx.run_ingest(layout, replays={fx.TEST[0]: layout["replays"][fx.TEST[0]]})
    with pytest.raises(ingest.IngestError, match="needs a reason"):
        fx.run_ingest(layout, replays={fx.TEST[0]: layout["replays"][fx.TEST[0]]}, replay_missing={fx.TEST[1]: " "})
    with pytest.raises(ingest.IngestError, match="reads no metadata"):
        ingest.verify_inputs(ledger=layout["ledger"], manifest=layout["manifest"], seasons=layout["seasons"],
                             decision=layout["decision"], replays=layout["replays"], metadata=layout["metadata"],
                             declared=fx.declared(ingest), synthetic=True)


def test_forged_decision_is_refused_by_the_recomputed_rule(layout, ingest):
    _decision_forged(layout)
    with pytest.raises(ingest.IngestError, match="the approved rule on the verified primary results gives"):
        fx.run_ingest(layout, replays={}, replay_missing={s: "not run in this test" for s in fx.TEST})


def test_replay_disagreement_is_reported_and_an_inconsistent_verdict_refused(tmp_path, ingest):
    _, results = fx.run_ingest(fx.build(tmp_path / "off", replay_delta=0.01))
    assert results["bundle"]["replay"]["agreement"] == "not reproduced"
    assert all(d["status"] == "not reproduced" for d in results["bundle"]["replay"]["seasons"].values())
    with pytest.raises(ingest.IngestError, match="own agreement verdict"):
        fx.run_ingest(fx.build(tmp_path / "lie", replay_delta=0.01, replay_ok=True))
    _, within = fx.run_ingest(fx.build(tmp_path / "edge", replay_delta=0.002))
    assert within["bundle"]["replay"]["agreement"] == "reproduced"


def test_missing_replay_is_declared_and_shown_as_withheld(layout):
    _, R = fx.run_ingest(layout, replays={}, replay_missing={s: "the archives were unavailable" for s in fx.TEST})
    assert R["replay"]["decision_replay"] == "withheld"
    assert all(r["withheld"].startswith("replay not run") for r in R["replay"]["seasons"])
    assert R["bundle"]["replay"]["agreement"] == "not run"


def test_aborted_season_withholds_its_comparison(layout, ingest, artifact):
    season = fx.TEST[1]

    def edit(entries):
        for e in entries:
            if e["event"] == "scoring_completed" and e["season"] == season:
                e.update(status="aborted", error="KeyboardInterrupt: killed")
                e.pop("receipt_sha256")
    _set_ledger(layout, edit)
    sha = _edit_json(layout["decision"] / "decision.json",
                     lambda d: d.update(decision={"category": "withheld", "label": "withheld"}))

    def decision(entries):
        for e in entries:
            if e["event"] == "decision_recorded":
                e["decision_sha256"] = sha
    _set_ledger(layout, decision)
    _, R = fx.run_ingest(layout, replays={fx.TEST[0]: layout["replays"][fx.TEST[0]]},
                         replay_missing={season: "the scoring was aborted"})
    row = next(r for r in R["bar"]["seasons"] if r["season"] == season)
    assert row["withheld"].startswith("KeyboardInterrupt") and R["bar"]["decision"] == "withheld"
    assert "playoffs" in R["meta"]["withheld_sections"]
    # Every other section names the aborted season with its reason, and keeps the other season's values.
    assert all("KeyboardInterrupt" in per[season] for per in R["meta"]["withheld_seasons"].values())
    assert R["bundle"]["replay"]["agreement"] == "incomplete"
    artifact.validate(json.loads(json.dumps(R)), **_fiction(artifact, ingest))


# ------------------------------------------------------------------------------------------- synthetic dry runs

def test_synthetic_bundle_carries_no_season_label_and_never_enters_the_paper(layout, ingest, artifact, tmp_path):
    _, R = fx.run_ingest(layout, synthetic=True)
    assert R["meta"]["sample"] is True and R["bundle"]["kind"] == "synthetic-dry-run"
    assert R["seasons"]["test"] == ["Test A", "Test B"] and R["bundle"]["games"] is None
    assert not [s for _, s in ingest.walk_strings(R) if re.search(r"(?<![\d-])\d{4}-\d{2}(?![\d-])", s)]
    bundle = ingest.write_bundle(R, tmp_path / "bundle")
    raw, loaded = artifact.load_bundle(bundle)
    page = artifact.render(loaded, input_bytes=raw, template=artifact.TEMPLATE.read_text(encoding="utf-8"))
    assert artifact.SAMPLE_LABEL in page and "hash-verified Stage 5 files" in page
    assert ingest.main(["render-paper", "--bundle", str(bundle), "--in-place"]) == 2
    assert ingest.main(["render-paper", "--bundle", str(bundle), "--check"]) == 2
    out = tmp_path / "paper.md"
    assert ingest.main(["render-paper", "--bundle", str(bundle), "--output", str(out)]) == 0
    assert "| Test A | " in out.read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------- consumers

def test_artifact_accepts_a_real_bundle_and_refuses_real_results_without_one(layout, ingest, artifact):
    _, R = fx.run_ingest(layout)
    fiction = _fiction(artifact, ingest)
    facts = artifact.validate(json.loads(json.dumps(R)), **fiction)
    assert facts["decision"] == "useful" and facts["sample"] is False
    bare = json.loads(json.dumps(R))
    del bare["bundle"]
    with pytest.raises(artifact.ResultsError, match="results bundle"):
        artifact.validate(bare, **fiction)
    forged = json.loads(json.dumps(R))
    forged["provenance"]["receipts"][0]["receipt_sha256"] = "ab" * 32
    with pytest.raises(artifact.ResultsError, match="not a verified bundle input"):
        artifact.validate(forged, **fiction)


def test_bundle_tampering_is_refused_by_every_consumer(layout, ingest, artifact, exporter, tmp_path):
    _, R = fx.run_ingest(layout)
    bundle = ingest.write_bundle(R, tmp_path / "bundle")
    results = bundle / "results.json"
    results.write_bytes(results.read_bytes().replace(b'"useful"', b'"unsupported"', 1))
    with pytest.raises(ingest.IngestError, match="does not match"):
        ingest.verify_bundle(bundle)
    with pytest.raises(artifact.ResultsError, match="does not match"):
        artifact.load_bundle(bundle)
    with pytest.raises(exporter.ExportRefused, match="does not match"):
        exporter.read_bundle(bundle)
    assert ingest.main(["verify", str(bundle)]) == 2


def test_explorer_reads_the_bundle_and_checked_predictions(layout, ingest, exporter, tmp_path, monkeypatch):
    _, R = fx.run_ingest(layout)
    bundle = ingest.write_bundle(R, tmp_path / "bundle")
    results, records = exporter.read_bundle(bundle, repo=layout["repo"])
    frames = {}
    for season in fx.TEST:
        frames[season], record = exporter.read_predictions(layout["seasons"][season] / "predictions.pkl", season,
                                                           results["bundle"]["predictions"][season])
        records.append(record)
    summary, timelines, kind, generator = exporter.bundle_summary(results, frames)
    assert kind == "study" and generator is None and summary["bar"]["decision"] == "useful"
    assert len(timelines) == 2 * fx.GAMES_PER_SEASON
    first = timelines[fx.game_ids(fx.TEST[0])[0]]["possessions"][0]
    assert first["period"] is None and first["foul"] is None and 0 < first["p_model"] < 1
    game = next(g for g in summary["games"] if g["game_id"] == fx.game_ids(fx.TEST[0])[0])
    assert game["home"] == "HHH" and game["date"].startswith(fx.TEST[0][:4])

    class Lock:  # stub: the fictitious seasons are readable; no git, no network
        @staticmethod
        def summarize_guard(seasons):
            return type("Guard", (), {"state": {"lock_version": "stub", "phase_in_force": None}})()
    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: results["seasons"]["coverage_notes"][fx.TEST[1]]})
    payload, timelines = exporter.build_payload(summary, timelines, kind, list(fx.TEST), records, generator,
                                                lock_module=Lock)
    assert payload["data_kind"] == "study" and payload["bar"]["decision"] == "useful"
    assert {f["role"] for f in payload["input_files"]} >= {"results bundle", f"runner predictions ({fx.TEST[0]})"}
    # A predictions file whose sha256 differs from the bundle's record is refused before it is unpickled.
    other = tmp_path / "other.pkl"
    other.write_bytes((layout["seasons"][fx.TEST[1]] / "predictions.pkl").read_bytes())
    with pytest.raises(exporter.ExportRefused, match="differs from the bundle"):
        exporter.read_predictions(other, fx.TEST[0], results["bundle"]["predictions"][fx.TEST[0]])


def test_explorer_exports_a_synthetic_bundle_as_a_sample(layout, ingest, exporter, tmp_path):
    _, R = fx.run_ingest(layout, synthetic=True)
    bundle = ingest.write_bundle(R, tmp_path / "bundle")
    out = tmp_path / "site"
    code = exporter.main(["--results-bundle", str(bundle), "--predictions",
                          f"Test A={layout['seasons'][fx.TEST[0]] / 'predictions.pkl'}", "--output", str(out)])
    assert code == 0
    data = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert data["data_kind"] == "synthetic" and data["seasons"] == ["Sample"] and "bar" not in data
    assert data["generator"]["source"] == "results-bundle" and len(data["games"]) == fx.GAMES_PER_SEASON
    assert not re.search(r"(?<![\d-])\d{4}-\d{2}(?![\d-])", (out / "data.json").read_text(encoding="utf-8")
                         .replace(data["exporter"]["script_sha256"], ""))


# ------------------------------------------------------------------------------------------- paper

def test_paper_generated_blocks_are_current(ingest):
    """The committed paper's blocks equal what render-paper writes from the paper's own state: placeholders while no
    block names a bundle, else the committed bundle the blocks name (so the results PR keeps this test unchanged)."""
    text = PAPER.read_text(encoding="utf-8")
    assert ingest.expected_paper(text) == text
    blocks = dict(ingest.BLOCK.findall(text))
    assert set(blocks) == set(ingest.paper_blocks(None))
    if ingest.paper_source(text) is None:
        for name, body in blocks.items():
            assert "[PLACEHOLDER]" in body, name
            cells = [c for line in body.splitlines() if line.startswith("| ") and not line.startswith("| Season |")
                     for c in line.split("|")[2:]]
            assert not [c for c in cells if re.search(r"\d\.\d", c)], name   # no number in a placeholder block
    else:
        assert all("[PLACEHOLDER]" not in body for body in blocks.values())


def test_paper_check_follows_the_bundle_the_paper_names(layout, ingest, tmp_path):
    _, R = fx.run_ingest(layout)
    root = tmp_path / "repo"
    bundle = ingest.write_bundle(R, root / "results_bundle")
    source = {"path": "results_bundle", "sha256": ingest.sha256_bytes((bundle / "results.json").read_bytes())}
    text = ingest.render_paper(PAPER.read_text(encoding="utf-8"), ingest.paper_blocks(R, source=source))
    assert ingest.paper_source(text) == source
    assert ingest.expected_paper(text, root=root) == text
    first = next(r for r in R["bar"]["seasons"])
    edited = text.replace(f"| {first['season']} | {ingest.fint(first['games'])} |",
                          f"| {first['season']} | {ingest.fint(first['games'] + 1)} |", 1)
    assert edited != text and ingest.expected_paper(edited, root=root) != edited   # a hand edit is caught
    with pytest.raises(ingest.IngestError, match="another results.json sha256"):
        ingest.expected_paper(text.replace(source["sha256"], "0" * 64), root=root)
    with pytest.raises(ingest.IngestError, match="outside the repository"):
        ingest.expected_paper(text.replace("`results_bundle`", "`../elsewhere`"), root=root)


def test_paper_render_from_a_bundle_fills_every_block(layout, ingest):
    _, R = fx.run_ingest(layout)
    rendered = ingest.render_paper(PAPER.read_text(encoding="utf-8"), ingest.paper_blocks(R))
    blocks = dict(ingest.BLOCK.findall(rendered))
    assert all("[PLACEHOLDER]" not in body for body in blocks.values())
    assert "**Decision category (approved bar, both test seasons): useful.**" in blocks["primary_result"]
    assert "**Agreement: reproduced.**" in blocks["replay"]
    with pytest.raises(ingest.IngestError, match="generated blocks"):
        ingest.render_paper("no blocks here", ingest.paper_blocks(R))


# ------------------------------------------------------------------------------------------- review fixes (Stage 6 prep)

def _season_marked(body: str, season: str) -> bool:
    """Some table marks ``season`` as withheld: a row naming the season, or the season's column, says "withheld"."""
    tables, current = [], []
    for line in body.splitlines() + [""]:
        if line.startswith("|"):
            current.append([c.strip() for c in line.strip("|").split("|")])
        elif current:
            tables.append(current)
            current = []
    for head, _, *rows in tables:
        if season in head:
            col = head.index(season)
            if any(len(r) > col and r[col].startswith("withheld") for r in rows):
                return True
        if any(any(season in c for c in r) and any(c.startswith("withheld") for c in r) for r in rows):
            return True
    return False


def test_every_result_block_carries_the_coverage_note(layout, ingest):
    """Spec section 8: Test 2 carries the 2025-26 playoff coverage note wherever it is reported (SCI-1)."""
    _, R = fx.run_ingest(layout)
    note = R["seasons"]["coverage_notes"][fx.TEST[1]]
    for blocks, season, text in ((ingest.paper_blocks(R), fx.TEST[1], note),
                                 (ingest.paper_blocks(None), ingest.CONTRACT["test_seasons"][1],
                                  ingest.CONTRACT["coverage_notes"][ingest.CONTRACT["test_seasons"][1]])):
        for name, body in blocks.items():
            if name == "provenance":
                continue
            rows = [line for line in body.splitlines() if line.startswith("|") and season in line]
            assert rows, name
            assert f"**{season} coverage.**" in body and ingest.coverage_first_sentence(text) in body, name
            if name in ingest.FULL_COVERAGE_BLOCKS:
                assert text in body, name


@pytest.mark.parametrize("step, seasons, withheld", [
    ("secondary_metrics", (0,), None), ("analysis_A", (0,), None), ("analysis_A", (0, 1), None),
    ("analysis_C", (1,), "the out-of-fold reference fits were withheld: nonconvergence"),
    ("analysis_D", (1,), None), ("analysis_E", (0,), None), ("analysis_F", (0,), None),
    ("analysis_G", (0, 1), "the out-of-fold reference fits were withheld: nonconvergence"),
    ("analysis_H", (0,), "the frozen y_shooting fit was withheld: nonconvergence"), ("analysis_I", (1,), None),
    ("analysis_J", (0,), None), ("analysis_K", (0,), None), ("analysis_K", (1,), None), ("analysis_L", (1,), None),
    ("analysis_M", (0,), None), ("analysis_N", (1,), None), ("analysis_O", (1,), None),
])
def test_failed_and_withheld_steps_are_reported_with_their_reason(tmp_path, ingest, artifact, step, seasons, withheld):
    """A failed or withheld runner step is reported with the runner's reason in the bundle, under the paper's table
    and in the artifact, and the other season's values stay visible (F2, F3)."""
    paths = fx.build(tmp_path / "layout")
    failed = [fx.TEST[i] for i in seasons]
    for season in failed:
        fx.fail_step(paths, season, step, withheld=withheld)
    reason = withheld or f"synthetic failure of {step}"
    _, R = fx.run_ingest(paths)
    section = {"secondary_metrics": "bar", "analysis_A": "groups", "analysis_C": "groups", "analysis_D": "attribution",
               "analysis_E": "attribution", "analysis_F": "models", "analysis_G": "where", "analysis_H": "types",
               "analysis_I": "players", "analysis_J": "referees", "analysis_K": "crowd", "analysis_L": "history",
               "analysis_M": "learning", "analysis_N": "calibration", "analysis_O": "playoffs"}[step]
    every = R["bundle"]["withheld"]
    for season in failed:
        assert reason in (every["seasons"].get(section) or {}).get(season, ""), (section, every)
    meta = R["meta"]
    whole = section in meta.get("withheld_sections", {})
    assert whole == (step == "analysis_O" or (len(seasons) == 2 and step not in ("analysis_A", "analysis_C")))
    if not whole and section != "attribution":
        assert set(meta["withheld_seasons"][section]) == set(failed)
    block = next(b for b, sec in ingest.BLOCK_SECTIONS.items() if sec == section)
    body = ingest.paper_blocks(R)[block]
    assert reason in body and "None" not in body and "— —" not in body, body
    for season in failed:   # an explicit cell or row for the season, never a silently missing one (E has no table)
        assert step == "analysis_E" or _season_marked(body, season), body
    # The artifact renders the same bundle: the reason is shown, and a one-season failure keeps the other season.
    _, S = fx.run_ingest(paths, synthetic=True)
    page = artifact.render(json.loads(json.dumps(S)), input_bytes=b"{}",
                           template=artifact.TEMPLATE.read_text(encoding="utf-8"))
    label = {fx.TEST[0]: "Test A", fx.TEST[1]: "Test B"}
    shown = [s for s in fx.TEST if s not in failed]
    assert reason.replace("'", "&#x27;") in page
    if not whole:
        assert all(f"{label[s]} results of this section: withheld." in page or section == "attribution"
                   for s in failed)
        section_html = page.split(f'id="{artifact.SECTIONS[[k for k, _ in artifact.SECTIONS].index(section)][0]}"', 1)[1]
        section_html = section_html.split("</section>", 1)[0]
        assert all(label[s] in section_html for s in shown) or not shown


def test_a_replay_run_for_one_season_only_is_incomplete(layout, ingest, artifact, tmp_path):
    """No compared season disagrees: 'incomplete', never 'not reproduced' (F1)."""
    _, R = fx.run_ingest(layout, replays={fx.TEST[0]: layout["replays"][fx.TEST[0]]},
                         replay_missing={fx.TEST[1]: "archives unavailable"})
    detail = R["bundle"]["replay"]
    assert detail["agreement"] == "incomplete" and detail["not_run"] == [fx.TEST[1]]
    assert detail["seasons"] == {fx.TEST[0]: detail["seasons"][fx.TEST[0]], fx.TEST[1]: {"status": "not run",
                                                                                          "reason": "archives unavailable"}}
    assert detail["seasons"][fx.TEST[0]]["status"] == "reproduced"
    assert detail["decision"] == {"replay": None, "runner": "useful", "computed": False, "same": None}
    body = ingest.paper_blocks(R)["replay"]
    assert "**Agreement: incomplete.**" in body and "not computed" in body and "spec §10P" in body
    _, S = fx.run_ingest(layout, synthetic=True, replays={fx.TEST[0]: layout["replays"][fx.TEST[0]]},
                         replay_missing={fx.TEST[1]: "archives unavailable"})
    page = artifact.render(json.loads(json.dumps(S)), input_bytes=b"{}",
                           template=artifact.TEMPLATE.read_text(encoding="utf-8"))
    assert "Replay incomplete" in page and "Not reproduced" not in page


def test_variance_share_at_a_lower_bound_is_not_identified(layout, ingest, artifact):
    """The runner's boundary flags reach the bundle; the share is never printed as a number at the bound (F4)."""
    _, R = fx.run_ingest(layout)
    rows = R["referees"]["variance"]
    assert any(r["game_at_lower_bound"] for r in rows) and all("share_note" in r for r in rows)
    body = ingest.paper_blocks(R)["referees"]
    assert "not identified (s_g at the lower bound)" in body and "| 1.000 |" not in body and "| 0.750 |" not in body
    assert "near 1 by construction" in body
    _, S = fx.run_ingest(layout, synthetic=True)
    page = artifact.render(json.loads(json.dumps(S)), input_bytes=b"{}",
                           template=artifact.TEMPLATE.read_text(encoding="utf-8"))
    assert "Officials' share of between-game variance: 75%" not in page and "100%" not in page.split('id="referees"')[1][:400]


def _git_anchor_ledger_uncommitted(paths):
    with open(paths["ledger"], "a", encoding="utf-8") as stream:
        stream.write("\n")   # still strict JSON, still every content check: only the committed bytes differ


def _git_anchor_tag_moved(paths):
    fx.git(paths["repo"], "commit", "-q", "--allow-empty", "-m", "later")
    fx.git(paths["repo"], "tag", "-f", "-a", "-m", "moved", "foul-spec-v1-freeze")


def _git_anchor_tag_not_on_origin(paths):
    fx.git(paths["repo"], "push", "-q", "origin", ":refs/tags/foul-spec-v1-freeze")


@pytest.mark.parametrize("tamper, message", [
    (_git_anchor_ledger_uncommitted, "the results ledger given is not the ledger committed"),
    (_git_anchor_tag_moved, "is not on origin at the local tag commit"),
    (_git_anchor_tag_not_on_origin, "is not on origin"),
], ids=lambda v: v.__name__.strip("_") if callable(v) else None)
def test_ingest_refuses_layouts_not_anchored_in_git(layout, ingest, tamper, message):
    """The manifest and ledger are the roots of trust only when git anchors them (F5)."""
    tamper(layout)
    with pytest.raises(ingest.IngestError, match=re.escape(message)):
        fx.run_ingest(layout)


def test_git_anchor_checks_the_manifest_at_the_tag_and_consumers_recheck_it(layout, ingest, exporter, tmp_path):
    anchor = ingest.ANCHOR
    commit = anchor.tag_commit(layout["repo"])
    ledger_sha = ingest.sha256_bytes(layout["ledger"].read_bytes())
    with pytest.raises(anchor.AnchorError, match="not the manifest committed at the freeze tag"):
        anchor.resolve(layout["repo"], manifest_sha256="ab" * 32, ledger_sha256=ledger_sha, expected_tag_commit=commit)
    _, R = fx.run_ingest(layout)
    assert R["bundle"]["anchor"]["tag_commit"] == commit == R["bundle"]["freeze"]["tag_commit"]
    good = ingest.write_bundle(R, tmp_path / "good")
    exporter.read_bundle(good, repo=layout["repo"])
    # A hand-edited, resealed bundle without its anchor, or one whose tag left origin, is refused by every consumer.
    bare = json.loads(json.dumps(R))
    del bare["bundle"]["anchor"]
    resealed = ingest.write_bundle(bare, tmp_path / "resealed")
    with pytest.raises(exporter.ExportRefused, match="git anchor"):
        exporter.read_bundle(resealed, repo=layout["repo"])
    out = tmp_path / "paper.md"
    args = ["render-paper", "--bundle", str(resealed), "--output", str(out), "--repo", str(layout["repo"])]
    assert ingest.main(args) == 2 and not out.exists()
    fx.git(layout["repo"], "push", "-q", "origin", ":refs/tags/foul-spec-v1-freeze")
    with pytest.raises(exporter.ExportRefused, match="not on origin"):
        exporter.read_bundle(good, repo=layout["repo"])
    args = ["render-paper", "--bundle", str(good), "--output", str(out), "--repo", str(layout["repo"])]
    assert ingest.main(args) == 2 and not out.exists()


def test_explorer_exports_the_seasons_that_have_predictions(layout, ingest, exporter, monkeypatch):
    """An aborted season (no predictions) is exported without games and keeps its withheld reason in the bar (F10)."""
    season = fx.TEST[1]

    def edit(entries):
        for e in entries:
            if e["event"] == "scoring_completed" and e["season"] == season:
                e.update(status="aborted", error="KeyboardInterrupt: killed")
                e.pop("receipt_sha256")
    _set_ledger(layout, edit)
    sha = _edit_json(layout["decision"] / "decision.json",
                     lambda d: d.update(decision={"category": "withheld", "label": "withheld"}))

    def decision(entries):
        for e in entries:
            if e["event"] == "decision_recorded":
                e["decision_sha256"] = sha
    _set_ledger(layout, decision)
    _, R = fx.run_ingest(layout, replays={fx.TEST[0]: layout["replays"][fx.TEST[0]]},
                         replay_missing={season: "the scoring was aborted"})
    frame, _ = exporter.read_predictions(layout["seasons"][fx.TEST[0]] / "predictions.pkl", fx.TEST[0],
                                         R["bundle"]["predictions"][fx.TEST[0]])
    summary, timelines, kind, _ = exporter.bundle_summary(R, {fx.TEST[0]: frame})
    assert {g["season"] for g in summary["games"]} == {fx.TEST[0]} and len(timelines) == fx.GAMES_PER_SEASON
    assert summary["bar"]["seasons"][1]["withheld"].startswith("KeyboardInterrupt")
    with pytest.raises(exporter.ExportRefused, match="predictions are required"):
        exporter.bundle_summary(R, {})


def test_explorer_exports_predictions_without_a_reference_column(tmp_path, ingest, exporter, monkeypatch):
    paths = fx.build(tmp_path / "layout", reference=False)
    _, R = fx.run_ingest(paths)
    record = R["bundle"]["predictions"][fx.TEST[0]]
    assert record["reference_column"] is None and record["reference_withheld"]
    frames = {s: exporter.read_predictions(paths["seasons"][s] / "predictions.pkl", s,
                                           R["bundle"]["predictions"][s])[0] for s in fx.TEST}
    summary, timelines, kind, generator = exporter.bundle_summary(R, frames)
    first = next(iter(timelines.values()))["possessions"][0]
    assert first["p_reference"] is None and 0 < first["p_model"] < 1

    class Lock:
        @staticmethod
        def summarize_guard(seasons):
            return type("Guard", (), {"state": {"lock_version": "stub", "phase_in_force": None}})()
    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: R["seasons"]["coverage_notes"][fx.TEST[1]]})
    payload, _ = exporter.build_payload(summary, timelines, kind, list(fx.TEST), [{"role": "x"}], generator,
                                        lock_module=Lock)
    assert payload["bar"]["decision"] == "useful"


def test_bar_values_next_to_a_threshold_keep_their_side(layout, ingest, exporter, monkeypatch):
    """Rounding never moves a bar value across 0 or 0.02, in the paper or the explorer's recomputed decision (F11)."""
    assert ingest.fedge(-0.000004, 5, 0.0, below=True) == "−0.000004"
    assert ingest.fedge(0.019996, 4, 0.02, below=False) == "0.019996"
    assert ingest.fedge(0.020004, 4, 0.02, below=False) == "0.0200"
    assert ingest.fci_bar([-0.0123, -0.000004]) == "[−0.01230, −0.000004]"
    _, R = fx.run_ingest(layout)
    frames = {s: exporter.read_predictions(layout["seasons"][s] / "predictions.pkl", s,
                                           R["bundle"]["predictions"][s])[0] for s in fx.TEST}
    summary, timelines, kind, generator = exporter.bundle_summary(R, frames)
    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: R["seasons"]["coverage_notes"][fx.TEST[1]]})
    summary["bar"]["seasons"][0]["mcfadden"] = 0.02 - 4e-7       # rounds to 0.02 at 6 decimals
    summary["bar"]["decision"] = exporter.bar_decision(summary["bar"])
    assert summary["bar"]["decision"] == "real_but_below_bar"

    class Lock:
        @staticmethod
        def summarize_guard(seasons):
            return type("Guard", (), {"state": {"lock_version": "stub", "phase_in_force": None}})()
    payload, _ = exporter.build_payload(summary, timelines, kind, list(fx.TEST), [{"role": "x"}], generator,
                                        lock_module=Lock)
    assert payload["bar"]["seasons"][0]["mcfadden"] == 0.02 - 4e-7


def test_declared_values_and_captions_come_from_declared_or_stored_values(layout, ingest):
    """Training and tuning seasons come from foul_spec, never the manifest under test; captions state the values the
    results store (F12); provenance names the specification version (SCI-12); captions state the direction of
    paired differences (F9) and the subset base (SCI-9); Table 13 states PR AUC's baseline (SCI-11)."""
    from whistle_research import foul_spec

    declared = ingest.default_declared()
    assert declared.training == tuple(foul_spec.TRAINING_SEASONS) and declared.tuning == foul_spec.TUNING_EVAL_SEASON
    _, R = fx.run_ingest(layout)
    rows = R["bar"]["seasons"][0]["possessions"]
    blocks = ingest.paper_blocks(R)
    assert f"a sample of {ingest.fint(min(rows, foul_spec.SHAP_SAMPLE_ROWS))} possessions per season" in blocks["shap"]
    assert "50,000" not in blocks["shap"] or rows >= 50_000
    assert f"over {R['permutation']['repeats']} repeats" in blocks["groups"]
    assert f"over {R['learning_curve']['seeds']} seeds" in blocks["learning_curve"]
    assert f"from {R['history']['bootstrap_refits']} game-cluster" in blocks["history"]
    assert f"version `{foul_spec.SPEC_VERSION}`" in blocks["provenance"]
    assert "(negative: the play-by-play crews predict better)" in blocks["referees"]
    assert "(negative: the history group predicts better)" in blocks["history"]
    assert "training base rate of the same subset" in blocks["where"]
    assert "PR AUC baseline (prevalence)" in blocks["secondary_metrics"] and "Table 13c" in blocks["secondary_metrics"]
    prevalence = R["bundle"]["primary"][fx.TEST[0]]["prevalence"]
    assert f"| {ingest.fx(prevalence, 3)} |" in blocks["secondary_metrics"]


def test_cli_refuses_undeclared_seasons_and_writes_nothing(layout, ingest, tmp_path):
    out = tmp_path / "bundle"
    args = ["ingest", "--ledger", str(layout["ledger"]), "--manifest", str(layout["manifest"]),
            *[a for s in fx.TEST for a in ("--season", f"{s}={layout['seasons'][s]}")],
            "--decision", str(layout["decision"]),
            *[a for s in fx.TEST for a in ("--replay", f"{s}={layout['replays'][s]}")], "--output", str(out)]
    assert ingest.main(args) == 2 and not out.exists()
