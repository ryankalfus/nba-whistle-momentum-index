"""Git anchor of a study results bundle (`foul-results-anchor-v1`).

The ingest (``ingest_results.py``) chains every Stage 5 file to the freeze manifest and the results ledger it is given.
This module ties those two roots of trust to git, so that a rehearsal, a scratch-clone scoring or a draft manifest can
never be ingested, rendered or exported as the study's results:

1. the freeze tag ``foul-spec-v1-freeze`` resolves to the same commit locally and on ``origin``, and that commit is the
   tag commit every ledger entry names;
2. the freeze manifest's sha256 equals the sha256 of the manifest committed at that tag
   (``research/foul_predictors_2026_12_11/freeze/freeze_manifest.json``);
3. the results ledger's sha256 equals the sha256 of the ledger committed at a named commit
   (``research/foul_predictors_2026_12_11/results/scoring_ledger.json``; by default ``refs/remotes/origin/main``),
   and that commit is reachable from ``refs/remotes/origin/main``.

``resolve`` runs these checks at ingest time and returns the anchor record the bundle stores; ``verify`` re-runs them
from that record (``render-paper``, the results artifact and the explorer call it before using a study bundle). Only
local git and ``git ls-remote origin`` are used; nothing is fetched or written.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

ANCHOR_VERSION = "foul-results-anchor-v1"
FREEZE_TAG = "foul-spec-v1-freeze"
MANIFEST_PATH = "research/foul_predictors_2026_12_11/freeze/freeze_manifest.json"   # foul_spec.FREEZE_MANIFEST
LEDGER_PATH = "research/foul_predictors_2026_12_11/results/scoring_ledger.json"     # foul_spec.RESULTS_LEDGER
MAIN_REF = "refs/remotes/origin/main"
KEYS = ("version", "tag", "tag_commit", "manifest_path", "manifest_sha256", "ledger_path", "ledger_ref",
        "ledger_commit", "ledger_sha256", "main_ref")


class AnchorError(ValueError):
    """The bundle's freeze manifest, tag or ledger is not the one committed in git."""


def _git(repo, *args, binary=False):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=not binary, check=False,
                              timeout=60, env=env)
    except (OSError, subprocess.SubprocessError) as exc:   # git missing or the remote unreachable
        raise AnchorError(f"git {args[0]} failed: {exc}") from exc


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tag_commit(repo, tag: str = FREEZE_TAG) -> str:
    """The commit of ``tag``, which must be the same locally and on origin (local check first)."""
    local = _git(repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}")
    if local.returncode != 0 or not local.stdout.strip():
        raise AnchorError(f"the freeze tag '{tag}' does not exist in {Path(repo).name}")
    commit = local.stdout.strip()
    remote = _git(repo, "ls-remote", "--tags", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}")
    refs = dict(line.split("\t")[::-1] for line in remote.stdout.splitlines() if "\t" in line)
    on_origin = refs.get(f"refs/tags/{tag}^{{}}", refs.get(f"refs/tags/{tag}"))
    if remote.returncode != 0 or on_origin != commit:
        raise AnchorError(f"the freeze tag '{tag}' is not on origin at the local tag commit {commit[:12]}")
    return commit


def _commit(repo, ref: str) -> str:
    got = _git(repo, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}")
    if got.returncode != 0 or not got.stdout.strip():
        raise AnchorError(f"{ref} does not name a commit in {Path(repo).name}")
    return got.stdout.strip()


def _blob_sha(repo, commit: str, path: str, what: str) -> str:
    got = _git(repo, "cat-file", "blob", f"{commit}:{path}", binary=True)
    if got.returncode != 0:
        raise AnchorError(f"{what} {path} is not committed at {commit[:12]}")
    return _sha(got.stdout)


def _on_main(repo, commit: str, main_ref: str) -> None:
    main = _commit(repo, main_ref)
    got = _git(repo, "merge-base", "--is-ancestor", commit, main)
    if got.returncode != 0:
        raise AnchorError(f"the ledger commit {commit[:12]} is not reachable from {main_ref}")


def resolve(repo, *, manifest_sha256: str, ledger_sha256: str, expected_tag_commit: str,
            ledger_ref: str = MAIN_REF, main_ref: str = MAIN_REF) -> dict:
    """Check the three anchors for the manifest and ledger the ingest verified; return the anchor record."""
    commit = tag_commit(repo)
    if commit != expected_tag_commit:
        raise AnchorError(f"the ledger names tag commit {expected_tag_commit[:12]}, but the freeze tag is at "
                          f"{commit[:12]}")
    if _blob_sha(repo, commit, MANIFEST_PATH, "the freeze manifest") != manifest_sha256:
        raise AnchorError("the freeze manifest given is not the manifest committed at the freeze tag")
    ledger_commit = _commit(repo, ledger_ref)
    _on_main(repo, ledger_commit, main_ref)
    if _blob_sha(repo, ledger_commit, LEDGER_PATH, "the results ledger") != ledger_sha256:
        raise AnchorError(f"the results ledger given is not the ledger committed at {ledger_ref} "
                          f"({ledger_commit[:12]})")
    return {"version": ANCHOR_VERSION, "tag": FREEZE_TAG, "tag_commit": commit, "manifest_path": MANIFEST_PATH,
            "manifest_sha256": manifest_sha256, "ledger_path": LEDGER_PATH, "ledger_ref": ledger_ref,
            "ledger_commit": ledger_commit, "ledger_sha256": ledger_sha256, "main_ref": main_ref}


def verify(anchor, repo, *, freeze: dict, ledger_sha256: str) -> None:
    """Re-run the checks from a stored anchor record; ``freeze`` and ``ledger_sha256`` are the bundle's own values."""
    if not isinstance(anchor, dict) or sorted(anchor) != sorted(KEYS) or anchor.get("version") != ANCHOR_VERSION:
        raise AnchorError(f"a study bundle needs a {ANCHOR_VERSION} git anchor (ingest without --synthetic)")
    if anchor["tag"] != FREEZE_TAG or anchor["manifest_path"] != MANIFEST_PATH or anchor["ledger_path"] != LEDGER_PATH:
        raise AnchorError("the bundle's git anchor names another tag, manifest or ledger path")
    if (anchor["tag_commit"], anchor["manifest_sha256"], anchor["ledger_sha256"]) != \
            (freeze.get("tag_commit"), freeze.get("manifest_sha256"), ledger_sha256):
        raise AnchorError("the bundle's git anchor differs from its verified freeze or ledger")
    if tag_commit(repo) != anchor["tag_commit"]:
        raise AnchorError("the freeze tag no longer points at the bundle's tag commit")
    if _blob_sha(repo, anchor["tag_commit"], MANIFEST_PATH, "the freeze manifest") != anchor["manifest_sha256"]:
        raise AnchorError("the bundle's freeze manifest is not the manifest committed at the freeze tag")
    _on_main(repo, anchor["ledger_commit"], anchor["main_ref"])
    if _blob_sha(repo, anchor["ledger_commit"], LEDGER_PATH, "the results ledger") != anchor["ledger_sha256"]:
        raise AnchorError("the bundle's results ledger is not the ledger committed at its recorded commit")


def check_study_bundle(results: dict, repo) -> None:
    """A consumer's check: a study bundle (``bundle.kind == "study"``) must carry a git anchor that still verifies."""
    bundle = results.get("bundle") if isinstance(results, dict) else None
    if not isinstance(bundle, dict) or bundle.get("kind") != "study":
        return
    verify(bundle.get("anchor"), repo, freeze=bundle.get("freeze") or {}, ledger_sha256=bundle.get("ledger_sha256"))
