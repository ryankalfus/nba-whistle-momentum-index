"""Verify the frozen v1 handoff. No runner calls that write or perform a fit."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sys
import tempfile

import numpy as np
import pandas as pd

from whistle_research import (foul_eval, foul_features, foul_freeze, foul_lock, foul_prospective,
                              foul_runner, foul_spec)

from . import page
from .comparison import KEY, SEASON, TRAIN, aligned, keyed, probabilities, require

HERE = Path(__file__).resolve().parent
CODE = ("comparison.py", "handoff.py", "page.py", "predict.cjs", "score.py")
DOC = "docs/FOUL_FORECAST.md"
PURPOSE = "foul-predictor-v2 fixed-file prospective comparison"
PINS = {
    "tag_commit": "2fd449d19e22f33cf095ffd2bb9be708d3ebdf8d",
    "manifest_sha256": "2eb17af61f7de36349c17042ce16b44889ddf1957d9ff780a5170e6fc6180e27",
    "spec_sha256": "520b5efd5ede99e2c61cd8fd8384eb3be078b511767a25d498e3b51917a726cd",
}


@dataclass(frozen=True)
class Handoff:
    root: Path
    main: str
    registry: dict
    inputs: dict
    receipt: dict
    primary: dict
    predictions: pd.DataFrame
    base: float
    provenance: dict


def digest():
    """SHA-256 of a sorted sha256sum list, LF-terminated, relative to this directory."""
    return sha256("".join(f"{sha256((HERE / n).read_bytes()).hexdigest()}  {n}\n" for n in CODE).encode()).hexdigest()


def git(*args, binary=False):
    result = foul_freeze._git("--no-replace-objects", *args, cwd=page.ROOT, binary=binary)
    require(result is not None, f"cannot verify forecast git history ({args[0]})")
    return result if binary else result.strip()


def verify_code(main):
    """Anchor execution to main before the data registry arrived, not just to the current file hashes."""
    require(git("rev-parse", "--is-shallow-repository") == "false", "full main history required")
    history = git("rev-list", "--first-parent", "--reverse", main, "--", foul_prospective.REGISTRY_DIR).splitlines()
    require(history, "no published prospective registry")
    before = git("rev-parse", history[0] + "^1")
    files = [(HERE / name).relative_to(page.ROOT).as_posix() for name in CODE]
    for name in files:
        path = page.ROOT / name
        require(not path.is_symlink() and path.read_bytes() == git("cat-file", "blob", f"{before}:{name}", binary=True),
                f"{name} differs from the pre-registry version")
    record = f"Prospective scorer SHA-256 is `{digest()}`"
    require(record in git("cat-file", "blob", f"{before}:{DOC}"), "missing pre-registry scorer digest")
    git("merge-base", "--is-ancestor", page.RELEASE, before)
    return before


@contextmanager
def shipped_files():
    """Restore the four original assets from one known commit, independent of later roster changes."""
    with tempfile.TemporaryDirectory(prefix="foul-forecast-") as temporary:
        directory = Path(temporary)
        for name, expected in page.ASSETS.items():
            data = git("cat-file", "blob", f"{page.RELEASE}:{name}", binary=True)
            require(sha256(data).hexdigest() == expected, f"wrong shipped asset: {name}")
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        page.check_assets(directory)
        yield directory


def check_imports(root, manifest):
    package = root / "src" / "whistle_research"
    require(foul_lock.REPO_ROOT == foul_freeze.REPO_ROOT == root, "wrong v1 checkout")
    namespaces = {".".join(p.relative_to(page.ROOT).parts) for p in (HERE.parents[1], HERE.parent, HERE)}
    for name, module in tuple(sys.modules.items()):
        if name == "whistle_research" or name.startswith("whistle_research."):
            require(Path(module.__file__).resolve().parent == package, f"mixed v1 imports: {name}")
        if name in namespaces:
            require(getattr(module, "__file__", None) is None, f"unexpected namespace code: {name}")
        elif name.startswith(__package__ + "."):
            expected = HERE / (name.split(".")[-1] + ".py")
            require(expected.name in CODE and Path(module.__file__).resolve() == expected, f"mixed scorer imports: {name}")
    require(not foul_freeze.loaded_module_problems(manifest), "imported code differs from frozen v1")


def published(main):
    """Both of v1's public records must agree. The lock supplied the freshly verified origin/main id."""
    pair = []
    for rel in (foul_runner.LEDGER_RELPATH, f"{foul_runner.ATTEMPTS_RELDIR}/{SEASON}.json"):
        ref, raw = foul_freeze.remote_ref_blob(foul_runner.PROSPECTIVE_RECORD_REF, rel)
        require(ref and raw and raw == git("cat-file", "blob", f"{main}:{rel}", binary=True),
                f"v1 record is missing or disagrees on main and the scoring ref: {rel}")
        pair.append((ref, raw))
    require(pair[0][0] == pair[1][0], "v1 scoring ref moved")
    return pair[0][1], pair[1][1], pair[0][0]


def completed(ledger, marker):
    entries = foul_runner._parse_ledger(ledger, "published v1")
    records = [e for e in entries if e.get("season") == SEASON]
    require([e["event"] for e in records] == ["scoring_started", "scoring_completed"],
            "v1 must have exactly one start and completion in order")
    start, done = records
    require(re.fullmatch("[a-f0-9]{32}", start["attempt_id"]), "bad v1 attempt id")
    fixed = {"season": SEASON, "mode": "prospective", "runner_version": foul_runner.RUNNER_VERSION, **PINS}
    for key, value in {**fixed, "attempt_id": start["attempt_id"], "output": start["output"]}.items():
        require(start.get(key) == done.get(key) == value, f"wrong v1 {key}")
    attempt = json.loads(marker)
    require({k: v for k, v in attempt.items() if k != "pid"} == start, "v1 attempt marker mismatch")
    failed = done["failed_steps"]
    require(isinstance(failed, list) and done["status"] == ("completed_with_failures" if failed else "completed")
            and done["integrity_problems"] == [] and "primary" not in failed,
            "v1 was aborted, invalid or its primary comparison failed")
    require(done["prospective_state"]["state"] in set(foul_spec.PROSPECTIVE_STATES) - {foul_spec.WITHHELD},
            "v1 prospective result withheld")
    return done


def read_run(root, record):
    """Hash the exact bytes consumed, especially before reading the prediction pickle."""
    directory = (root / record["output"]).resolve()
    require(directory.is_relative_to(root / "output") and directory != root / "output", "v1 output outside output/")
    receipt = json.loads(page.checked_bytes(directory / "receipt.json", record["receipt_sha256"]))
    for field in ("mode", "season", "attempt_id", "status", "runner_version", "output_files",
                  "prospective_state", "integrity_problems", "failed_steps"):
        require(receipt[field] == record[field], f"v1 receipt mismatch: {field}")
    require(all(receipt["freeze"][k] == value for k, value in PINS.items()), "wrong v1 freeze")
    require(receipt["split"] == foul_runner.final_split(SEASON).as_dict(), "v1 split mismatch")
    require(receipt["lock"]["phase3"]["lifted"] is True and receipt["lock"]["phase_in_force"] is None
            and receipt["lock"]["repo_head"] == receipt["lock"]["phase3"]["tag_commit"] == PINS["tag_commit"],
            "v1 was not unlocked")
    require(receipt["libraries"] == foul_freeze.library_versions(), "v1 library versions changed")
    hashes = receipt["output_files"]
    step = receipt["steps"]["primary"]
    require(step["status"] == "ok" and step["result_sha256"] == hashes["primary/result.json"],
            "v1 primary step was not successful")

    def verified(name):
        return page.checked_bytes(directory / name, hashes[name])

    primary = json.loads(verified("primary/result.json"))
    require(not primary.get("withheld") and primary["season"] == SEASON and primary["k"] == 3
            and foul_runner.prospective_state(primary) == receipt["prospective_state"], "invalid v1 primary result")
    info = json.loads(verified("predictions.json"))
    require(info == receipt["predictions"] and info["file"] == "predictions.pkl"
            and info["sha256"] == hashes["predictions.pkl"], "v1 prediction record mismatch")
    predictions = pd.read_pickle(BytesIO(verified("predictions.pkl")))
    keyed(predictions, "v1 predictions")
    require(len(predictions) == info["rows"] == primary["bar"]["rows"]
            and predictions.game_id.nunique() == info["games"]
            and foul_features.content_digest(predictions) == info["content_sha256"], "v1 prediction content mismatch")
    probabilities(predictions.p_main, "v1")
    return receipt, primary, predictions[[*KEY, "p_main"]]


def verify_inputs(root, registry, receipt):
    """Use the same registry, verified build in its original location, and metadata as the recorded v1 run."""
    build = root / receipt["prospective_build"]["dir"]
    metadata = root / receipt["inputs"]["prospective_metadata"]
    inputs = foul_runner.prospective_inputs(build, metadata)
    require(inputs["build"] == receipt["prospective_build"] and inputs["registry"] == receipt["registry"]
            and all(inputs["registry"][k] == registry[k] == receipt["lock"]["phase3"][k]
                    for k in ("registry_sha256", "receipt_sha256")), "different v1 registry or build")
    return inputs


def verify_metadata(handoff, assets):
    """Catch incompatible identifiers and date coverage before claiming the one scoring attempt."""
    raw = page.checked_bytes(handoff.inputs["metadata"], handoff.registry["stage1"]["metadata_sha256"])
    meta = pd.read_csv(BytesIO(raw), dtype=str, keep_default_na=False)
    foul_features.metadata_crews(foul_features.prepare_metadata(meta))
    games = set(handoff.predictions.game_id)
    included = meta[meta.game_id.isin(games)]
    require(len(included) == len(games) and set(included.season) == {SEASON}
            and set(included.game_type) == {"regular_season", "playoffs"}
            and included.date.between("2026-10-01", "2027-10-01", inclusive="left").all(), "wrong scored game metadata")
    name = "forecast/data/priors.json"
    teams = set(json.loads(page.checked_bytes(assets / name, page.ASSETS[name]))["teams"])
    require(included.home_tricode.isin(teams).all() and included.away_tricode.isin(teams).all()
            and (included.home_tricode != included.away_tricode).all(), "unknown or duplicate team in metadata")


def training_rate(root, manifest, receipt, primary):
    directory = root / manifest["features"]["dir"]
    name = foul_freeze.TARGETS_MANIFEST
    page.checked_bytes(directory / name, manifest["features"]["files"][name]["sha256"])
    train = foul_lock.load_targets(directory, TRAIN, PURPOSE + " training base only")
    actual = train.attrs["foul_lock"]["files_sha256"]
    require(set(train.season) == set(TRAIN) and train.y_any.isin([0, 1]).all(), "invalid training targets")
    for season in TRAIN:
        entry = manifest["training_targets"]["seasons"][season]
        require(actual[season] == entry["sha256"] and (train.season == season).sum() == entry["rows"],
                f"wrong training targets for {season}")
    rate, reported = float(train.y_any.mean()), receipt["train_base_rate"]
    require(reported == primary["base_rate"] and reported["seasons"] == TRAIN and reported["rows"] == len(train)
            and 0 < rate < 1 and rate == reported["rates"]["y_any"] == primary["bar"]["base_rate"],
            "pooled training rate differs from v1")
    return rate


def preflight(root, manifest):
    """No prospective table, raw game or target read, no reservation, no result written."""
    check_imports(root, manifest)
    registry = foul_prospective.read_registry(root, require_stage1=True)
    require(registry is not None, "prospective registry absent")
    lock = foul_lock.lock_state()
    phase = lock["phase3"]
    require(lock["phase_in_force"] is None and phase["lifted"] is True and SEASON in lock["readable_seasons"]
            and lock["repo_head"] == phase["tag_commit"] == PINS["tag_commit"]
            and registry["registry_sha256"] == phase["registry_sha256"], "v1 phase 3 is locked")
    main = phase["origin_main"]
    before = verify_code(main)
    ledger, marker, ref = published(main)
    record = completed(ledger, marker)
    freeze = foul_freeze.verify_report(deep=True)
    require(freeze["ok"] and freeze["manifest_sha256"] == PINS["manifest_sha256"], "v1 freeze verification failed")
    receipt, primary, predictions = read_run(root, record)
    inputs = verify_inputs(root, registry, receipt)
    base = training_rate(root, manifest, receipt, primary)
    provenance = {"v1": {**PINS, "record_commit": ref, "receipt_sha256": record["receipt_sha256"],
                         "attempt_id": record["attempt_id"], "ledger_sha256": sha256(ledger).hexdigest(),
                         "predictions_sha256": receipt["predictions"]["sha256"],
                         "build_sha256": inputs["build"]["build_sha256"], **inputs["registry"]},
                  "origin_main": main, "before_registry": before, "scorer_sha256": digest(),
                  "release": page.RELEASE, "assets": page.ASSETS}
    return Handoff(root, main, registry, inputs, receipt, primary, predictions, base, provenance)


def replay_primary(handoff, targets):
    """Check v1's stored primary arithmetic with its own clipping before comparing the two forecasts."""
    old = handoff.predictions.sort_values(KEY)
    y = aligned(old, targets, "targets").y_any.to_numpy()
    bar = handoff.primary["bar"]
    observed = foul_eval.mean_log_loss(y, old.p_main.to_numpy())
    reference = float(foul_eval.base_rate_log_loss_rows(y, handoff.base).mean())
    require(np.allclose([observed, reference, foul_eval.mcfadden(observed, reference)],
                        [bar["ll_model"], bar["ll_base"], bar["skill"]], atol=1e-14, rtol=0),
            "v1 loss and skill do not replay")
