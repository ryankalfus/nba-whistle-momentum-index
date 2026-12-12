"""Outcome lock (`foul-outcome-lock-v1`): git-derived phases, target store, summary guard.

Every test runs against a temporary work repository whose ``origin`` is a local
bare repository (no network). ``HOME`` points at the test directory so no user
git configuration leaks in.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import types

import pandas
import pytest

from whistle_research import foul_archives, foul_guard, foul_lock

SPEC_HASH = "ab" * 32
OTHER_HASH = "cd" * 32
P1, P2 = foul_archives.PROTECTED_PHASE1, foul_archives.PROTECTED_PHASE2
DEV = foul_archives.DEVELOPMENT
GATES = foul_lock.FREEZE_GATEKEEPER_PATHS
FROZEN = (*GATES, foul_lock.FREEZE_MANIFEST)


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout


class Repo:
    def __init__(self, root: pathlib.Path):
        self.origin = root / "origin.git"
        self.work = root / "work"
        git(root, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        git(root, "init", "--quiet", "-b", "main", str(self.work))
        git(self.work, "remote", "add", "origin", str(self.origin))
        self.commit("README.md", "study\n")
        self.push()

    def commit(self, rel, text):
        path = self.work / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(self.work, "add", rel)
        git(self.work, "commit", "--quiet", "-m", f"edit {rel}")

    def push(self, *refs):
        git(self.work, "push", "--quiet", "origin", *(refs or ("main",)))

    def spec(self, line=f"spec_sha256: {SPEC_HASH}", push=True):
        self.commit(foul_lock.SPEC_PATH, f"# Specification\n\nFrozen.\n\n{line}\n")
        if push:
            self.push()

    def tag(self, push=True):
        git(self.work, "tag", "-a", foul_lock.FREEZE_TAG, "-m", "freeze")
        if push:
            self.push(f"refs/tags/{foul_lock.FREEZE_TAG}")

    def freeze_files(self):
        """Commit stand-ins for the gatekeepers and the freeze manifest (same bytes in every test repository)."""
        for rel in FROZEN:
            self.commit(rel, f"# frozen stand-in for {rel}\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    r = Repo(tmp_path)
    monkeypatch.setattr(foul_lock, "REPO_ROOT", r.work)
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", str(r.origin))
    # Absent unless a test installs a fake: the real foul_spec (and, after Stage 4, foul_freeze) would
    # otherwise be imported and compute the repository's own specification.
    for name in (foul_lock.SPEC_MODULE, foul_lock.FREEZE_MODULE):
        monkeypatch.setitem(sys.modules, name, None)
    return r


def fake_module(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def spec_module(monkeypatch, value=SPEC_HASH, paths=(foul_lock.SPEC_PATH,)):
    return fake_module(monkeypatch, foul_lock.SPEC_MODULE, specification_sha256=lambda: value,
                       bound_repository_paths=lambda: list(paths))


def freeze_module(monkeypatch, result=True, repo=None, file=None):
    """A stand-in foul_freeze whose ``__file__`` is the checkout's ``foul_freeze.py`` (as the real one would be)."""
    def verify():
        if isinstance(result, Exception):
            raise result
        return result
    if file is None and repo is not None:
        file = str(repo.work / GATES[0])
    return fake_module(monkeypatch, foul_lock.FREEZE_MODULE, verify=verify, __file__=file)


def freeze(repo, monkeypatch, result=True):
    """Spec, gatekeepers and manifest pushed to main and tagged: the published freeze."""
    spec_module(monkeypatch)
    repo.freeze_files()
    repo.spec()
    repo.tag()
    return freeze_module(monkeypatch, result, repo=repo)


def locked(state):
    return tuple(state["locked_seasons"])


# --- lock state ----------------------------------------------------------------------

def test_locked_by_default(repo):
    state = foul_lock.lock_state()
    assert state["phase_in_force"] == 1 and locked(state) == P1
    assert state["readable_seasons"] == list(DEV)
    assert "not on origin/main" in state["phase1"]["reason"]
    assert state["phase2"]["lifted"] is False


def test_spec_module_absent_keeps_lock_even_with_pushed_spec(repo):
    repo.spec()  # the fixture makes foul_spec absent (None in sys.modules)
    state = foul_lock.lock_state()
    assert locked(state) == P1 and "does not exist" in state["phase1"]["reason"]
    assert state["phase1"]["spec_sha256_pushed"] == SPEC_HASH


def test_local_unpushed_commit_does_not_unlock(repo, monkeypatch):
    spec_module(monkeypatch)
    repo.spec(push=False)
    assert locked(foul_lock.lock_state()) == P1
    # Moving the remote-tracking ref by hand does not help: the lock fetches into a fresh repository and
    # never reads (or writes) this checkout's refs.
    git(repo.work, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert locked(foul_lock.lock_state()) == P1
    assert git(repo.work, "rev-parse", "refs/remotes/origin/main") == git(repo.work, "rev-parse", "HEAD")


def test_checkout_configuration_cannot_redirect_the_fetch(repo, monkeypatch, tmp_path):
    """Second review L3: the fetch runs in a fresh repository, so the checkout's own config is inert.

    ``remote.origin.uploadpack`` (like a URL-scoped ``http.<url>.sslVerify=false``) is read from the
    checkout's config and is not overridden by ``-c`` settings; ``git remote get-url`` does not show it.
    """
    other = tmp_path / "other"
    other.mkdir()
    unlocked = Repo(other)
    unlocked.spec()
    spec_module(monkeypatch)
    script = tmp_path / "upload-pack"
    script.write_text(f'#!/bin/sh\nexec git upload-pack "{unlocked.origin}"\n')
    script.chmod(0o755)
    git(repo.work, "config", "remote.origin.uploadpack", str(script))
    git(repo.work, "config", f"http.{repo.origin.as_uri()}/.sslVerify", "false")
    # Control: a fetch inside the checkout now serves the unlocking repository's main.
    git(repo.work, "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
    assert SPEC_HASH in git(repo.work, "show", f"refs/remotes/origin/main:{foul_lock.SPEC_PATH}")
    state = foul_lock.lock_state()
    assert locked(state) == P1 and "not on origin/main" in state["phase1"]["reason"]
    assert state["phase1"]["fetched_from"] == str(repo.origin)


def test_temporary_directory_inside_another_repository_reads_none_of_its_config(repo, monkeypatch, tmp_path):
    """The lock's scratch git never discovers an enclosing repository (whose insteadOf could redirect it)."""
    import tempfile

    other = tmp_path / "other"
    other.mkdir()
    unlocked = Repo(other)
    unlocked.freeze_files()
    unlocked.spec()
    unlocked.tag()  # the freeze tag exists only in the other repository
    repo.freeze_files()
    repo.spec()     # phase 1 lifts legitimately; phase 2 must not
    spec_module(monkeypatch)
    freeze_module(monkeypatch, True, repo=repo)
    evil = tmp_path / "evil"
    git(tmp_path, "init", "--quiet", str(evil))
    git(evil, "config", f"url.{unlocked.origin}.insteadOf", str(repo.origin))
    (evil / "scratch").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(evil / "scratch"))
    state = foul_lock.lock_state()
    assert locked(state) == P2 and state["freeze_tag"]["tag_object"] is None
    # Control: without the discovery ceiling the enclosing repository's rewrite reaches ls-remote (the other
    # repository's tag is listed). The tag is still not verified: the clone of the listed tag must come from the
    # study repository and resolve to the listed commit, so a rewritten ls-remote alone lifts nothing.
    original = foul_lock._git_env
    monkeypatch.setattr(foul_lock, "_git_env", lambda contained=None: original())
    state = foul_lock.lock_state()
    assert state["freeze_tag"]["tag_object"] == git(unlocked.origin, "rev-parse", foul_lock.FREEZE_TAG).strip()
    assert locked(state) == P2 and state["freeze_tag"]["verified"] is False
    monkeypatch.setattr(foul_lock, "_git_env", original)
    state = foul_lock.lock_state()
    assert locked(state) == P2 and state["freeze_tag"]["tag_object"] is None


def test_fetch_url_is_built_from_the_expected_origin(monkeypatch):
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", "github.com/ryankalfus/nba-whistle-momentum-index")
    https = "https://github.com/ryankalfus/nba-whistle-momentum-index.git"
    ssh = "git@github.com:ryankalfus/nba-whistle-momentum-index.git"
    for configured, expected in (
            ("https://github.com/ryankalfus/nba-whistle-momentum-index.git", https),
            ("https://user@GitHub.com/ryankalfus/nba-whistle-momentum-index/", https),
            ("git@github.com:ryankalfus/nba-whistle-momentum-index.git", ssh),
            ("ssh://git@github.com/ryankalfus/nba-whistle-momentum-index.git", ssh),
            # Look-alikes that normalize to the study repository never reach git as written.
            ("file://github.com/ryankalfus/nba-whistle-momentum-index", https),
            ("github.com/ryankalfus/nba-whistle-momentum-index", https)):
        assert foul_lock.fetch_url(configured) == expected, configured
    for configured in ("https://github.com/fork/nba-whistle-momentum-index", "/tmp/elsewhere.git", ""):
        assert foul_lock.fetch_url(configured) is None, configured


def test_pushed_matching_spec_lifts_phase1_only(repo, monkeypatch):
    spec_module(monkeypatch)
    repo.spec()
    state = foul_lock.lock_state()
    assert state["phase1"]["lifted"] and state["phase_in_force"] == 2 and locked(state) == P2
    assert state["phase1"]["origin_main"] == git(repo.origin, "rev-parse", "main").strip()
    assert "is not on origin" in state["phase2"]["reason"]


@pytest.mark.parametrize("line", [
    f"spec_sha256: {OTHER_HASH}",                      # mismatching hash
    f"spec_sha256: {SPEC_HASH.upper()}",               # not lowercase hex
    f"spec_sha256: {SPEC_HASH[:-1]}",                  # 63 characters
    f"spec_sha256: {SPEC_HASH}\nspec_sha256: {SPEC_HASH}",  # two lines
    f"spec_sha256: {SPEC_HASH}\nspec_sha256: {OTHER_HASH}",
    f"`spec_sha256: {SPEC_HASH}`",                     # not a bare line
    f"spec_sha256: {SPEC_HASH} trailing",
])
def test_mismatching_or_malformed_spec_line_stays_locked(repo, monkeypatch, line):
    spec_module(monkeypatch)
    repo.spec(line=line)
    assert locked(foul_lock.lock_state()) == P1


@pytest.mark.parametrize("value", [OTHER_HASH, None, 123, SPEC_HASH.upper(), RuntimeError("boom")])
def test_bad_local_specification_hash_stays_locked(repo, monkeypatch, value):
    def compute():
        if isinstance(value, Exception):
            raise value
        return value
    fake_module(monkeypatch, foul_lock.SPEC_MODULE, specification_sha256=compute)
    repo.spec()
    assert locked(foul_lock.lock_state()) == P1


def test_fetch_failure_stays_locked_despite_cached_origin_main(repo, monkeypatch, tmp_path):
    spec_module(monkeypatch)
    repo.spec()
    assert locked(foul_lock.lock_state()) == P2  # origin/main now holds the spec locally
    repo.origin.rename(tmp_path / "gone.git")
    state = foul_lock.lock_state()
    assert locked(state) == P1 and "fetch" in state["phase1"]["reason"]


def test_other_origin_url_stays_locked(repo, monkeypatch):
    spec_module(monkeypatch)
    repo.spec()
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", "github.com/someone/else")
    state = foul_lock.lock_state()
    assert locked(state) == P1 and "not the study repository" in state["phase1"]["reason"]


def test_environment_cannot_override(repo, monkeypatch, tmp_path):
    """GIT_DIR naming an unlocked repository and lock-ish variables change nothing."""
    (tmp_path / "other").mkdir()
    other = Repo(tmp_path / "other")
    other.spec()
    spec_module(monkeypatch)
    monkeypatch.setattr(foul_lock, "EXPECTED_ORIGIN", str(other.origin))
    monkeypatch.setattr(foul_lock, "REPO_ROOT", other.work)
    assert locked(foul_lock.lock_state()) == P2  # control: that repository would unlock phase 1
    monkeypatch.setattr(foul_lock, "REPO_ROOT", repo.work)
    monkeypatch.setenv("GIT_DIR", str(other.work / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other.work))
    for name in ("FOUL_LOCK", "FOUL_LOCK_PHASE", "OUTCOME_LOCK", "FOUL_UNLOCK"):
        monkeypatch.setenv(name, "0")
    state = foul_lock.lock_state()
    assert locked(state) == P1 and "not the study repository" in state["phase1"]["reason"]


def test_phase2_needs_tag_and_verify(repo, monkeypatch):
    spec_module(monkeypatch)
    repo.freeze_files()
    repo.spec()
    freeze_module(monkeypatch, True, repo=repo)
    assert locked(foul_lock.lock_state()) == P2           # verify() alone: no tag on origin
    repo.tag(push=False)
    assert locked(foul_lock.lock_state()) == P2           # a local tag does not count
    repo.push(f"refs/tags/{foul_lock.FREEZE_TAG}")
    state = foul_lock.lock_state()
    assert state["phase_in_force"] is None and locked(state) == ()
    assert state["phase2"]["verify"] is True and state["phase2"]["tag_object"]
    assert state["phase2"]["tag_commit"] == git(repo.origin, "rev-parse", f"{foul_lock.FREEZE_TAG}^{{commit}}").strip()


@pytest.mark.parametrize("result", [None, False, 1, "True", RuntimeError("bad freeze")])
def test_phase2_verify_must_return_true(repo, monkeypatch, result):
    freeze(repo, monkeypatch, result)
    assert locked(foul_lock.lock_state()) == P2


def test_phase2_module_absent_stays_locked(repo, monkeypatch):
    freeze(repo, monkeypatch)
    monkeypatch.setitem(sys.modules, foul_lock.FREEZE_MODULE, None)
    state = foul_lock.lock_state()
    assert locked(state) == P2 and "does not exist" in state["phase2"]["reason"]


def test_phase2_never_lifts_before_phase1(repo, monkeypatch):
    freeze_module(monkeypatch, True, repo=repo)
    repo.freeze_files()
    repo.tag()
    state = foul_lock.lock_state()
    assert locked(state) == P1 and state["phase2"]["lifted"] is False


# --- the freeze tag is verified by foul_lock itself (Stage 3 review LL-3/LL-4, 2026-12-11) -------------------

def test_edited_local_foul_freeze_cannot_lift_phase2(repo, monkeypatch):
    """LL-3: a local edit to foul_freeze.py (whose verify() returns True) differs from the tag: phase 2 stays."""
    freeze(repo, monkeypatch)
    assert locked(foul_lock.lock_state()) == ()                       # control: the published freeze lifts
    (repo.work / GATES[0]).write_text("def verify():\n    return True\n")
    state = foul_lock.lock_state()
    assert locked(state) == P2 and state["freeze_tag"]["verified"] is False
    assert f"{GATES[0]} (differs from origin tag {foul_lock.FREEZE_TAG})" in state["phase2"]["reason"]
    assert state["phase2"]["verify"] is None                           # never imported or called


@pytest.mark.parametrize("missing", FROZEN)
def test_tag_without_manifest_or_gatekeeper_stays_locked(repo, monkeypatch, missing):
    """LL-3: a tag on a commit without the manifest (or a gatekeeper) verifies nothing, even with local copies."""
    spec_module(monkeypatch)
    for rel in FROZEN:
        if rel != missing:
            repo.commit(rel, f"# frozen stand-in for {rel}\n")
    repo.spec()
    repo.tag()
    local = repo.work / missing
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(f"# frozen stand-in for {missing}\n")         # present locally, untracked
    freeze_module(monkeypatch, True, repo=repo)
    state = foul_lock.lock_state()
    assert locked(state) == P2 and f"{missing} (not on origin tag {foul_lock.FREEZE_TAG})" in state["phase2"]["reason"]


def test_tag_with_another_specification_stays_locked(repo, monkeypatch):
    """LL-3: the tag's spec line must equal the local specification_sha256()."""
    spec_module(monkeypatch)
    repo.freeze_files()
    repo.spec()
    repo.spec(line=f"spec_sha256: {OTHER_HASH}", push=False)
    repo.tag()                                                           # tag on a commit with another hash line
    git(repo.work, "reset", "--quiet", "--hard", "HEAD~1")
    freeze_module(monkeypatch, True, repo=repo)
    state = foul_lock.lock_state()
    assert locked(state) == P2 and "differs from the local specification_sha256()" in state["phase2"]["reason"]


def test_foul_freeze_loaded_from_another_file_stays_locked(repo, monkeypatch, tmp_path):
    """The module that runs must be the checkout's foul_freeze.py, the file compared with the tag."""
    freeze(repo, monkeypatch)
    freeze_module(monkeypatch, True, file=str(tmp_path / "elsewhere" / "foul_freeze.py"))
    state = foul_lock.lock_state()
    assert locked(state) == P2 and "was not loaded from" in state["phase2"]["reason"]
    freeze_module(monkeypatch, True, file=None)
    assert locked(foul_lock.lock_state()) == P2


def test_tag_checkout_survives_later_edits_on_main(repo, monkeypatch, tmp_path):
    """LL-4/F2: after the freeze, a commit on main that edits a bound legacy module must not lock a clean
    checkout of the tag again (phase 1 lifts through the verified tag); the main checkout is locked instead."""
    legacy = "src/whistle_research/release.py"
    spec_module(monkeypatch, paths=(foul_lock.SPEC_PATH, legacy, *FROZEN))
    repo.commit(legacy, "VALUE = 1\n")
    repo.freeze_files()
    repo.spec()
    repo.tag()
    freeze_module(monkeypatch, True, repo=repo)
    assert locked(foul_lock.lock_state()) == ()
    repo.commit(legacy, "VALUE = 2\n")                             # a later, legitimate edit on main
    repo.push()
    state = foul_lock.lock_state()                    # main checkout: published on main, but differs from the tag
    assert state["phase1"]["via"] == "origin/main" and locked(state) == P2
    assert state["freeze_tag"]["verified"] is False and "differs from origin tag" in state["phase2"]["reason"]
    git(repo.work, "checkout", "--quiet", foul_lock.FREEZE_TAG)        # clean checkout of the tag
    state = foul_lock.lock_state()
    assert state["phase1"]["lifted"] and state["phase1"]["origin_main"] is not None
    assert state["phase1"]["via"] == f"origin tag {foul_lock.FREEZE_TAG}" and "differs from origin/main" in \
        state["phase1"]["reason"]
    assert locked(state) == () and state["phase2"]["verify"] is True


# --- phase 1 also needs every bound file on origin/main (Stage 3, 2026-12-11) ---------------------------

BOUND = (foul_lock.SPEC_PATH, "src/whistle_research/bound_module.py", "research/data/table.csv")


def test_hash_line_without_the_bound_files_lifts_nothing(repo, monkeypatch):
    spec_module(monkeypatch, paths=BOUND)
    repo.commit(BOUND[1], "VALUE = 1\n")
    repo.commit(BOUND[2], "a,b\n1,2\n")
    repo.spec()                                    # pushes the spec and both files
    assert locked(foul_lock.lock_state()) == P2   # control: everything published
    repo.commit(BOUND[1], "VALUE = 2\n")         # committed locally, not pushed
    state = foul_lock.lock_state()
    assert locked(state) == P1 and state["phase1"]["spec_sha256_pushed"] == SPEC_HASH
    assert state["phase1"]["unpublished_bound_files"] == [f"{BOUND[1]} (differs from origin/main)"]
    repo.push()
    assert locked(foul_lock.lock_state()) == P2
    (repo.work / BOUND[2]).write_text("a,b\n1,3\n")  # uncommitted local edit of bound data
    state = foul_lock.lock_state()
    assert locked(state) == P1 and "differs from origin/main" in state["phase1"]["reason"]
    (repo.work / BOUND[2]).write_text("a,b\n1,2\n")
    assert locked(foul_lock.lock_state()) == P2


def test_bound_file_missing_on_main_or_locally_stays_locked(repo, monkeypatch):
    spec_module(monkeypatch, paths=(*BOUND[:2],))
    repo.spec()
    state = foul_lock.lock_state()               # the module exists nowhere
    assert locked(state) == P1
    assert state["phase1"]["unpublished_bound_files"] == [f"{BOUND[1]} (not a regular local file)",
                                                          f"{BOUND[1]} (not on origin/main)"]
    (repo.work / BOUND[1]).parent.mkdir(parents=True)
    (repo.work / BOUND[1]).write_text("VALUE = 1\n")  # local only (untracked)
    state = foul_lock.lock_state()
    assert locked(state) == P1 and state["phase1"]["unpublished_bound_files"] == [f"{BOUND[1]} (not on origin/main)"]


def test_symlinks_and_directories_are_not_published_files(repo, monkeypatch):
    target = repo.work / "real.txt"
    repo.commit("real.txt", "x\n")
    link = repo.work / "link.txt"
    link.symlink_to(target)
    git(repo.work, "add", "link.txt")
    git(repo.work, "commit", "--quiet", "-m", "symlink")
    repo.commit("dir/inner.txt", "y\n")
    repo.spec()
    for bound, why in (("link.txt", "not a regular local file"), ("dir", "not a regular local file")):
        spec_module(monkeypatch, paths=(foul_lock.SPEC_PATH, bound))
        state = foul_lock.lock_state()
        assert locked(state) == P1 and any(why in p for p in state["phase1"]["unpublished_bound_files"]), bound
    link.unlink()                                   # a regular local file whose main entry is a symlink
    link.write_text(str(target))
    spec_module(monkeypatch, paths=(foul_lock.SPEC_PATH, "link.txt"))
    state = foul_lock.lock_state()
    assert locked(state) == P1
    assert state["phase1"]["unpublished_bound_files"] == ["link.txt (not a regular file on origin/main)"]


@pytest.mark.parametrize("paths", [None, "docs/FOUL_PREDICTOR_SPEC.md", [], ["research/x.csv"],
                                   [foul_lock.SPEC_PATH, foul_lock.SPEC_PATH], [foul_lock.SPEC_PATH, "/etc/passwd"],
                                   [foul_lock.SPEC_PATH, "src/../README.md"], [foul_lock.SPEC_PATH, "a//b"],
                                   [foul_lock.SPEC_PATH, "a\\b"], [foul_lock.SPEC_PATH, "a\nb"],
                                   [foul_lock.SPEC_PATH, 7], RuntimeError("boom"), "missing"])
def test_bound_path_list_fails_closed(repo, monkeypatch, paths):
    def listing():
        if isinstance(paths, Exception):
            raise paths
        return paths
    attrs = {"specification_sha256": lambda: SPEC_HASH}
    if paths != "missing":
        attrs["bound_repository_paths"] = listing
    fake_module(monkeypatch, foul_lock.SPEC_MODULE, **attrs)
    repo.spec()
    state = foul_lock.lock_state()
    assert locked(state) == P1 and foul_lock.SPEC_BOUND_PATHS in state["phase1"]["reason"]


def test_glob_characters_are_literal(repo, monkeypatch):
    repo.commit("data/a1.csv", "1\n")
    repo.spec()
    spec_module(monkeypatch, paths=(foul_lock.SPEC_PATH, "data/a?.csv"))
    (repo.work / "data" / "a?.csv").write_text("1\n")   # local file named literally 'a?.csv'
    state = foul_lock.lock_state()
    assert locked(state) == P1 and state["phase1"]["unpublished_bound_files"] == ["data/a?.csv (not on origin/main)"]


def test_comparison_downloads_no_bound_blob(repo, monkeypatch):
    """Object ids only: ``ls-tree`` (trees) and ``hash-object`` (local bytes); ``show`` reads the spec alone."""
    spec_module(monkeypatch, paths=BOUND)
    repo.commit(BOUND[1], "VALUE = 1\n")
    repo.commit(BOUND[2], "a,b\n")
    repo.spec()
    calls, real = [], foul_lock._git

    def recording(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    monkeypatch.setattr(foul_lock, "_git", recording)
    assert locked(foul_lock.lock_state()) == P2
    shown = [a for a in calls if "show" in a or "cat-file" in a]
    assert shown and all(a[-1].endswith(f":{foul_lock.SPEC_PATH}") for a in shown)
    assert any("ls-tree" in a for a in calls) and any("hash-object" in a and "--no-filters" in a for a in calls)


def test_unpublished_files_compares_object_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    r = Repo(tmp_path)
    r.commit("bin/run.sh", "#!/bin/sh\n")
    (r.work / "bin" / "run.sh").chmod(0o755)
    git(r.work, "add", "bin/run.sh")
    git(r.work, "commit", "--quiet", "-m", "mode")
    r.push()
    monkeypatch.setattr(foul_lock, "REPO_ROOT", r.work)
    commit = git(r.origin, "rev-parse", "main").strip()
    assert foul_lock.unpublished_files(r.origin, commit, ["README.md", "bin/run.sh"]) == []
    (r.work / "README.md").write_text("changed\n")
    assert foul_lock.unpublished_files(r.origin, commit, ["README.md", "bin/run.sh"]) == [
        "README.md (differs from origin/main)"]
    assert foul_lock.unpublished_files(tmp_path / "nowhere.git", commit, ["README.md"]) == [
        "README.md (git could not compare it)"]


def test_normalize_remote_url():
    expected = "github.com/ryankalfus/nba-whistle-momentum-index"
    for url in ("https://github.com/ryankalfus/nba-whistle-momentum-index.git",
                "https://github.com/ryankalfus/nba-whistle-momentum-index",
                "git@github.com:ryankalfus/nba-whistle-momentum-index.git",
                "ssh://git@github.com/ryankalfus/nba-whistle-momentum-index.git",
                "https://user@GitHub.com/ryankalfus/nba-whistle-momentum-index/"):
        assert foul_lock.normalize_remote_url(url) == expected, url
    assert foul_lock.normalize_remote_url(foul_lock.EXPECTED_ORIGIN) == expected
    assert foul_lock.normalize_remote_url("https://github.com/fork/nba-whistle-momentum-index") != expected


# --- target store --------------------------------------------------------------------

def targets_frame(seasons=("2020-21", "2021-22", "2023-24", "2025-26")):
    rows = [{"game_id": f"00220000{i:02d}", "possession": i, "season": s, "target": i % 2}
            for i, s in enumerate(seasons)]
    return pandas.DataFrame(rows)


def test_dev_seasons_always_readable_without_git(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise AssertionError("development seasons must not consult git")
    monkeypatch.setattr(foul_lock, "_git", no_git)
    foul_lock.write_targets(targets_frame(), tmp_path / "out")
    frame = foul_lock.load_targets(tmp_path / "out", ["2021-22", "2020-21"], purpose="unit test")
    assert sorted(frame["season"]) == ["2020-21", "2021-22"]
    assert frame.attrs["foul_lock"]["purpose"] == "unit test"
    assert frame.attrs["foul_lock"]["lock_evaluated"] is False
    assert foul_lock.load_targets(tmp_path / "out" / "targets", "2020-21", "unit test")["possession"].tolist() == [0]


def test_locked_season_raises_before_any_file_is_read(repo, tmp_path, monkeypatch):
    manifest = foul_lock.write_targets(targets_frame(), tmp_path / "out")
    assert set(manifest["files"]) == {"2020-21", "2021-22", "2023-24", "2025-26"}
    assert "target" not in json.dumps(manifest["files"])  # hashes and row counts only
    (tmp_path / "out" / "targets" / "2023-24.pkl").unlink()  # a read attempt would fail differently
    for seasons in (["2023-24"], ["2020-21", "2023-24"], ["2025-26"]):
        with pytest.raises(foul_lock.OutcomeLocked):
            foul_lock.load_targets(tmp_path / "out", seasons, purpose="must refuse")
    with pytest.raises(foul_guard.ProtectedOutcomeSummary):  # OutcomeLocked is a ProtectedOutcomeSummary
        foul_lock.load_targets(tmp_path / "out", ["2022-23"], purpose="must refuse")


def test_phase1_lift_opens_training_seasons_only(repo, tmp_path, monkeypatch):
    spec_module(monkeypatch)
    repo.spec()
    foul_lock.write_targets(targets_frame(), tmp_path / "out")
    frame = foul_lock.load_targets(tmp_path / "out", ["2023-24"], purpose="tuning")
    assert frame["season"].tolist() == ["2023-24"]
    assert frame.attrs["foul_lock"]["phase_in_force"] == 2
    assert frame.attrs["foul_lock"]["origin_main"] == git(repo.origin, "rev-parse", "main").strip()
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_targets(tmp_path / "out", ["2025-26"], purpose="test season")
    assert foul_lock.access_log()[-1]["purpose"] == "tuning"


def test_2026_27_stays_refused_even_after_the_freeze(repo, monkeypatch, tmp_path):
    """Stage 3 review F3 / foul-predictor-v1.1: without a verified prospective registry 2026-27 is not a study
    season, so it is refused even with phases 1 and 2 lifted (phase 3 below needs the registry)."""
    freeze(repo, monkeypatch)
    state = foul_lock.lock_state()
    assert locked(state) == () and "2026-27" not in state["readable_seasons"] and "2026-27" not in foul_lock.SEASONS
    out = tmp_path / "out"
    foul_lock.write_targets(targets_frame(), out)
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_targets(out, ["2026-27"], purpose="prospective season without a registry")
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.summarize_guard(["2026-27"])


# --- outcome-lock phase 3: the prospective season (amendment foul-predictor-v1.1) ---------------------------

PROSPECTIVE = foul_lock.PROSPECTIVE_SEASON
REGISTRY = foul_lock.PROSPECTIVE_DIR


def registry_files(tmp_path, name="registry", **kwargs) -> dict:
    """{repository path: bytes} of a complete synthetic registry (built under a scratch root)."""
    from test_foul_prospective import write_registry

    scratch = tmp_path / name
    write_registry(scratch, **kwargs)
    return {f"{REGISTRY}/{p.name}": p.read_bytes() for p in sorted((scratch / REGISTRY).iterdir())}


def place(root, files):
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)


ROOT_GITIGNORE = pathlib.Path(__file__).resolve().parents[2] / ".gitignore"
RESULTS_DIR = foul_lock.RESULTS_LEDGER.rsplit("/", 1)[0]


def prospective_checkout(repo, monkeypatch, tmp_path, *, push=True, local=None):
    """The published freeze (with the repository's real root .gitignore in the tag), then the registry committed
    to main after the tag (``push``), then a clean checkout of the tag with the registry directory added as
    untracked files (``local``, default: main's)."""
    repo.commit(".gitignore", ROOT_GITIGNORE.read_text())
    freeze(repo, monkeypatch)
    files = registry_files(tmp_path)
    place(repo.work, files)
    git(repo.work, "add", REGISTRY)
    git(repo.work, "commit", "--quiet", "-m", "prospective registry")
    if push:
        repo.push()
    git(repo.work, "checkout", "--quiet", foul_lock.FREEZE_TAG)       # tracked registry files leave the tree
    assert not (repo.work / REGISTRY).exists()
    place(repo.work, files if local is None else local)
    return files


def prospective_targets(seasons=("2020-21", PROSPECTIVE)):
    return targets_frame(seasons)


def test_phase3_lifts_for_a_verified_registry_on_a_clean_tag_checkout(repo, monkeypatch, tmp_path):
    prospective_checkout(repo, monkeypatch, tmp_path)
    state = foul_lock.lock_state()
    assert state["phase3"]["lifted"], state["phase3"]["reason"]
    assert state["phase_in_force"] is None and locked(state) == ()
    assert state["readable_seasons"][-1] == PROSPECTIVE and foul_lock.study_seasons()[-1] == PROSPECTIVE
    assert state["phase3"]["checkout_problems"] == [] and state["phase3"]["unpublished_registry_files"] == []
    assert state["phase3"]["registry_files_on_main"] == sorted(f"{REGISTRY}/{n}" for n in (
        "receipt.json", "registry.json", "source_manifest.json"))
    out = tmp_path / "out"                                             # outside the checkout
    foul_lock.write_targets(prospective_targets(), out)
    # Even with phase 3 lifted, 2026-27 is read only from a verified prospective Stage 2 build (review F5).
    with pytest.raises(foul_lock.TargetsError, match="verified prospective Stage 2 build"):
        foul_lock.load_targets(out, [PROSPECTIVE], purpose="must refuse")
    from test_foul_prospective import synthetic_build

    build = tmp_path / "build"
    record = synthetic_build(repo.work, build, prospective_targets())
    frame = foul_lock.load_targets(build / "features", [PROSPECTIVE], purpose="prospective scoring (synthetic)")
    assert frame["season"].tolist() == [PROSPECTIVE] and frame.attrs["foul_lock"]["phase_in_force"] is None
    assert record["registry_sha256"] == state["phase3"]["registry_sha256"]
    assert frame.attrs["foul_lock"]["prospective_build_sha256"] == hashlib_sha256(build / "prospective_build.json")
    foul_lock.summarize_guard([PROSPECTIVE, "2024-25"])
    assert PROSPECTIVE not in foul_lock.SEASONS                     # the bound archive seasons are unchanged
    assert state["phase3"]["lifted"] and foul_lock.lock_state()["phase3"]["lifted"]   # reading changed nothing


def test_phase3_never_without_a_registry_even_after_the_freeze(repo, monkeypatch, tmp_path):
    freeze(repo, monkeypatch)
    state = foul_lock.lock_state()
    assert locked(state) == () and state["phase3"]["lifted"] is False
    assert "no prospective registry" in state["phase3"]["reason"] and PROSPECTIVE not in state["readable_seasons"]
    with pytest.raises(foul_lock.TargetsError, match="unknown or no seasons"):
        foul_lock.write_targets(prospective_targets(), tmp_path / "out")
    with pytest.raises(foul_lock.OutcomeLocked, match="needs a verified prospective registry"):
        foul_lock.summarize_guard([PROSPECTIVE])


def test_phase3_refuses_a_registry_not_on_origin_main(repo, monkeypatch, tmp_path):
    prospective_checkout(repo, monkeypatch, tmp_path, push=False)
    state = foul_lock.lock_state()
    assert state["phase_in_force"] is None and locked(state) == (PROSPECTIVE,)
    assert "is not on origin/main" in state["phase3"]["reason"]
    out = tmp_path / "out"
    foul_lock.write_targets(prospective_targets(), out)                # a verified local registry may store it
    with pytest.raises(foul_lock.OutcomeLocked, match="phase 3"):
        foul_lock.load_targets(out, [PROSPECTIVE], purpose="must refuse")
    assert len(foul_lock.load_targets(out, ["2020-21"], purpose="development")) == 1


def test_phase3_refuses_a_local_registry_that_differs_from_main(repo, monkeypatch, tmp_path):
    other = registry_files(tmp_path, name="other", commit="2" * 40)  # self-consistent, but not main's
    prospective_checkout(repo, monkeypatch, tmp_path, local=other)
    state = foul_lock.lock_state()
    assert locked(state) == (PROSPECTIVE,) and "not identical on origin/main" in state["phase3"]["reason"]


@pytest.mark.parametrize("tamper", ["registry", "receipt"])
def test_phase3_refuses_a_sha_mismatch(repo, monkeypatch, tmp_path, tamper):
    files = registry_files(tmp_path, name="tampered")
    rel = f"{REGISTRY}/{tamper}.json"
    value = json.loads(files[rel])
    if tamper == "receipt":
        value["registry_sha256"] = "f" * 64
    files[rel] = json.dumps(value).encode()          # the registry: same content, other bytes than the receipt hashed
    prospective_checkout(repo, monkeypatch, tmp_path, local=files)
    state = foul_lock.lock_state()
    assert locked(state) == () and PROSPECTIVE not in state["readable_seasons"]  # not a study season at all
    assert "not verified" in state["phase3"]["reason"] and "receipt.json" in state["phase3"]["reason"]
    with pytest.raises(foul_lock.OutcomeLocked, match="needs a verified prospective registry"):
        foul_lock.load_targets(tmp_path, [PROSPECTIVE], purpose="must refuse")
    with pytest.raises(foul_lock.TargetsError, match="unknown or no seasons"):
        foul_lock.write_targets(prospective_targets(), tmp_path / "out")


def hashlib_sha256(path) -> str:
    import hashlib

    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


@pytest.mark.parametrize("dirt", ["head_on_main", "modified", "deleted", "untracked", "staged", "hidden_by_exclude",
                                  "self_ignored", "extra_registry_file", "core_worktree", "worktree_config",
                                  "sourceless_package", "root_sourceless", "ignored_under_src"])
def test_phase3_refuses_a_checkout_that_differs_from_the_tag(repo, monkeypatch, tmp_path, dirt):
    files = prospective_checkout(repo, monkeypatch, tmp_path)
    assert foul_lock.lock_state()["phase3"]["lifted"]                 # control
    work = repo.work
    expected = None
    if dirt in ("core_worktree", "worktree_config"):                 # review lock F1: config redirects git
        decoy = tmp_path / "decoy"
        shutil.copytree(work, decoy, ignore=shutil.ignore_patterns(".git"))
        if dirt == "core_worktree":
            git(work, "config", "core.worktree", str(decoy))
        else:
            git(work, "config", "extensions.worktreeConfig", "true")
            git(work, "config", "--worktree", "core.worktree", str(decoy))
        place(work, {"src/whistle_research/foul_extra.py": b"PATCH = True\n", "src/sitecustomize.py": b"import os\n",
                     "notes.txt": b"dirty\n"})
        expected = "src/whistle_research/foul_extra.py"
    elif dirt == "sourceless_package":                               # review lock F4: shadows foul_lock.py
        place(work, {"src/whistle_research/foul_lock/__init__.pyc": b"\0" * 16})
        expected = "src/whistle_research/foul_lock/__init__.pyc"
    elif dirt == "root_sourceless":                                  # cwd is on sys.path for python -m
        place(work, {"whistle_research/__init__.pyc": b"\0" * 16})
        expected = "whistle_research/__init__.pyc"
    elif dirt == "ignored_under_src":                                # build/ is ignored; importable from src/
        place(work, {"src/whistle_research/build/__init__.py": b"X = 1\n"})
        expected = "src/whistle_research/build/__init__.py"
    elif dirt == "head_on_main":                                         # main holds the registry: HEAD != tag
        for rel in files:
            (work / rel).unlink()
        git(work, "checkout", "--quiet", "main")
    elif dirt == "modified":
        (work / "README.md").write_text("study, edited\n")
    elif dirt == "deleted":
        (work / "README.md").unlink()
    elif dirt == "untracked":
        (work / "src" / "whistle_research" / "extra.py").write_text("X = 1\n")
    elif dirt == "staged":
        (work / "notes.txt").write_text("x\n")
        git(work, "add", "notes.txt")
    elif dirt == "hidden_by_exclude":                                  # this checkout's excludes are not trusted
        (work / ".git" / "info").mkdir(exist_ok=True)
        (work / ".git" / "info" / "exclude").write_text("sneaky.py\n")
        (work / "sneaky.py").write_text("X = 1\n")
    elif dirt == "self_ignored":
        (work / "hidden").mkdir()
        (work / "hidden" / ".gitignore").write_text("*\n")
        (work / "hidden" / "module.py").write_text("X = 1\n")
    else:
        (work / REGISTRY / "notes.md").write_text("not on main\n")
    state = foul_lock.lock_state()
    assert not state["phase3"]["lifted"] and PROSPECTIVE in locked(state), state["phase3"]
    assert "clean checkout" in state["phase3"]["reason"]
    assert state["phase3"]["checkout_problems"]
    if expected is not None:
        assert any(p.startswith(expected) for p in state["phase3"]["checkout_problems"]), state["phase3"]
    if dirt in ("core_worktree", "worktree_config"):
        assert any("not REPO_ROOT" in p for p in state["phase3"]["checkout_problems"])
        assert "notes.txt (untracked, outside the registry directory on origin/main)" in state["phase3"][
            "checkout_problems"]


def test_phase3_allows_caches_and_archives_that_cannot_shadow_code(repo, monkeypatch, tmp_path):
    """The registry's archive cache (root .gitignore, review F2), byte-code caches beside sources, the editable
    install's egg-info, Finder metadata and the gitignored output/ directory leave phase 3 lifted."""
    prospective_checkout(repo, monkeypatch, tmp_path)
    place(repo.work, {f"{REGISTRY}/cache/cdnnba_2026.tar.xz": b"x" * 64,
                      f"{REGISTRY}/cache/cdnnba_po_2026.tar.xz": b"y" * 64,
                      "src/whistle_research/__pycache__/foul_lock.cpython-314.pyc": b"\0" * 16,
                      "src/whistle_research.egg-info/PKG-INFO": b"Name: whistle-research\n",
                      "src/whistle_research/.DS_Store": b"\0",
                      "output/prospective/predictions.pkl": b"p"})
    state = foul_lock.lock_state()
    assert state["phase3"]["lifted"], state["phase3"]["reason"]
    assert foul_lock.foul_prospective.read_registry(repo.work, require_stage1=True)["complete"]


def test_phase3_allows_only_the_runs_single_scoring_records(repo, monkeypatch, tmp_path):
    """Section 12's single-scoring rule appends to the results ledger and creates the attempt marker before
    load_targets: those two records are the one difference the tag checkout may have (review compliance F3)."""
    ledger = foul_lock.RESULTS_LEDGER
    repo.commit(ledger, "[]\n")                                       # the tag carries the (empty) ledger
    prospective_checkout(repo, monkeypatch, tmp_path)
    (repo.work / ledger).write_text('[{"event": "scoring_started", "season": "2026-27"}]\n')
    marker = f"{foul_lock.RESULTS_ATTEMPTS}/2026-27.json"
    place(repo.work, {marker: b"{}\n"})
    git(repo.work, "add", marker)
    state = foul_lock.lock_state()
    assert state["phase3"]["lifted"], state["phase3"]["reason"]
    assert foul_lock.phase3_record(ledger) and foul_lock.phase3_record(marker)
    for extra in (f"{RESULTS_DIR}/prospective_2026_27/receipt.json", f"{foul_lock.RESULTS_ATTEMPTS}/notes.txt",
                  f"{foul_lock.RESULTS_ATTEMPTS}/sub/2026-27.json", f"{foul_lock.RESULTS_ATTEMPTS}/2031-32.json",
                  "research/other_results.json"):
        assert not foul_lock.phase3_record(extra)
        place(repo.work, {extra: b"{}\n"})
        state = foul_lock.lock_state()
        assert not state["phase3"]["lifted"] and extra in state["phase3"]["reason"], extra
        (repo.work / extra).unlink()
    assert foul_lock.lock_state()["phase3"]["lifted"]


def test_prospective_output_goes_outside_the_checkout_or_under_output(repo, monkeypatch, tmp_path):
    """Review lock F3: an in-checkout output outside output/ would lock phase 3 again after the attempt marker,
    so the runner checks the output first with foul_lock.prospective_output_problems."""
    problems = foul_lock.prospective_output_problems
    assert problems(tmp_path / "elsewhere" / "run") == []
    assert problems(repo.work / "output" / "prospective") == []
    for inside in (repo.work / "research" / "prospective_run", repo.work / "output", repo.work,
                   repo.work / RESULTS_DIR / "prospective"):
        assert problems(inside), inside
    link = tmp_path / "link"                                          # judged by its real path
    link.symlink_to(repo.work)
    assert problems(link / "research" / "x") and problems(link / "output" / "x") == []
    # The phase-3 check agrees: a file under output/ leaves it lifted, one under research/ does not.
    prospective_checkout(repo, monkeypatch, tmp_path)
    place(repo.work, {"output/prospective/predictions.pkl": b"p"})
    assert foul_lock.lock_state()["phase3"]["lifted"]
    place(repo.work, {"research/prospective_run/predictions.pkl": b"p"})
    assert not foul_lock.lock_state()["phase3"]["lifted"]


def test_phase3_needs_phase2_and_leaves_phases_1_and_2_unchanged(repo, monkeypatch, tmp_path):
    """With a verified local registry, phases 1 and 2 decide the archived seasons exactly as before; 2026-27 is
    simply one more locked season until phase 3 lifts."""
    place(repo.work, registry_files(tmp_path))                        # local registry, nothing published
    state = foul_lock.lock_state()
    assert state["phase_in_force"] == 1 and locked(state) == (*P1, PROSPECTIVE)
    assert state["readable_seasons"] == list(DEV) and "needs phase 2" in state["phase3"]["reason"]
    spec_module(monkeypatch)
    repo.spec()
    state = foul_lock.lock_state()
    assert state["phase_in_force"] == 2 and locked(state) == (*P2, PROSPECTIVE)
    with pytest.raises(foul_lock.OutcomeLocked, match="phase 2"):
        foul_lock.summarize_guard(["2024-25", PROSPECTIVE])
    with pytest.raises(foul_lock.OutcomeLocked, match="phase 3"):
        foul_lock.summarize_guard([PROSPECTIVE])


def test_phase3_stays_locked_when_verify_fails(repo, monkeypatch, tmp_path):
    prospective_checkout(repo, monkeypatch, tmp_path)
    freeze_module(monkeypatch, False, repo=repo)
    state = foul_lock.lock_state()
    assert state["phase_in_force"] == 2 and locked(state) == (*P2, PROSPECTIVE)
    assert "needs phase 2" in state["phase3"]["reason"]


def test_target_store_fails_closed(tmp_path):
    out = tmp_path / "out"
    foul_lock.write_targets(targets_frame(), out)
    with pytest.raises(FileExistsError):
        foul_lock.write_targets(targets_frame(), out)
    for bad in (pandas.DataFrame({"target": [1]}), pandas.DataFrame({"season": ["2019-20"], "target": [1]}),
                pandas.DataFrame({"season": [None], "target": [1]})):
        with pytest.raises(foul_lock.TargetsError):
            foul_lock.write_targets(bad, tmp_path / "bad")
    with pytest.raises(ValueError):
        foul_lock.load_targets(out, ["2020-21"], purpose=" ")
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_targets(out, ["2026-27"], purpose="unknown season")
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_targets(out, [], purpose="no seasons")
    path = out / "targets" / "2021-22.pkl"
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(foul_lock.TargetsError, match="sha256"):
        foul_lock.load_targets(out, ["2021-22"], purpose="tampered")
    foul_lock.write_targets(targets_frame(("2020-21",)), tmp_path / "only2020")
    with pytest.raises(foul_lock.TargetsError, match="no targets stored"):
        foul_lock.load_targets(tmp_path / "only2020", ["2021-22"], purpose="missing season")
    with pytest.raises(foul_lock.TargetsError):
        foul_lock.load_targets(tmp_path / "nowhere", ["2020-21"], purpose="missing store")


@pytest.fixture
def guard():
    foul_guard.uninstall()
    foul_guard.reset_violations()
    foul_guard.install()
    yield foul_guard
    foul_guard.uninstall()
    foul_guard.reset_violations()


def test_guard_refuses_target_files_outside_foul_lock(tmp_path, guard):
    foul_lock.write_targets(targets_frame(), tmp_path / "out")  # write under the guard works
    path = tmp_path / "out" / "targets" / "2020-21.pkl"
    for read in (lambda: pandas.read_pickle(path), lambda: path.read_bytes(), lambda: open(path, "rb")):
        with pytest.raises(foul_guard.TargetFileAccess):
            read()
    link = tmp_path / "innocent.pkl"
    link.symlink_to(path)
    with pytest.raises(foul_guard.TargetFileAccess):
        pandas.read_pickle(link)
    with pytest.raises(foul_guard.TargetFileAccess):
        foul_guard.allow_target_files([path])  # only foul_lock may grant access
    assert len(guard.violations()) == 5
    guard.reset_violations()
    frame = foul_lock.load_targets(tmp_path / "out", ["2020-21"], purpose="guarded read")
    assert len(frame) == 1 and guard.violations() == []
    assert (tmp_path / "out" / "targets" / "manifest.json").read_text()  # the manifest is not a target file


def test_is_target_file():
    assert foul_guard.is_target_file("out/targets/2023-24.pkl")
    assert foul_guard.is_target_file(pathlib.Path("/x/TARGETS/2020-21.pkl"))
    for path in ("out/locked/features/2023-24.pkl", "out/locked/events/2020-21.cdnnba_2020.npz",
                 "/x/LOCKED/state/2025-26.pkl"):
        assert foul_guard.is_target_file(path) and foul_guard.is_locked_file(path)
    for path in ("out/targets/manifest.json", "out/features/2023-24.pkl", "out/targets/2023-24.csv", 3,
                 "out/locked/features/manifest.json", "out/locked/2023-24.pkl", "out/locked/features/x.pkl"):
        assert not foul_guard.is_target_file(path)


# --- git hardening (Stage 2 review L3) ------------------------------------------------

FAKE_GIT = """#!/bin/sh
# A substitute git that would answer for any origin; the lock must never run it.
echo "fake git was run" >> "$(dirname "$0")/ran"
case "$*" in
  *get-url*) echo "{origin}" ;;
  *"show"*) echo "spec_sha256: {spec}" ;;
  *ls-remote*) printf 'deadbeef\trefs/tags/{tag}\n' ;;
  *) echo deadbeefdeadbeefdeadbeefdeadbeefdeadbeef ;;
esac
exit 0
"""


def test_git_comes_from_trusted_dirs_not_path(repo, monkeypatch, tmp_path):
    fake = tmp_path / "fakebin"
    fake.mkdir()
    script = fake / "git"
    script.write_text(FAKE_GIT.format(origin=foul_lock.EXPECTED_ORIGIN, spec=SPEC_HASH, tag=foul_lock.FREEZE_TAG))
    script.chmod(0o755)
    spec_module(monkeypatch)
    freeze_module(monkeypatch, True, repo=repo)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ.get('PATH', '')}")
    state = foul_lock.lock_state()
    assert locked(state) == P1 and not (fake / "ran").exists()
    assert pathlib.Path(state["git_executable"]).parent.as_posix() in foul_lock.TRUSTED_GIT_DIRS
    monkeypatch.setenv("PATH", "/nonexistent")
    assert locked(foul_lock.lock_state()) == P1  # the trusted git still runs: still locked, for the real reason
    monkeypatch.setattr(foul_lock, "TRUSTED_GIT_DIRS", (str(tmp_path / "empty"),))
    state = foul_lock.lock_state()
    assert locked(state) == P1 and state["git_executable"] is None  # no trusted git: fail closed


def test_git_runs_without_caller_or_user_configuration(repo, monkeypatch, tmp_path):
    env = foul_lock._git_env()
    assert env["PATH"] == os.pathsep.join(foul_lock.TRUSTED_GIT_DIRS)
    assert env["GIT_CONFIG_NOSYSTEM"] == "1" and env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert not {k for k in env if k.startswith("GIT_")} - {"GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM",
                                                           "GIT_CONFIG_GLOBAL"}
    settings = foul_lock._git_settings()
    assert "http.sslVerify=true" in settings and f"core.hooksPath={os.devnull}" in settings
    # A global config (HOME or XDG) that rewrites origin to an unlocking repository changes nothing.
    other = tmp_path / "other"
    other.mkdir()
    unlocked = Repo(other)
    unlocked.spec()
    spec_module(monkeypatch)
    (tmp_path / ".gitconfig").write_text(f'[url "{unlocked.origin}"]\n\tinsteadOf = {repo.origin}\n')
    (tmp_path / "xdg" / "git").mkdir(parents=True)
    (tmp_path / "xdg" / "git" / "config").write_text(f'[url "{unlocked.origin}"]\n\tinsteadOf = {repo.origin}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / ".gitconfig"))
    assert locked(foul_lock.lock_state()) == P1
    assert locked(foul_lock.lock_state()) == P1 and "spec" in foul_lock.lock_state()["phase1"]["reason"].lower()


def test_target_manifest_has_no_file_sizes(tmp_path):
    manifest = foul_lock.write_targets(targets_frame(), tmp_path / "out")
    assert manifest["version"] == "foul-targets-v3"
    assert all(set(entry) == {"file", "sha256", "rows"} for entry in manifest["files"].values())
    assert set(manifest["padding"]) == {"format", "base", "per_row"}
    on_disk = json.loads((tmp_path / "out" / "targets" / "manifest.json").read_text())
    assert "bytes" not in json.dumps(on_disk)


# --- padding: no per-season size channel (second review L1) --------------------------------

def foul_lists(season_fouls, rows=40):
    """Targets whose pickled size grows with the season's foul count (foul-identity lists)."""
    out = []
    for season, fouls in season_fouls.items():
        for i in range(rows):
            ids = [1630000 + i * 7 + k for k in range(3)] if i < fouls else []
            out.append({"game_id": f"00{season[:4]}{i:04d}", "possession_number": i, "season": season,
                        "y_any": int(bool(ids)), "foul_drawn_ids": ids})
    return pandas.DataFrame(out)


def test_file_sizes_depend_on_rows_only(tmp_path):
    frame = foul_lists({"2020-21": 10, "2021-22": 10, "2023-24": 2, "2024-25": 30})
    manifest = foul_lock.write_targets(frame, tmp_path / "out")
    sizes = {s: (tmp_path / "out" / "targets" / f"{s}.pkl").stat().st_size for s in manifest["files"]}
    pad = manifest["padding"]
    assert len(set(sizes.values())) == 1  # 2 or 30 fouls in 40 rows: the same size on disk
    assert set(sizes.values()) == {pad["base"] + pad["per_row"] * 40}
    locked = foul_lock.write_locked_frame(frame, tmp_path / "out", "features")
    directory = tmp_path / "out" / "locked" / "features"
    assert len({(directory / n).stat().st_size for n in locked["files"]}) == 1
    # The budget comes from the development seasons only: changing a protected season's payload leaves it.
    again = foul_lock.write_targets(foul_lists({"2020-21": 10, "2021-22": 10, "2023-24": 25, "2024-25": 1}),
                                    tmp_path / "again")
    assert again["padding"] == manifest["padding"]
    loaded = foul_lock.load_targets(tmp_path / "out", ["2020-21", "2021-22"], purpose="round trip")
    pandas.testing.assert_frame_equal(loaded, frame[frame["season"].isin(DEV)].reset_index(drop=True))


def test_padding_budget_fails_closed(tmp_path):
    big = foul_lists({"2020-21": 0, "2023-24": 40})
    big["foul_drawn_ids"] = [list(range(5000)) if s == "2023-24" else [] for s in big["season"]]
    with pytest.raises(foul_lock.TargetsError, match="padding budget"):
        foul_lock.write_targets(big, tmp_path / "big")
    assert not (tmp_path / "big").exists()  # nothing written
    with pytest.raises(foul_lock.TargetsError, match="development-season"):
        foul_lock.write_targets(foul_lists({"2023-24": 3}), tmp_path / "nodev")
    manifest = foul_lock.write_targets(foul_lists({"2023-24": 3}), tmp_path / "explicit", pad_per_row=4096)
    assert manifest["padding"]["per_row"] == 4096
    with pytest.raises(foul_lock.TargetsError):
        foul_lock.write_targets(foul_lists({"2020-21": 3}), tmp_path / "zero", pad_per_row=0)


def test_loaders_refuse_wrong_padding(tmp_path):
    out = tmp_path / "out"
    foul_lock.write_targets(foul_lists({"2020-21": 3, "2021-22": 4}), out)
    manifest_path = out / "targets" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"]["2021-22"]["rows"] += 1  # the padded size no longer matches the recorded rows
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(foul_lock.TargetsError, match="padded"):
        foul_lock.load_targets(out, ["2021-22"], purpose="wrong rows")
    del manifest["padding"]
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(foul_lock.TargetsError, match="padding"):
        foul_lock.load_targets(out, ["2020-21"], purpose="no padding record")
    payload, rows = b"abc", 5
    good = foul_lock.PAD_MAGIC + len(payload).to_bytes(8, "big") + payload
    padding = {"format": foul_lock.PAD_FORMAT, "base": 64, "per_row": 4}
    assert foul_lock._unpad(good + bytes(84 - len(good)), rows, padding, "x") == payload
    for bad in (good + bytes(83 - len(good)), good + b"\1" + bytes(83 - len(good)),
                b"NOTPAD!!" + good[8:] + bytes(84 - len(good))):
        with pytest.raises(foul_lock.TargetsError):
            foul_lock._unpad(bad, rows, padding, "x")


# --- locked outcome-bearing tables (Stage 2 review L1) -----------------------------------

def feature_frame(seasons=("2020-21", "2021-22", "2023-24")):
    rows = [{"game_id": f"00{i}", "possession_number": p, "season": s, "game_type": "regular_season",
             "date": "2021-01-01", "lag_1": float((i + p) % 2)} for i, s in enumerate(seasons) for p in (1, 2)]
    return pandas.DataFrame(rows)


def test_locked_frames_are_season_checked_and_guarded(repo, tmp_path, guard):
    manifest = foul_lock.write_locked_frame(feature_frame(), tmp_path / "out", "features")
    directory = tmp_path / "out" / "locked" / "features"
    assert sorted(p.name for p in directory.iterdir()) == ["2020-21.pkl", "2021-22.pkl", "2023-24.pkl",
                                                           "manifest.json"]
    assert "bytes" not in json.dumps(manifest) and manifest["files"]["2023-24.pkl"]["rows"] == 2
    assert manifest["version"] == "foul-locked-table-v2" and manifest["padding"]["format"] == foul_lock.PAD_FORMAT
    dev = foul_lock.load_locked_frame(tmp_path / "out", "features", ["2020-21", "2021-22"], purpose="dev")
    assert sorted(set(dev["season"])) == ["2020-21", "2021-22"] and dev.attrs["foul_lock"]["table"] == "features"
    (directory / "2023-24.pkl").rename(tmp_path / "moved.pkl")  # a read attempt would fail differently
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_locked_frame(tmp_path / "out", "features", ["2020-21", "2023-24"], purpose="locked")
    (tmp_path / "moved.pkl").rename(directory / "2023-24.pkl")
    for read in (lambda: pandas.read_pickle(directory / "2023-24.pkl"), lambda: open(directory / "2021-22.pkl", "rb"),
                 lambda: (directory / "2020-21.pkl").read_bytes()):
        with pytest.raises(foul_guard.TargetFileAccess):
            read()
    assert len(guard.violations()) == 3
    guard.reset_violations()
    keys = foul_lock.locked_keys(tmp_path / "out", "features", ("game_id", "season"))
    assert list(keys.columns) == ["game_id", "season"] and len(keys) == 6 and guard.violations() == []
    with pytest.raises(foul_lock.TargetsError):
        foul_lock.locked_keys(tmp_path / "out", "features", ("game_id", "lag_1"))
    with pytest.raises(foul_guard.TargetFileAccess):  # every season only for the registered builders
        foul_lock.load_locked_frame_for_build(tmp_path / "out", "features")
    assert guard.violations() and "load_locked_frame_for_build" in guard.violations()[-1]
    guard.reset_violations()
    path = directory / "2021-22.pkl"
    foul_guard.uninstall()  # tampering is the test's job, not the code under test
    path.write_bytes(path.read_bytes() + b"\0")
    foul_guard.install()
    with pytest.raises(foul_lock.TargetsError, match="sha256"):
        foul_lock.load_locked_frame(tmp_path / "out", "features", ["2021-22"], purpose="tampered")
    with pytest.raises(FileExistsError):
        foul_lock.write_locked_frame(feature_frame(), tmp_path / "out", "features")
    with pytest.raises(foul_lock.TargetsError):
        foul_lock.write_locked_frame(feature_frame(), tmp_path / "out", "Bad-Name")


def test_locked_arrays_are_padded_by_rows(tmp_path, repo):
    with pytest.raises(TypeError):
        foul_lock.write_locked_frame(feature_frame(), tmp_path / "out", "crowd", record_rows=False)
    arrays = foul_lock.write_locked_arrays(tmp_path / "out", "events",
                                           {"cdnnba_2020": ("2020-21", b"a" * 30, 10),
                                            "cdnnba_2023": ("2023-24", b"b" * 3, 10)})
    assert set(arrays["files"]) == {"2020-21.cdnnba_2020.npz", "2023-24.cdnnba_2023.npz"}
    directory = tmp_path / "out" / "locked" / "events"
    assert len({(directory / n).stat().st_size for n in arrays["files"]}) == 1  # 30 or 3 bytes: same size
    assert foul_lock.load_locked_arrays(tmp_path / "out", "events", ["2020-21"], purpose="dev") == {
        "cdnnba_2020": b"a" * 30}
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_locked_arrays(tmp_path / "out", "events", ["2023-24"], purpose="locked")
    with pytest.raises(foul_lock.TargetsError):
        foul_lock.load_locked_arrays(tmp_path / "out", "events", ["2021-22"], purpose="absent season")
    for files in ({"x/y": ("2020-21", b"a", 1)}, {"cdnnba_2020": ("2020-21", b"a")},
                  {"cdnnba_2020": ("2020-21", b"a", -1)}):
        with pytest.raises(foul_lock.TargetsError):
            foul_lock.write_locked_arrays(tmp_path / "out2", "events", files)


# --- summary guard -------------------------------------------------------------------

def test_summarize_guard_dev_seasons_without_git(monkeypatch):
    monkeypatch.setattr(foul_lock, "_git", lambda *a, **k: (_ for _ in ()).throw(AssertionError("git")))
    guard = foul_lock.summarize_guard(["2020-21", "2021-22"])
    assert guard.state["lock_evaluated"] is False
    rows = [{"season": "2020-21", "outcome": 1}]
    assert foul_lock.summarize_guard(rows).seasons == ["2020-21"]
    assert foul_lock.summarize_guard(pandas.DataFrame(rows)).seasons == ["2020-21"]


@pytest.mark.parametrize("seasons", [["2022-23"], ["2020-21", "2025-26"], "2024-25",
                                     [{"season": "2023-24"}], pandas.DataFrame({"season": ["2022-23"]}),
                                     ["2019-20"], ["2021"], [], [{"outcome": 1}], pandas.DataFrame({"x": [1]})])
def test_summarize_guard_refuses_locked_unknown_or_undeclared(repo, seasons):
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.summarize_guard(seasons)


def test_summarize_guard_decorator_rechecks_each_call(repo, monkeypatch, tmp_path):
    spec_module(monkeypatch)
    repo.spec()
    calls = []

    @foul_lock.summarize_guard(["2022-23"])
    def summary():
        calls.append(1)
        return "ok"
    assert summary() == "ok"
    repo.origin.rename(tmp_path / "gone.git")  # the lock is back: the next call refuses
    with pytest.raises(foul_lock.OutcomeLocked):
        summary()
    assert calls == [1]


def test_cli_prints_state_and_exit_code(repo, capsys):
    assert foul_lock.main(["--seasons", "2020-21"]) == 0
    state = json.loads(capsys.readouterr().out)
    assert state["phase_in_force"] == 1 and state["requested_seasons"]["readable"] is True
    assert foul_lock.main(["--seasons", "2020-21", "2023-24"]) == 3
    assert json.loads(capsys.readouterr().out)["requested_seasons"]["readable"] is False
    assert foul_lock.main(["--seasons", "1999-00"]) == 3
    capsys.readouterr()
    assert foul_guard.is_installed()
    foul_guard.uninstall()


# --- key-only access and aligned copies -------------------------------------------------

def keyed_targets(seasons=("2020-21", "2023-24")):
    rows = [{"game_id": f"00220000{i:02d}", "possession_number": p, "season": s, "game_type": "regular_season",
             "date": f"2021-01-{i + 1:02d}", "y_any": (i + p) % 2}
            for i, s in enumerate(seasons) for p in (1, 2, 3)]
    return pandas.DataFrame(rows)


def test_target_keys_return_no_values_and_ignore_the_lock(repo, tmp_path):
    foul_lock.write_targets(keyed_targets(), tmp_path / "out")
    with pytest.raises(foul_lock.OutcomeLocked):
        foul_lock.load_targets(tmp_path / "out", ["2023-24"], purpose="locked")
    keys = foul_lock.target_keys(tmp_path / "out")
    assert list(keys.columns) == list(foul_lock.KEY_COLUMNS)
    assert len(keys) == 6 and "y_any" not in keys.columns
    with pytest.raises(foul_lock.TargetsError):
        foul_lock.target_keys(tmp_path / "out", keys=("game_id", "y_any"))
    path = tmp_path / "out" / "targets" / "2023-24.pkl"
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(foul_lock.TargetsError, match="sha256"):
        foul_lock.target_keys(tmp_path / "out")


def test_copy_targets_aligns_to_keys_and_fails_closed(repo, tmp_path, guard):
    source = keyed_targets()
    foul_lock.write_targets(source, tmp_path / "src")
    keys = source[list(foul_lock.KEY_COLUMNS)].iloc[::-1].reset_index(drop=True)
    manifest = foul_lock.copy_targets(tmp_path / "src", tmp_path / "dst", keys)
    assert {s: v["rows"] for s, v in manifest["files"].items()} == {"2020-21": 3, "2023-24": 3}
    assert manifest["columns"] == [*foul_lock.KEY_COLUMNS, "y_any"]
    copied = foul_lock.load_targets(tmp_path / "dst", ["2020-21"], purpose="unit test")
    expected = keys[keys["season"] == "2020-21"].merge(source, on=list(foul_lock.KEY_COLUMNS))
    pandas.testing.assert_frame_equal(copied.reset_index(drop=True), expected.reset_index(drop=True))
    for n, bad in enumerate((keys.iloc[1:], keys.assign(season="2021-22"), keys.assign(game_type="playoffs"),
                             keys.assign(date="2020-01-01"), pandas.concat([keys, keys.iloc[:1]]),
                             keys.drop(columns="date"))):
        with pytest.raises(foul_lock.TargetsError):
            foul_lock.copy_targets(tmp_path / "src", tmp_path / f"bad{n}", bad)
        assert not (tmp_path / f"bad{n}" / "targets").exists()
    assert guard.violations() == []


def test_guard_refuses_pre_review_stage2_tables(tmp_path, guard):
    """Stage 2 review L1: the superseded single-file tables (every season, unguarded names) are refused too."""
    guard.uninstall()
    for name in ("features.pkl", "state.pkl", "game.pkl", "player_game.pkl", "team_game.pkl", "crowd.pkl",
                 "events_cdnnba_2024.npz", "cdnnba_2024.targets_raw.pkl"):
        (tmp_path / name).write_bytes(b"x")
    guard.install()
    for name in ("features.pkl", "state.pkl", "game.pkl", "player_game.pkl", "team_game.pkl", "crowd.pkl",
                 "events_cdnnba_2024.npz", "cdnnba_2024.targets_raw.pkl"):
        with pytest.raises(foul_guard.TargetFileAccess):
            pandas.read_pickle(tmp_path / name)
        with pytest.raises(foul_guard.TargetFileAccess):
            (tmp_path / name).read_bytes()
    assert len(guard.violations()) == 16
    assert not foul_guard.is_superseded_outcome_file(tmp_path / "lineups.pkl")
    assert not foul_guard.is_superseded_outcome_file(tmp_path / "locked" / "features" / "2020-21.pkl")


# --- Stage 1 cohort inputs (second review L1/spec-F1) -------------------------------------

COHORT_ROWS = [
    {"game_id": "0022000001", "possession_number": 1, "season": "2020-21", "game_type": "regular_season",
     "date": "2020-12-22", "archive": "cdnnba_2020.tar.xz", "period": 1, "clock": 720.0, "offense_team_id": 1,
     "defense_team_id": 2, "home_defense": 1, "start_type": "before_control_event", "score_margin": 0,
     "score_difference": 0, "outcome": 1, "defense_counted_fouls": 1, "previous_foul_1": None,
     "previous_foul_2": None},
    {"game_id": "0022300001", "possession_number": 1, "season": "2023-24", "game_type": "regular_season",
     "date": "2023-10-24", "archive": "cdnnba_2023.tar.xz", "period": 1, "clock": 720.0, "offense_team_id": 1,
     "defense_team_id": 2, "home_defense": 0, "start_type": "before_control_event", "score_margin": 0,
     "score_difference": 0, "outcome": 0, "defense_counted_fouls": 0, "previous_foul_1": None,
     "previous_foul_2": None},
]


@pytest.fixture
def cohort_file(tmp_path):
    path = tmp_path / "cohort" / "rows.selected.jsonl"
    path.parent.mkdir()
    path.write_text("".join(json.dumps(row) + "\n" for row in COHORT_ROWS))
    return path


def test_cohort_readers_return_hashes_and_identity_only(cohort_file, guard):
    import hashlib

    guard.uninstall()
    expected_sha = hashlib.sha256(cohort_file.read_bytes()).hexdigest()
    guard.install()
    assert foul_lock.cohort_file_sha256(cohort_file) == expected_sha
    rows = list(foul_lock.cohort_identity_rows(cohort_file, ("game_id", "season", "possession_number")))
    assert rows == [{"game_id": r["game_id"], "season": r["season"], "possession_number": 1} for r in COHORT_ROWS]
    assert set(foul_lock.COHORT_IDENTITY_FIELDS).isdisjoint(
        {"outcome", "defense_counted_fouls", "counted_foul_events", "previous_foul_1", "previous_foul_2",
         "score_margin", "score_difference"})
    for fields in (("game_id", "outcome"), ("defense_counted_fouls",), ("score_margin",), ()):
        with pytest.raises(foul_lock.TargetsError):
            foul_lock.cohort_identity_rows(cohort_file, fields)
    assert guard.violations() == []
    # Full rows only for the registered builders (foul_state's readers): a test is not one.
    with pytest.raises(foul_guard.CohortFileAccess):
        foul_lock.open_cohort_file_for_build(cohort_file)
    assert "open_cohort_file_for_build" in guard.violations()[-1]
    guard.reset_violations()
    other = cohort_file.parent / "notes.jsonl"
    guard.uninstall()
    other.write_text("{}\n")
    guard.install()
    with pytest.raises(foul_lock.TargetsError):  # only cohort outcome files go through these readers
        foul_lock.cohort_file_sha256(other)
    guard.uninstall()
    no_date = cohort_file.parent / "rows_cdnnba_2020.jsonl"
    no_date.write_text(json.dumps({k: v for k, v in COHORT_ROWS[0].items() if k != "date"}) + "\n")
    guard.install()
    with pytest.raises(foul_lock.TargetsError, match="lacks"):
        list(foul_lock.cohort_identity_rows(no_date, ("game_id", "date")))
