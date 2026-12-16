"""Foul-probability explorer export (`scripts/export_predictor_site.py --results-bundle`) of Stage 6 results bundles.

Split from tests/v2/test_foul_results_ingest.py so that the explorer (predictor/, the exporter and these tests) can
live on its own branch. Every test runs on the sealed synthetic fixture (tests/v2/foul_results_fixture.py): synthetic
runner results with fictitious far-future season labels. Nothing here reads a protected season or a legacy outcome
file.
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
def exporter():
    return _module(ROOT / "scripts" / "export_predictor_site.py", "foul_export_predictor_ingest_test")


@pytest.fixture()
def layout(tmp_path):
    return fx.build(tmp_path / "layout")


def _edit_json(path: Path, edit, *, runner=True) -> str:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    edit(obj)
    return fx.write_json(Path(path), obj, runner=runner)


def _set_ledger(paths, edit):
    _edit_json(paths["ledger"], lambda led: edit(led["entries"]))
    fx.commit_ledger(paths)


class _Lock:  # stub: the fictitious seasons are readable; no git, no network
    @staticmethod
    def summarize_guard(seasons):
        return type("Guard", (), {"state": {"lock_version": "stub", "phase_in_force": None}})()


def test_explorer_refuses_a_tampered_bundle(layout, ingest, exporter, tmp_path):
    _, R = fx.run_ingest(layout)
    bundle = ingest.write_bundle(R, tmp_path / "bundle")
    results = bundle / "results.json"
    results.write_bytes(results.read_bytes().replace(b'"useful"', b'"unsupported"', 1))
    with pytest.raises(exporter.ExportRefused, match="does not match"):
        exporter.read_bundle(bundle)


def test_explorer_rechecks_the_git_anchor(layout, ingest, exporter, tmp_path):
    _, R = fx.run_ingest(layout)
    good = ingest.write_bundle(R, tmp_path / "good")
    exporter.read_bundle(good, repo=layout["repo"])
    # A hand-edited, resealed bundle without its anchor, or one whose tag left origin, is refused.
    bare = json.loads(json.dumps(R))
    del bare["bundle"]["anchor"]
    resealed = ingest.write_bundle(bare, tmp_path / "resealed")
    with pytest.raises(exporter.ExportRefused, match="git anchor"):
        exporter.read_bundle(resealed, repo=layout["repo"])
    fx.git(layout["repo"], "push", "-q", "origin", ":refs/tags/foul-spec-v1-freeze")
    with pytest.raises(exporter.ExportRefused, match="not on origin"):
        exporter.read_bundle(good, repo=layout["repo"])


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

    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: results["seasons"]["coverage_notes"][fx.TEST[1]]})
    payload, timelines = exporter.build_payload(summary, timelines, kind, list(fx.TEST), records, generator,
                                                lock_module=_Lock)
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

    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: R["seasons"]["coverage_notes"][fx.TEST[1]]})
    payload, _ = exporter.build_payload(summary, timelines, kind, list(fx.TEST), [{"role": "x"}], generator,
                                        lock_module=_Lock)
    assert payload["bar"]["decision"] == "useful"


def test_explorer_bar_values_next_to_a_threshold_keep_their_side(layout, exporter, monkeypatch):
    """Rounding never moves a bar value across 0.02 in the explorer's recomputed decision (F11)."""
    _, R = fx.run_ingest(layout)
    frames = {s: exporter.read_predictions(layout["seasons"][s] / "predictions.pkl", s,
                                           R["bundle"]["predictions"][s])[0] for s in fx.TEST}
    summary, timelines, kind, generator = exporter.bundle_summary(R, frames)
    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: R["seasons"]["coverage_notes"][fx.TEST[1]]})
    summary["bar"]["seasons"][0]["mcfadden"] = 0.02 - 4e-7       # rounds to 0.02 at 6 decimals
    summary["bar"]["decision"] = exporter.bar_decision(summary["bar"])
    assert summary["bar"]["decision"] == "real_but_below_bar"
    payload, _ = exporter.build_payload(summary, timelines, kind, list(fx.TEST), [{"role": "x"}], generator,
                                        lock_module=_Lock)
    assert payload["bar"]["seasons"][0]["mcfadden"] == 0.02 - 4e-7


def test_explorer_tables_keep_full_precision_and_games_follow_the_date(layout, exporter, monkeypatch):
    """The page rounds the models, importance and calibration tables once, at display (review UI-2), and lists each
    season's games by date (UI-11)."""
    _, R = fx.run_ingest(layout)
    frames = {s: exporter.read_predictions(layout["seasons"][s] / "predictions.pkl", s,
                                           R["bundle"]["predictions"][s])[0] for s in fx.TEST}
    summary, timelines, kind, generator = exporter.bundle_summary(R, frames)
    monkeypatch.setitem(exporter.CONTRACT, "test_seasons", list(fx.TEST))
    monkeypatch.setitem(exporter.CONTRACT, "coverage_notes", {fx.TEST[1]: R["seasons"]["coverage_notes"][fx.TEST[1]]})
    summary["importance"][0]["delta"] = 0.000414761   # 0.00041 at 5 decimals; 0.000415 rounded twice would show 0.00042
    payload, _ = exporter.build_payload(summary, timelines, kind, list(fx.TEST), [{"role": "x"}], generator,
                                        lock_module=_Lock)
    assert payload["importance"][0]["delta"] == 0.000414761
    keys = [(g["season"], g.get("date") or "", g["game_id"]) for g in payload["games"]]
    assert keys == sorted(keys, key=lambda k: (list(fx.TEST).index(k[0]), k[1], k[2]))


def test_explorer_study_exports_need_the_guard(layout, ingest, exporter, monkeypatch, tmp_path):
    """Only --synthetic runs without foul_guard; a bundle or study export fails closed (review C6)."""
    monkeypatch.setattr(exporter, "install_guard", lambda: False)
    _, R = fx.run_ingest(layout)
    bundle = ingest.write_bundle(R, tmp_path / "bundle")
    out = tmp_path / "site"
    code = exporter.main(["--results-bundle", str(bundle), "--predictions",
                          f"{fx.TEST[0]}={layout['seasons'][fx.TEST[0]] / 'predictions.pkl'}", "--output", str(out)])
    assert code == 2 and not out.exists()
    assert exporter.main(["--summary", "s.json", "--possessions", "p.csv", "--output", str(out)]) == 2
    assert not out.exists()
    assert exporter.main(["--synthetic", "--games", "1", "--output", str(out)]) == 0


def test_explorer_input_paths_are_repository_relative(exporter, tmp_path):
    repo = tmp_path / "checkout"
    (repo / ".git").mkdir(parents=True)
    pkl = repo / "output" / "foul-study" / "stage5" / "2030-31" / "predictions.pkl"
    pkl.parent.mkdir(parents=True)
    pkl.write_bytes(b"x")
    assert exporter._shown_path(pkl.resolve()) == "output/foul-study/stage5/2030-31/predictions.pkl"
    loose = tmp_path / "loose.pkl"
    loose.write_bytes(b"x")
    assert exporter._shown_path(loose.resolve()) == "loose.pkl"
