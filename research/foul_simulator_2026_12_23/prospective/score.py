"""One prospective scoring of the shipped page after the published v1 run. See FOUL_FORECAST §6.

Launch this file directly with Python -I -B. With only --v1-root it verifies the
handoff without reserving an attempt. Only --score-and-push-start-tag can score.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUTPUT = ROOT / "output/foul-study/v2/prospective/2026-27"
START = "refs/tags/foul-forecast-v2-2026-27-started"
FREEZE = "research/foul_predictors_2026_12_11/freeze/freeze_manifest.json"
MANIFEST_SHA = "2eb17af61f7de36349c17042ce16b44889ddf1957d9ff780a5170e6fc6180e27"


def bootstrap(root):
    """Verify the frozen source before import, even with an editable main installation."""
    if root.is_relative_to(ROOT) or ROOT.is_relative_to(root):
        raise ValueError("provide a separate v1 tag checkout outside the forecast checkout")
    if "whistle_research" in sys.modules:
        raise ValueError("launch in a fresh interpreter with -I -B")
    data = (root / FREEZE).read_bytes()
    if sha256(data).hexdigest() != MANIFEST_SHA:
        raise ValueError("different v1 freeze manifest")
    manifest = json.loads(data)
    for entry in manifest["modules"].values():
        path = root / entry["path"]
        if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"changed frozen source: {entry['path']}")
    sys.path[:0] = [str(root / "src"), str(ROOT)]
    for directory in (HERE.parents[1], HERE.parent, HERE):
        name = ".".join(directory.relative_to(ROOT).parts)
        spec = find_spec(name)
        if not spec or spec.origin is not None or list(spec.submodule_search_locations or ()) != [str(directory)]:
            raise ValueError(f"unexpected forecast package: {name}")
    from whistle_research import foul_guard
    foul_guard.install()
    return manifest


def remote_tag(url, scratch):
    from whistle_research import foul_freeze

    return foul_freeze._git("ls-remote", "--refs", url, START, timeout=foul_freeze.FETCH_TIMEOUT, cwd=scratch)


def reserve(url, main):
    """Claim the tag exactly once. Use v1's Git settings and a fresh repository for every remote operation."""
    from whistle_research import foul_freeze

    with tempfile.TemporaryDirectory(prefix="foul-forecast-claim-") as scratch:
        def git(*args):
            return foul_freeze._git(*args, cwd=scratch, timeout=foul_freeze.FETCH_TIMEOUT)

        if (git("init", "--bare", "--quiet") is None or
                git("fetch", "--depth=1", "--filter=blob:none", "--no-tags", url, "refs/heads/main") is None or
                git("rev-parse", "FETCH_HEAD") != main + "\n" or remote_tag(url, scratch) != ""):
            raise ValueError("cannot reserve a new start tag: main moved or tag absence not confirmed")
        def new_tag(*flags):
            result = git("push", *flags, "--porcelain", "--no-follow-tags", url, f"{main}:{START}")
            return any(line.startswith(f"*\t{main}:{START}\t") for line in (result or "").splitlines())

        if not new_tag("--dry-run"):
            raise ValueError("start tag dry run failed. Check write access. No creation attempted")
        created = new_tag()
        published = remote_tag(url, scratch)
        if not created and published == "":
            raise ValueError("push failed and the start tag is absent. No attempt claimed. Recheck access before retrying")
        if not created or published != f"{main}\t{START}\n":
            raise ValueError("could not confirm creation of a new start tag. Do not retry a consumed attempt")


def write_new(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, indent=2) + "\n").encode()


def record(path, value):
    return write_new(path, json_bytes(value))


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def run(handoff, manifest, url, assets):
    """With a verified handoff, claim once, persist predictions, then unseal labels and replay v1."""
    import pandas as pd
    from whistle_research import foul_freeze, foul_guard, foul_lock, foul_prospective, foul_runner, foul_sequences
    from research.foul_simulator_2026_12_23.prospective import comparison, page
    from research.foul_simulator_2026_12_23.prospective import handoff as gate

    season, inputs = [comparison.SEASON], handoff.inputs
    check = comparison.require
    check(not foul_guard.violations(), "outcome guard violation before scoring")
    check(OUTPUT.resolve() == OUTPUT and not OUTPUT.exists(), "existing or redirected output")
    check(gate.digest() == handoff.provenance["scorer_sha256"], "scorer changed during preflight")
    page.check_assets(assets)
    cache = handoff.root / foul_prospective.REGISTRY_DIR / foul_prospective.CACHE_DIR
    archives = {n: (cache / n, e) for n, e in handoff.registry["archives"].items()}
    for path, entry in archives.values():
        check(path.is_file() and path.resolve() == path and path.stat().st_size == entry["bytes"],
              f"missing or incomplete registry archive {path.name}")
        # Check the compressed bytes without decoding events. A damaged download need not cost the attempt.
        check(foul_freeze.sha256_file(path) == entry["sha256"], f"archive sha256 mismatch for {path.name}")
    node = subprocess.check_output(["node", "--version"], text=True).strip()
    start = {**handoff.provenance, "started_at_utc": now(), "start_tag": START,
             "libraries": {**foul_freeze.library_versions(), "node": node}}
    initial = json_bytes(start)
    start_digest = sha256(initial).hexdigest()
    retries_before = len(foul_runner._RETRIES)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    reserve(url, handoff.main)
    OUTPUT.mkdir()
    try:
        write_new(OUTPUT / "started.json", initial)
        first = len(foul_lock.access_log())
        directory = inputs["features"]

        def read(table):
            return foul_runner.locked_read("prospective", table, lambda:
                                           foul_lock.load_locked_frame(directory, table, season, gate.PURPOSE))

        features, lineups = (read(t) for t in ("features", "lineups"))
        check(features.season.isin(season).all(), "unexpected feature season")
        old = comparison.aligned(features, handoff.predictions, "v1 predictions")
        store = foul_runner.locked_read("prospective", "events", lambda:
                                       foul_sequences.SequenceStore.load(inputs["sequences"], season, gate.PURPOSE))
        build = inputs["build"]["build_sha256"]

        def verify_reads(expected):
            reads = foul_lock.access_log()[first:]
            check([r.get("table", "targets") for r in reads] == expected and all(
                r["prospective_build_sha256"] == build and r["seasons"] == season and r["lock_evaluated"] is True
                and r["phase_in_force"] is None for r in reads), "unverified locked reads")
            check(not foul_guard.violations(), "outcome guard violation")
            return {name: r["files_sha256"] for name, r in zip(expected, reads, strict=True)}

        verify_reads(["features", "lineups", "events"])
        data = page.checked_bytes(inputs["metadata"], handoff.registry["stage1"]["metadata_sha256"])
        meta = pd.read_csv(BytesIO(data), dtype=str, keep_default_na=False)
        rows, counts = page.prepare(features, lineups, store, meta, archives)
        forecasts = rows[[*comparison.KEY, "season", "game_type", "date", "archive"]].copy()
        forecasts["p_page"] = page.predict(rows, assets)
        check(len(forecasts) == len(old), "different number of forecasts")
        pred_sha = write_new(OUTPUT / "forecasts.csv", forecasts.to_csv(index=False, lineterminator="\n").encode())
        forecasts["p_main"] = old.p_main.to_numpy()
        targets = foul_runner.locked_read("prospective", "targets", lambda:
                                         foul_lock.load_targets(directory, season, gate.PURPOSE))
        accessed = verify_reads(["features", "lineups", "events", "targets"])
        gate.replay_primary(handoff, targets)
        result = comparison.compare(forecasts, targets, handoff.base)
        gate.check_imports(handoff.root, manifest)
        page.check_assets(assets)
        check(gate.digest() == start["scorer_sha256"], "scorer changed during scoring")
        check(not foul_guard.violations(), "outcome guard violation")
        record(OUTPUT / "results.json", {"status": "completed", "completed_at_utc": now(),
               "start_sha256": start_digest, "forecasts_sha256": pred_sha, "accessed": accessed,
               "lineups_and_endings": counts, "v1_primary_replayed": True,
               "v1_published": {k: handoff.primary["bar"][k] for k in ("ll_model", "ll_base", "skill")},
               "locked_read_retries": foul_runner._RETRIES[retries_before:], **result})
    except BaseException as exc:
        record(OUTPUT / "aborted.json", {"status": "aborted", "at_utc": now(), "start_sha256": start_digest,
                                        "locked_read_retries": foul_runner._RETRIES[retries_before:],
                                        "error_type": type(exc).__name__})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1-root", type=Path, required=True, help="Separate, clean foul-spec-v1-freeze checkout")
    parser.add_argument("--score-and-push-start-tag", action="store_true",
                        help="Consume the single attempt by publishing the start tag, then score")
    args = parser.parse_args()
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        parser.error("launch this file with -I -B")
    root = args.v1_root.resolve()
    manifest = bootstrap(root)
    from whistle_research import foul_freeze
    from research.foul_simulator_2026_12_23.prospective import handoff

    verified = handoff.preflight(root, manifest)
    url, reason = foul_freeze.fetch_url()
    with tempfile.TemporaryDirectory(prefix="foul-forecast-check-") as scratch:
        if not url or remote_tag(url, scratch) != "":
            raise ValueError(reason or "start tag already exists or its absence could not be verified")
    if OUTPUT.exists():
        raise ValueError("output already exists")
    with handoff.shipped_files() as assets:
        handoff.verify_metadata(verified, assets)
        subprocess.run(["node", "--version"], check=True, stdout=subprocess.DEVNULL)
        if not args.score_and_push_start_tag:
            print("Verified v1 handoff. No attempt reserved and no prospective game or target loaded.")
            return
        run(verified, manifest, url, assets)
    print("Completed the registered comparison. Results remain in", OUTPUT.relative_to(ROOT))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, RuntimeError) as exc:
        raise SystemExit(f"No usable result: {exc}") from None
