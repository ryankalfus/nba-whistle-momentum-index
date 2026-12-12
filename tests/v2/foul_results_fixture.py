"""Seal the synthetic Stage 5 fixture into a runner output layout with consistent hashes (tests only).

``fixtures/foul_stage5_synthetic.json`` holds runner step results from a synthetic freeze-prep dry run (synthetic
tables, no NBA data) relabelled with fictitious far-future seasons (2094-95 .. 2099-00, never real ones) and trimmed.
``build`` writes what the Stage 5 runner, ``foul_runner --decide`` and the replay write: per-season output directories
with ``receipt.json`` and every output file, the results ledger, the decision record, the freeze manifest, the replay
receipts and a synthetic ``game_metadata.csv`` (99-prefixed game ids), with every hash chained the way the real files
chain them. Test predictions are generated from a seeded RNG.

CLI (used by tests/test_predictor_site.cjs): ``python tests/v2/foul_results_fixture.py --sample-bundle DIR`` writes the
layout to ``DIR/layout`` and a synthetic sample bundle to ``DIR/bundle`` and prints the paths as JSON.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name("fixtures") / "foul_stage5_synthetic.json"
INGEST_PATH = ROOT / "research" / "foul_predictors_2026_12_11" / "stage6" / "ingest_results.py"
TEST = ("2098-99", "2099-00")
TRAINING = ("2094-95", "2095-96", "2096-97", "2097-98")
TUNING = "2097-98"
TAG_COMMIT = "c0" * 20
SPEC_SHA = "5e" * 32
SCRIPT_SHA = "7a" * 32
GAMES_PER_SEASON = 3
POSSESSIONS_PER_GAME = 12


def ingest_module():
    """The ingest script as a module, loaded once per process (so its exception classes are shared)."""
    if "foul_ingest_results" in sys.modules:
        return sys.modules["foul_ingest_results"]
    spec = importlib.util.spec_from_file_location("foul_ingest_results", INGEST_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["foul_ingest_results"] = module
    spec.loader.exec_module(module)
    return module


def declared(ingest):
    note = ingest.CONTRACT["coverage_notes"][ingest.CONTRACT["test_seasons"][-1]]
    return ingest.Declared(test=TEST, training=TRAINING, tuning=TUNING, coverage={TEST[1]: note})


def source() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, obj, *, runner=True) -> str:
    """Runner-style JSON (indent 2, sorted keys, trailing newline); returns its sha256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    path.write_bytes(data)
    return _sha(data)


def game_ids(season: str) -> list[str]:
    tag = {TEST[0]: "98", TEST[1]: "99"}[season]
    return [f"99{tag}{i:06d}" for i in range(1, GAMES_PER_SEASON + 1)]


def write_predictions(directory: Path, season: str) -> tuple[str, dict]:
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng([20990101, TEST.index(season)])
    rows = [(g, n) for g in game_ids(season) for n in range(1, POSSESSIONS_PER_GAME + 1)]
    frame = pd.DataFrame(rows, columns=["game_id", "possession_number"])
    frame["game_id"] = frame["game_id"].astype(str)
    p = rng.uniform(0.05, 0.4, len(frame))
    frame["p_main"] = p
    frame["p_main@raw"] = p
    frame["p_reference"] = rng.uniform(0.12, 0.22, len(frame))
    path = directory / "predictions.pkl"
    frame.to_pickle(path)
    sha = _sha(path.read_bytes())
    info = {"access_index": 3, "columns": {"p_main": "predict_tabular", "p_main@raw": "predict_tabular",
                                           "p_reference": "predict_tabular"},
            "content_sha256": "0d" * 32, "file": "predictions.pkl", "games": GAMES_PER_SEASON, "rows": len(frame),
            "sha256": sha}
    return sha, info


def build(root: Path, *, replay_delta: float = 0.0, replay_ok=None, status: str = "completed") -> dict:
    """Write the sealed layout under ``root``; returns the paths ``ingest_results.verify_inputs`` takes."""
    ingest = ingest_module()
    src = source()
    root = Path(root)
    # Outcome-free synthetic metadata for the explorer's game list.
    lines = ["game_id,season,game_type,date,home_tricode,away_tricode"]
    for season in TEST:
        for i, g in enumerate(game_ids(season)):
            lines.append(f"{g},{season},regular_season,{season[:4]}-11-0{i + 1},HHH,AAA")
    metadata = root / "game_metadata.csv"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = {"study": ingest.SPEC_ID, "freeze_tag": ingest.FREEZE_TAG, "freeze_version": "foul-freeze-v1",
                "seasons": {"development": list(TRAINING[:2]), "training": list(TRAINING), "tuning": TUNING,
                            "test": list(TEST)},
                "spec": {"path": "docs/FOUL_PREDICTOR_SPEC.md", "spec_sha256": SPEC_SHA},
                "files": {ingest.REPLAY_SCRIPT: {"bytes": 1, "sha256": SCRIPT_SHA}},
                "inputs": {"metadata": {"kind": "file", "path": "research/foul_sources_2026_12_11/game_metadata.csv",
                                        "files": {"game_metadata.csv": {"sha256": _sha(metadata.read_bytes())}}}},
                **src["manifest"]}
    manifest_path = root / "freeze_manifest.json"
    manifest_sha = write_json(manifest_path, manifest)
    freeze = {"manifest_sha256": manifest_sha, "tag_commit": TAG_COMMIT, "spec_sha256": SPEC_SHA}
    entries, seasons, primary_sha = [], {}, {}
    for season in TEST:
        out = root / "stage5" / season
        files = {}
        for step, result in src["seasons"][season]["steps"].items():
            files[f"{step}/result.json"] = write_json(out / step / "result.json", result)
        pred_sha, info = write_predictions(out, season)
        files["predictions.pkl"] = pred_sha
        files["predictions.json"] = write_json(out / "predictions.json", info)
        primary_sha[season] = files["primary/result.json"]
        attempt = f"{TEST.index(season) + 1:032x}"
        common = {"season": season, "attempt_id": attempt, "runner_version": ingest.RUNNER_VERSION, "mode": "final",
                  **freeze, "output": f"output/foul-study/stage5/{season}"}
        steps = {k: {"status": v} for k, v in src["seasons"][season]["step_status"].items()}
        receipt = {"runner_version": ingest.RUNNER_VERSION, "mode": "final", "status": status, "season": season,
                   "attempt_id": attempt, "completed_at_utc": f"2099-01-0{TEST.index(season) + 1}T00:00:00Z",
                   "freeze": {"manifest": "research/foul_predictors_2026_12_11/freeze/freeze_manifest.json",
                              "manifest_sha256": manifest_sha, "tag": ingest.FREEZE_TAG, "tag_commit": TAG_COMMIT,
                              "spec_sha256": SPEC_SHA},
                   "steps": steps, "failed_steps": [], "integrity_problems": [], "output_files": files}
        receipt_sha = write_json(out / "receipt.json", receipt)
        entries.append({"event": "scoring_started", **common, "at_utc": "2099-01-01T00:00:00Z"})
        entries.append({"event": "scoring_completed", **common, "at_utc": "2099-01-01T01:00:00Z", "status": status,
                        "receipt_sha256": receipt_sha, "output_files": files, "failed_steps": [],
                        "integrity_problems": []})
        seasons[season] = out
    decision_dir = root / "stage5" / "decision"
    decision_sha = write_json(decision_dir / "decision.json", {
        "runner_version": ingest.RUNNER_VERSION, "decided_at_utc": "2099-01-02T00:00:00Z",
        "manifest_sha256": manifest_sha, "tag_commit": TAG_COMMIT, "decision": src["decision"]})
    entries.append({"event": "decision_recorded", "season": None, "runner_version": ingest.RUNNER_VERSION,
                    "at_utc": "2099-01-02T00:00:00Z", "manifest_sha256": manifest_sha, "tag_commit": TAG_COMMIT,
                    "output": "output/foul-study/stage5/decision", "decision_sha256": decision_sha})
    ledger = root / "results" / "scoring_ledger.json"
    write_json(ledger, {"ledger_version": ingest.LEDGER_VERSION, "study": ingest.SPEC_ID, "entries": entries})
    replays, prior = {}, None
    summary_all = {}
    for i, season in enumerate(TEST):
        bar = src["seasons"][season]["steps"]["primary"]["bar"]
        mine = {"mcfadden": bar["skill"] + replay_delta, "ci95": list(bar["delta_interval_95"])}
        summary_all[season] = mine
        ok = replay_ok if replay_ok is not None else abs(replay_delta) <= ingest.REPLAY_SKILL_TOL
        decision = src["decision"]["category"] if i == len(TEST) - 1 else None
        compared = [{"path": f"output/foul-study/stage5/{season}/primary/result.json", "sha256": primary_sha[season]}]
        if decision is not None:
            compared.append({"path": "output/foul-study/stage5/decision/decision.json", "sha256": decision_sha})
        receipt = {"version": ingest.REPLAY_VERSION, "spec": ingest.SPEC_ID, "split": {"name": "final"},
                   "seasons_scored": [season], "module_sha256": {"replay.py": SCRIPT_SHA},
                   "final_preconditions": {"manifest_sha256": manifest_sha, "tag_commit": TAG_COMMIT,
                                           "script_sha256": SCRIPT_SHA},
                   "inputs": {"runner_results": compared,
                              "prior_receipt": None if prior is None else {"path": "replay_receipt.json",
                                                                           "sha256": prior}},
                   "summary": {season: mine}, "decision": decision,
                   "comparison": {"seasons": {season: {"ok": ok}}, "agree": ok,
                                  "decision": {"replay": decision, "runner": src["decision"]["category"],
                                               "same": decision == src["decision"]["category"] if decision else None,
                                               "compared": decision is not None}},
                   "features": {"file_sha256": "0e" * 32}}
        out = root / "replay" / season
        prior = write_json(out / "replay_receipt.json", receipt, runner=False)
        replays[season] = out
    spec_doc = root / "FOUL_PREDICTOR_SPEC.md"
    spec_doc.write_text(f"# synthetic\n\nspec_sha256: {SPEC_SHA}\n", encoding="utf-8")
    return {"ledger": ledger, "manifest": manifest_path, "seasons": seasons, "decision": decision_dir,
            "replays": replays, "metadata": metadata, "spec_doc": spec_doc}


def reseal_receipt(paths: dict, season: str, edit) -> None:
    """Apply ``edit(receipt)`` to a runner receipt and re-record its sha256 in the ledger (a consistent forgery)."""
    path = Path(paths["seasons"][season]) / "receipt.json"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    edit(receipt)
    sha = write_json(path, receipt)
    ledger = json.loads(Path(paths["ledger"]).read_text(encoding="utf-8"))
    for e in ledger["entries"]:
        if e.get("season") == season and e["event"] == "scoring_completed":
            e["receipt_sha256"] = sha
    write_json(Path(paths["ledger"]), ledger)


def run_ingest(paths: dict, *, synthetic: bool = False, metadata: bool = True, **overrides):
    """verify_inputs + build_results with the fictitious declared seasons; returns (ingest module, results)."""
    ingest = ingest_module()
    kwargs = {"ledger": paths["ledger"], "manifest": paths["manifest"], "seasons": paths["seasons"],
              "decision": paths["decision"], "replays": paths["replays"],
              "metadata": paths["metadata"] if metadata and not synthetic else None,
              "declared": declared(ingest), "synthetic": synthetic, "spec_doc": paths["spec_doc"], **overrides}
    verified, inputs = ingest.verify_inputs(**kwargs)
    return ingest, ingest.build_results(verified, inputs, declared(ingest), synthetic=synthetic)


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sample-bundle", type=Path, required=True, help="new directory")
    args = parser.parse_args(argv)
    paths = build(args.sample_bundle / "layout")
    ingest, results = run_ingest(paths, synthetic=True)
    bundle = ingest.write_bundle(results, args.sample_bundle / "bundle")
    print(json.dumps({"bundle": str(bundle), "predictions": {"Test A": str(paths["seasons"][TEST[0]] / "predictions.pkl"),
                                                             "Test B": str(paths["seasons"][TEST[1]] / "predictions.pkl")},
                      "game_ids": game_ids(TEST[0])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
