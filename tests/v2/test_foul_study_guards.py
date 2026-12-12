"""Foul-study guards: no legacy outcome artifact is opened, and the outcome lock holds.

Covers every ``src/whistle_research/foul_*.py`` and every script under
``research/foul_predictors_2026_12_11/stage*/`` (globbed, so new modules are
covered automatically). Layers: a static scan of string literals and of process
pools (every pool installs the guard in its workers); a runtime check that
imports each module (and runs its argparse ``--help``) with ``foul_guard``
installed, network blocked and an empty working directory; guarded spawn-worker
probes; and end-to-end smoke runs of the ``foul_*`` commands on a tiny fixture
root seeded with decoy legacy files.
"""
import _io
import ast
import contextlib
from concurrent.futures import ProcessPoolExecutor
import fnmatch
import hashlib
import importlib
import importlib.util
import inspect
import io
import json
import mimetypes
import os
import pathlib
import socket
import sys
import tarfile
import types
import urllib.request

import pytest

from whistle_research import foul_archives, foul_guard

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "whistle_research"
STAGE_DIR = ROOT / "research" / "foul_predictors_2026_12_11"
GUARD_EXEMPT = {"foul_guard.py"}  # the guard must name what it forbids

# Representative legacy outcome paths; a glob literal that matches any of them is refused.
LEGACY_EXAMPLES = (
    "wmi_search_games_2019_2026.csv", "wmi_games_2020_21_to_2025_26.csv",
    "wmi_games_2025_26_asof_2026_03_23.csv", "wmi_distribution_2020_21_to_2025_26_summary.csv",
    "site-data", "site-data/games.csv", "site-data/manifest.json",
    "research/hypotheses_2026_09_12/cdnnba_2022_games.csv", "cdnnba_po_2024_games.csv",
    "research/hypotheses_2026_09_12/cache/box.csv", "box.csv",
    "research/hypotheses_2026_09_12/cache/attendance.csv", "attendance.csv",
)
FORBIDDEN_SUBSTRINGS = ("site-data", "wmi_", "_games.csv", "box.csv", "attendance.csv")
# foul_crowd.py is the one study module that may name the two L2M files, as bare file names only,
# and read them only through foul_guard.allow_l2m_attendance inside read_attendance (Stage 2).
L2M_READER = "foul_crowd.py"
L2M_NAMES = {"box.csv", "attendance.csv"}
# Guard allowances and the modules (and functions; None = any) that may reference each one.
ALLOWANCE_USERS = {"allow_l2m_attendance": {"foul_guard.py": None, "foul_crowd.py": "read_attendance"},
                   "allow_target_files": {"foul_guard.py": None, "foul_lock.py": None},
                   "allow_cohort_files": {"foul_guard.py": None, "foul_lock.py": None}}


def study_modules():
    src = sorted(SRC.glob("foul_*.py"))
    stage = sorted(p for p in STAGE_DIR.glob("stage*/**/*.py") if p.is_file())
    return src + stage


def _rel(path):
    return path.relative_to(ROOT).as_posix()


# --- static layer ------------------------------------------------------------

def _docstring_nodes(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def string_literals(source):
    """Every non-docstring string/bytes literal; f-strings become globs with ``*`` placeholders."""
    tree = ast.parse(source)
    skip = _docstring_nodes(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and id(node) not in skip:
            value = node.value
            out.append(value.decode("latin-1") if isinstance(value, bytes) else value)
        elif isinstance(node, ast.JoinedStr):
            out.append("".join(v.value if isinstance(v, ast.Constant) else "*" for v in node.values))
    return out


def offending_literals(source, allowed=frozenset()):
    bad = []
    for text in string_literals(source):
        low = text.lower()
        if text in allowed:
            continue
        if any(s in low for s in FORBIDDEN_SUBSTRINGS):
            bad.append(text)
        elif any(c in low for c in "*?[") and any(c.isalnum() for c in low) and any(
                fnmatch.fnmatch(example, low) or fnmatch.fnmatch(example.rsplit("/", 1)[-1], low)
                for example in LEGACY_EXAMPLES):
            bad.append(text)
    return bad


@pytest.mark.parametrize("path", [p for p in study_modules() if p.name not in GUARD_EXEMPT], ids=_rel)
def test_static_no_legacy_outcome_paths(path):
    allowed = L2M_NAMES if path.parent == SRC and path.name == L2M_READER else frozenset()
    assert offending_literals(path.read_text(encoding="utf-8"), allowed) == [], _rel(path)


def test_exemptions_and_coverage():
    names = {p.name for p in study_modules()}
    assert GUARD_EXEMPT <= names and "foul_archives.py" in names and L2M_READER in names
    assert GUARD_EXEMPT == {"foul_guard.py"}


def test_static_l2m_reader_exemption_is_narrow():
    """foul_crowd may name the bare files; any other legacy literal there is still refused."""
    for source in ('p = cache / "box.csv"', 'x = "attendance.csv"'):
        assert offending_literals(source, L2M_NAMES) == []
        assert offending_literals(source)
    for source in ('open("research/hypotheses_2026_09_12/cache/box.csv")', 'glob("box.*")',
                   'p = ROOT / "site-data"', 'open("wmi_games.csv")', 'p = cache / "Box.CSV"'):
        assert offending_literals(source, L2M_NAMES), source


def allowance_references(source):
    """(allowance name, enclosing top-level function or None) for every Name/Attribute naming one."""
    tree = ast.parse(source)
    found = []

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and function is None \
                else function
            name = child.id if isinstance(child, ast.Name) else child.attr if isinstance(child, ast.Attribute) else None
            if name in ALLOWANCE_USERS:
                found.append((name, function))
            for alias in getattr(child, "names", []) if isinstance(child, ast.ImportFrom) else []:
                if alias.name in ALLOWANCE_USERS:
                    found.append((alias.name, function))
            visit(child, inner)
    visit(tree, None)
    return found


def _all_python_sources():
    roots = [SRC, STAGE_DIR, ROOT / "scripts"]
    files = [p for r in roots if r.is_dir() for p in r.rglob("*.py")]
    return sorted(files) + sorted(ROOT.glob("*.py"))


def test_static_only_designated_modules_use_guard_allowances():
    """Only foul_crowd.read_attendance opens the L2M files; only foul_lock opens target files."""
    bad = []
    for path in _all_python_sources():
        for name, function in allowance_references(path.read_text(encoding="utf-8")):
            users = ALLOWANCE_USERS[name]
            if path.parent != SRC or path.name not in users or users[path.name] not in (None, function):
                bad.append(f"{_rel(path)}: {name} in {function}")
    assert bad == []
    crowd = allowance_references((SRC / L2M_READER).read_text(encoding="utf-8"))
    assert ("allow_l2m_attendance", "read_attendance") in crowd


def test_static_allowance_scan_controls():
    assert allowance_references("def read_attendance():\n    foul_guard.allow_l2m_attendance(p, c)\n") == [
        ("allow_l2m_attendance", "read_attendance")]
    assert allowance_references("x = foul_guard.allow_l2m_attendance\n") == [("allow_l2m_attendance", None)]
    assert allowance_references("from whistle_research.foul_guard import allow_target_files\n") == [
        ("allow_target_files", None)]
    assert allowance_references("def f():\n    def read_attendance():\n        allow_l2m_attendance()\n") == [
        ("allow_l2m_attendance", "f")]


@pytest.mark.parametrize("source", [
    'open("wmi_games_2020_21_to_2025_26.csv")',
    'p = ROOT / "site-data" / "x.json"',
    'f"research/hypotheses_2026_09_12/cdnnba_{y}_games.csv"',
    'glob("*.csv")',
    'Path(".").glob("wmi*")',
    'rglob("*_games.*")',
    'x = b"WMI_SEARCH_GAMES_2019_2026.CSV"',
    'open("research/hypotheses_2026_09_12/cache/box.csv")',
    'p = cache / "Box.CSV"',
    'p = cache / "attendance.csv"',
    'glob("box.*")',
])
def test_static_scan_catches_positive_controls(source):
    assert offending_literals(source)


@pytest.mark.parametrize("source", [
    '"""Docstring mentions wmi_games.csv and site-data."""\nx = 1',
    'glob("cdnnba_*.tar.xz")', 'print("*" * 40)', 'open("source_manifest.json")',
    'f"{out}/possessions_{season}.parquet"',
])
def test_static_scan_allows_clean_sources(source):
    assert offending_literals(source) == []


def _main_install_first(tree):
    """None if the module has no main(); else whether main's first real statement installs the guard."""
    mains = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
    if not mains:
        return None
    body = [s for s in mains[0].body if not (
        isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)) and not isinstance(s, (ast.Import, ast.ImportFrom))]
    if not body or not isinstance(body[0], ast.Expr) or not isinstance(body[0].value, ast.Call):
        return False
    func = body[0].value.func
    return (isinstance(func, ast.Attribute) and func.attr == "install"
            and isinstance(func.value, ast.Name) and func.value.id == "foul_guard")


POOL_FACTORIES = ("ProcessPoolExecutor", "Pool")
POOL_METHODS = ("map", "submit", "imap", "imap_unordered", "starmap", "apply_async", "map_async")
GUARDED_TARGETS = ("foul_guard.call_guarded", "functools.partial(foul_guard.call_guarded")


def unguarded_pools(source):
    """Process pools without ``initializer=foul_guard.install`` and pool tasks not run via ``call_guarded``."""
    bad = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in POOL_FACTORIES:
            keywords = {k.arg: ast.unparse(k.value) for k in node.keywords}
            if keywords.get("initializer") != "foul_guard.install":
                bad.append(ast.unparse(node))
        elif (name in POOL_METHODS and isinstance(func, ast.Attribute) and "pool" in ast.unparse(func.value).lower()
              and not (node.args and ast.unparse(node.args[0]).startswith(GUARDED_TARGETS))):
            bad.append(ast.unparse(node))
    return bad


@pytest.mark.parametrize("path", [p for p in study_modules() if p.name not in GUARD_EXEMPT], ids=_rel)
def test_static_every_process_pool_is_guarded(path):
    """macOS spawns pool workers: without the initializer they run unguarded (finding L1)."""
    assert unguarded_pools(path.read_text(encoding="utf-8")) == [], _rel(path)


def test_static_pool_scan_controls():
    good = ("with ProcessPoolExecutor(max_workers=2, initializer=foul_guard.install) as pool:\n"
            "    pool.map(functools.partial(foul_guard.call_guarded, f), xs)\n"
            "    pool.submit(foul_guard.call_guarded, f, 1)\n")
    assert unguarded_pools(good) == []
    for bad in ("ProcessPoolExecutor(max_workers=2)", "multiprocessing.Pool(2)",
                "ProcessPoolExecutor(initializer=print)", "pool.map(scan_archive, xs)",
                "pool.submit(functools.partial(scan_archive), 1)"):
        assert unguarded_pools(bad), bad


@pytest.mark.parametrize("path", [p for p in study_modules() if p.name not in GUARD_EXEMPT], ids=_rel)
def test_main_installs_guard_first(path):
    verdict = _main_install_first(ast.parse(path.read_text(encoding="utf-8")))
    assert verdict in (None, True), f"{_rel(path)}: main() must start with foul_guard.install()"


# --- runtime guard ----------------------------------------------------------

@pytest.fixture
def guard():
    foul_guard.uninstall()
    foul_guard.reset_violations()
    foul_guard.install()
    yield foul_guard
    foul_guard.uninstall()
    foul_guard.reset_violations()


@pytest.fixture
def legacy_files(tmp_path):
    (tmp_path / "site-data").mkdir()
    (tmp_path / "research" / "hypotheses_2026_09_12").mkdir(parents=True)
    paths = [tmp_path / "wmi_games_2020_21_to_2025_26.csv", tmp_path / "WMI_Search_Games_2019_2026.CSV",
             tmp_path / "site-data" / "manifest.json",
             tmp_path / "research" / "hypotheses_2026_09_12" / "cdnnba_2022_games.csv",
             tmp_path / "research" / "hypotheses_2026_09_12" / "box.csv",
             tmp_path / "research" / "hypotheses_2026_09_12" / "attendance.csv"]
    for p in paths:
        p.write_text("a,b\n1,2\n")
    return paths


def _openers():
    import pandas
    return {
        "builtins.open": lambda p: open(p).close(),
        "io.open": lambda p: io.open(p, "rb").close(),
        "os.open": lambda p: os.close(os.open(p, os.O_RDONLY)),
        "Path.open": lambda p: pathlib.Path(p).open().close(),
        "Path.read_text": lambda p: pathlib.Path(p).read_text(),
        "Path.read_bytes": lambda p: pathlib.Path(p).read_bytes(),
        "pandas.read_csv": lambda p: pandas.read_csv(p),
        "pandas.read_csv_kw": lambda p: pandas.read_csv(filepath_or_buffer=str(p)),
        "write_mode": lambda p: open(p, "a").close(),
        "io.FileIO": lambda p: io.FileIO(p).close(),
        "_io.FileIO": lambda p: _io.FileIO(str(p)).close(),
        "_io.open": lambda p: _io.open(p, "rb").close(),
        "tarfile.bltn_open": lambda p: tarfile.bltn_open(p, "rb").close(),
    }


@pytest.mark.parametrize("opener", sorted(_openers()))
def test_runtime_blocks_every_opener(legacy_files, guard, opener):
    fn = _openers()[opener]
    for path in legacy_files:
        with pytest.raises(foul_guard.LegacyOutcomeAccess):
            fn(path)
    assert len(guard.violations()) == len(legacy_files)


def test_runtime_blocks_symlink_and_allows_clean(legacy_files, tmp_path, guard):
    link = tmp_path / "innocent.csv"
    link.symlink_to(legacy_files[0])
    with pytest.raises(foul_guard.LegacyOutcomeAccess):
        open(link)
    clean = tmp_path / "possessions.csv"
    clean.write_text("x\n1\n")
    assert clean.read_text() == "x\n1\n"


def test_install_is_idempotent_and_uninstall_restores(legacy_files):
    original = open
    foul_guard.install()
    foul_guard.install()
    assert foul_guard.is_installed() and open is not original
    foul_guard.uninstall()
    assert not foul_guard.is_installed() and open is original
    assert pathlib.Path(legacy_files[0]).read_text()  # unguarded again (tmp copy only)
    foul_guard.reset_violations()


def test_real_legacy_artifacts_are_matched():
    """Lists file names only (never opens them) and checks each is refused."""
    found = list(ROOT.glob("wmi_*.csv")) + list((ROOT / "research" / "hypotheses_2026_09_12").glob("cdnnba_*_games.csv"))
    found += [p for p in (ROOT / "research" / "hypotheses_2026_09_12" / "cache").glob("*")
              if p.name.startswith(("box.csv", "attendance.csv"))]
    for name in ("box.csv", "attendance.csv", "research/hypotheses_2026_09_12/cache/box.csv"):
        assert foul_guard.is_forbidden(ROOT / name), name
    found += [p for p in (ROOT / "site-data").rglob("*") if p.is_file()] if (ROOT / "site-data").is_dir() else []
    for path in found:
        assert foul_guard.is_forbidden(path), path
    for allowed in ["research/hypotheses_2026_09_12/source_manifest.json", "cdnnba_2022.tar.xz",
                    "output/foul-study/stage1/possessions.parquet", "src/whistle_research/foul_archives.py"]:
        assert not foul_guard.is_forbidden(ROOT / allowed)


# --- L2M attendance allowance (Stage 2 crowd subset) ---------------------------------

CROWD_PATH = pathlib.Path(foul_guard.__file__).resolve().with_name(L2M_READER)
SCOPE_PROBE = """\
outcomes = []
with foul_guard.allow_l2m_attendance(path, usecols) as read:
    try:
        open(path).close()
        outcomes.append("opened inside with")
    except foul_guard.LegacyOutcomeAccess:
        outcomes.append("refused")
    frame = read()
    try:
        pathlib.Path(path).read_bytes()
        outcomes.append("opened after read")
    except foul_guard.LegacyOutcomeAccess:
        outcomes.append("refused")
try:
    read()
    outcomes.append("read after exit")
except foul_guard.LegacyOutcomeAccess:
    outcomes.append("refused")
return frame, outcomes
"""


def _as_read_attendance(body, filename=CROWD_PATH):
    """``body`` as a function named read_attendance compiled under ``filename`` (what the caller check sees)."""
    source = "def read_attendance(path, usecols):\n" + "".join(f"    {line}\n" for line in body.splitlines())
    namespace = {"foul_guard": foul_guard, "pathlib": pathlib}
    exec(compile(source, str(filename), "exec"), namespace)
    return namespace["read_attendance"]


@pytest.fixture
def l2m(tmp_path):
    from test_foul_crowd import l2m_root
    cache = l2m_root(tmp_path)
    return cache / "box.csv", cache / "attendance.csv"


def test_l2m_files_refused_outside_the_allowance(l2m, guard):
    import pandas
    for path in l2m:
        for read in (lambda: open(path), lambda: pandas.read_csv(path, usecols=[0]),
                     lambda: pandas.read_csv(path, usecols=["date"]), lambda: path.read_bytes()):
            with pytest.raises(foul_guard.LegacyOutcomeAccess):
                read()
    assert len(guard.violations()) == 8


def test_l2m_allowance_refuses_other_callers(l2m, guard, tmp_path):
    box, _ = l2m
    with pytest.raises(foul_guard.LegacyOutcomeAccess, match="only by foul_crowd.read_attendance"):
        foul_guard.allow_l2m_attendance(box, ["GAME_ID"])
    impostor = _as_read_attendance("return foul_guard.allow_l2m_attendance(path, usecols)",
                                   filename=tmp_path / "foul_crowd.py")
    with pytest.raises(foul_guard.LegacyOutcomeAccess, match="only by foul_crowd.read_attendance"):
        impostor(box, ["GAME_ID"])
    assert len(guard.violations()) == 2


@pytest.mark.parametrize("name,usecols", [
    ("box.csv", ["GAME_ID", "HOME_PTS"]), ("box.csv", ["OFFICIAL1"]), ("box.csv", []), ("box.csv", "GAME_ID"),
    ("box.csv", None), ("box.csv", ["GAME_ID", "GAME_ID"]), ("box.csv", ["attendance"]),
    ("attendance.csv", ["bkref_id", "home_score"]), ("attendance.csv", ["ATTENDANCE"]), ("attendance.csv", [0, 1]),
])
def test_l2m_allowance_refuses_other_columns(l2m, guard, name, usecols):
    path = l2m[0].with_name(name)
    reader = _as_read_attendance("with foul_guard.allow_l2m_attendance(path, usecols) as read:\n    return read()")
    with pytest.raises(foul_guard.LegacyOutcomeAccess, match="usecols"):
        reader(path, usecols)


def test_l2m_allowance_refuses_other_files(l2m, guard, tmp_path):
    reader = _as_read_attendance("with foul_guard.allow_l2m_attendance(path, usecols) as read:\n    return read()")
    for path in (l2m[0].with_name("assignments.csv"), l2m[0].with_name("wmi_games.csv"), tmp_path / "box.csv"):
        with pytest.raises(foul_guard.LegacyOutcomeAccess):
            reader(path, ["GAME_ID"])


def test_l2m_allowance_opens_the_file_only_during_read(l2m, guard):
    from test_foul_crowd import SCORE_SENTINEL
    box, bkref = l2m
    reader = _as_read_attendance(SCOPE_PROBE)
    frame, outcomes = reader(box, ["GAME_ID", "ATTENDANCE"])
    assert outcomes == ["refused", "refused", "refused"]
    assert list(frame.columns) == ["GAME_ID", "ATTENDANCE"] and not frame.isin([SCORE_SENTINEL]).any(axis=None)
    assert len(guard.violations()) == 2
    frame, outcomes = reader(bkref, ["attendance", "bkref_id"])
    assert list(frame.columns) == ["attendance", "bkref_id"] and outcomes == ["refused"] * 3


def _uses_argparse(tree):
    return any(isinstance(n, ast.Attribute) and n.attr == "ArgumentParser" for n in ast.walk(tree)) or any(
        isinstance(n, ast.Name) and n.id == "ArgumentParser" for n in ast.walk(tree))


def _has_main_guard(tree):
    return any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in tree.body)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        raise OSError("network disabled in foul-study guard tests")
    real_connect = socket.socket.connect

    def no_inet_connect(sock, address, *args, **kwargs):
        # Local AF_UNIX sockets stay allowed: Linux's default multiprocessing start method
        # (forkserver, Python 3.14) talks to its server over one. Only network families are refused.
        if sock.family == getattr(socket, "AF_UNIX", None):
            return real_connect(sock, address, *args, **kwargs)
        raise OSError("network disabled in foul-study guard tests")
    monkeypatch.setattr(socket.socket, "connect", no_inet_connect)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    monkeypatch.chdir(tmp_path)
    foul_guard.uninstall()
    foul_guard.reset_violations()
    yield tmp_path
    foul_guard.uninstall()
    foul_guard.reset_violations()


def _load(path):
    if path.parent == SRC:
        name = f"whistle_research.{path.stem}"
        return importlib.reload(sys.modules[name]) if name in sys.modules else importlib.import_module(name)
    spec = importlib.util.spec_from_file_location(f"_foul_stage_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("path", [p for p in study_modules() if p.name not in GUARD_EXEMPT], ids=_rel)
def test_runtime_import_and_help_under_guard(path, sandbox, monkeypatch):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if path.parent != SRC and not _has_main_guard(tree):
        pytest.skip("stage script without a __main__ guard; static checks only")
    foul_guard.install()
    module = _load(path)
    assert foul_guard.violations() == [], f"import of {_rel(path)} opened legacy artifacts"
    main = getattr(module, "main", None)
    if callable(main) and _uses_argparse(tree):
        foul_guard.uninstall()
        monkeypatch.setattr(sys, "argv", [path.stem, "--help"])
        try:
            main(["--help"]) if inspect.signature(main).parameters else main()
        except SystemExit:
            pass
        except foul_guard.LegacyOutcomeAccess:
            raise
        except Exception:  # only legacy access matters here; swallowed refusals are caught below
            pass
        assert foul_guard.is_installed(), f"{_rel(path)}: main() did not install foul_guard"
    assert foul_guard.violations() == [], f"{_rel(path)} opened legacy artifacts: {foul_guard.violations()}"


# --- outcome lock -----------------------------------------------------------

def test_protected_seasons_follow_registry():
    # The prospective season (amendment foul-predictor-v1.1) is protected in phases 1 and 2: phase 3 lifts only
    # after phase 2, and foul_lock decides it itself.
    assert foul_guard.protected_seasons(1) == (*foul_archives.PROTECTED_PHASE1, "2026-27")
    assert foul_guard.protected_seasons(2) == (*foul_archives.PROTECTED_PHASE2, "2026-27")
    assert set(foul_archives.DEVELOPMENT).isdisjoint(foul_guard.protected_seasons(1))
    with pytest.raises(ValueError):
        foul_guard.protected_seasons(3)


def test_summary_allowed_for_development_seasons():
    rows = [{"season": "2020-21", "outcome": 0}, {"season": "2021-22", "outcome": 1}]
    foul_guard.assert_no_protected_summary(rows, None)
    foul_guard.assert_no_protected_summary({"season": ["2020-21"], "outcome": [1]}, ["2020-21"])
    foul_guard.assert_no_protected_summary([{"game_id": "1"}], ["2021-22"])  # declared seasons suffice


@pytest.mark.parametrize("season", foul_archives.PROTECTED_PHASE1)
def test_summary_refused_for_phase1_seasons(season):
    rows = [{"season": "2020-21"}, {"season": season}]
    with pytest.raises(foul_guard.ProtectedOutcomeSummary):
        foul_guard.assert_no_protected_summary(rows, None)
    with pytest.raises(foul_guard.ProtectedOutcomeSummary):  # declared season alone is enough
        foul_guard.assert_no_protected_summary([{"season": "2020-21"}], [season])


def test_phase2_unlocks_only_training_seasons():
    foul_guard.assert_no_protected_summary([{"season": "2022-23"}, {"season": "2023-24"}], None, phase=2)
    with pytest.raises(foul_guard.ProtectedOutcomeSummary):
        foul_guard.assert_no_protected_summary([{"season": "2024-25"}], None, phase=2)


def test_summary_fails_closed_on_unknown_seasons():
    for rows, seasons in ([{"outcome": 1}], None), ([], None), ([], []), ([{"season": "2021"}], None), (None, None):
        with pytest.raises(foul_guard.ProtectedOutcomeSummary):
            foul_guard.assert_no_protected_summary(rows, seasons)


def test_summary_accepts_dataframe():
    pandas = pytest.importorskip("pandas")
    foul_guard.assert_no_protected_summary(pandas.DataFrame({"season": ["2020-21"], "outcome": [0]}), None)
    with pytest.raises(foul_guard.ProtectedOutcomeSummary):
        foul_guard.assert_no_protected_summary(pandas.DataFrame({"season": ["2025-26"], "outcome": [0]}), None)
    with pytest.raises(foul_guard.ProtectedOutcomeSummary):
        foul_guard.assert_no_protected_summary(pandas.DataFrame({"outcome": [0]}), None)


def test_main_install_rule_positive_and_negative_controls():
    good = "def main(argv=None):\n    '''Doc.'''\n    foul_guard.install()\n    parse(argv)\n"
    bad = "def main(argv=None):\n    parse(argv)\n    foul_guard.install()\n"
    assert _main_install_first(ast.parse(good)) is True
    assert _main_install_first(ast.parse(bad)) is False
    assert _main_install_first(ast.parse("x = 1")) is None


def test_runtime_harness_catches_swallowed_access(sandbox, legacy_files):
    """A module that opens a legacy file and swallows the refusal is still recorded."""
    script = sandbox / "stage_probe.py"
    script.write_text(
        "import argparse\nfrom whistle_research import foul_guard\n"
        f"def main(argv=None):\n    foul_guard.install()\n    try:\n        open({str(legacy_files[0])!r})\n"
        "    except Exception:\n        pass\n    argparse.ArgumentParser().parse_args(argv)\n"
        "if __name__ == '__main__':\n    main()\n")
    module = _load(script)
    module.main([])
    assert foul_guard.violations() == [str(legacy_files[0])]


# --- pool workers (macOS start method is spawn: workers do not inherit the guard) ----------

def test_guarded_pool_worker_refuses_and_reports_to_the_parent(legacy_files, guard):
    decoy = legacy_files[0]
    with ProcessPoolExecutor(max_workers=1, initializer=foul_guard.install) as pool:
        with pytest.raises(foul_guard.LegacyOutcomeAccess):
            pool.submit(pathlib.Path.read_bytes, decoy).result()
        # A task that swallows the refusal (read_mime_types catches OSError) still fails in the parent.
        with pytest.raises(foul_guard.LegacyOutcomeAccess):
            pool.submit(foul_guard.call_guarded, mimetypes.read_mime_types, str(decoy)).result()
        clean = decoy.with_name("clean.txt")
        clean.write_text("text/x-clean cln\n")
        assert pool.submit(foul_guard.call_guarded, mimetypes.read_mime_types, str(clean)).result()[
            ".cln"] == "text/x-clean"


def test_unguarded_pool_worker_is_the_hole_the_initializer_closes(legacy_files, guard):
    """Negative control: a plain spawn worker opens the decoy and the parent never hears of it."""
    with ProcessPoolExecutor(max_workers=1) as pool:
        assert pool.submit(mimetypes.read_mime_types, str(legacy_files[0])).result() is not None
    assert guard.violations() == []


# --- end-to-end smoke runs on a fixture root with decoys -------------------------------------

LEGACY = pathlib.Path("research") / "hypotheses_2026_09_12"
ATL, BOS = 1610612737, 1610612738


def _archive_member_bytes(rows):
    header = sorted({k for row in rows for k in row})
    lines = [",".join(header)] + [",".join(str(row.get(k, "")) for k in header) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def _write_tar(path, member, data):
    with tarfile.open(path, "w:xz") as archive:
        info = tarfile.TarInfo(member)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return path.read_bytes()


def _smoke_root(root, symlink_archive_to_decoy=False):
    """A real-layout root: one regular-season archive, assignments.csv, and decoy legacy files."""
    cache = root / LEGACY / "cache"
    cache.mkdir(parents=True)
    decoys = [root / "wmi_games_decoy.csv", root / "site-data" / "games.json", cache / "box.csv",
              cache / "attendance.csv", root / LEGACY / "cdnnba_2020_games.csv"]
    for decoy in decoys:
        decoy.parent.mkdir(parents=True, exist_ok=True)
        decoy.write_text("game_id,outcome\n0022000001,1\n")
    rows = []
    for n, (team, home, away, kind, sub, period, official) in enumerate([
            ("", 0, 0, "period", "start", 1, ""), (ATL, 2, 0, "2pt", "jumpshot", 1, ""),
            (BOS, 2, 2, "2pt", "jumpshot", 1, ""), (BOS, 2, 2, "foul", "personal", 1, 7),
            (ATL, 2, 2, "turnover", "bad pass", 2, 8), (BOS, 2, 2, "violation", "kicked ball", 3, 9),
            ("", 2, 2, "period", "end", 4, "")], 1):
        rows.append({"gameId": "22000001", "actionNumber": n, "orderNumber": n, "actionType": kind,
                     "subType": sub, "teamId": team, "teamTricode": {ATL: "ATL", BOS: "BOS"}.get(team, ""),
                     "possession": team, "period": period, "clock": "PT11M00S", "scoreHome": home,
                     "scoreAway": away, "officialId": official,
                     "timeActual": f"2021-01-03T00:{30 + n:02d}:00Z"})
    name = "cdnnba_2020.tar.xz"
    if symlink_archive_to_decoy:  # inside the cache directory, so safe_path accepts it
        decoy = cache / "wmi_games_cached_decoy.csv"
        decoy.write_text("game_id,outcome\n0022000001,1\n")
        (cache / name).symlink_to(decoy)
        blob = decoy.read_bytes()
    else:
        blob = _write_tar(cache / name, "cdnnba_2020.csv", _archive_member_bytes(rows))
    assignments = (b"game_id,game_date,season,home_team_id,away_team_id,official1_code,official2_code,"
                   b"official3_code,official4_code\n0022000001,01/02/2021,22020,1610612737,1610612738,7,8,9,\n")
    (cache / "assignments.csv").write_bytes(assignments)
    manifest = [{"file": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                for n, b in ((name, blob), ("assignments.csv", assignments),
                             ("box.csv", (cache / "box.csv").read_bytes()))]
    (root / LEGACY / "source_manifest.json").write_text(json.dumps(manifest))
    return name


@pytest.fixture
def smoke(sandbox):
    yield sandbox
    assert foul_guard.violations() == [], foul_guard.violations()


def test_smoke_foul_metadata_main_end_to_end(smoke):
    name = _smoke_root(smoke)
    from whistle_research import foul_metadata
    foul_metadata.main(["--output", str(smoke / "meta"), "--root", str(smoke), "--archive", name, "--workers", "1"])
    assert foul_guard.is_installed()
    text = (smoke / "meta" / "games.csv").read_text()
    assert "0022000001" in text and "crew_pbp" not in text and "7|8|9" in text


def test_smoke_foul_metadata_worker_refuses_seeded_decoy(smoke):
    """The archive path resolves to a decoy outcome file; the refusal happens in the worker."""
    name = _smoke_root(smoke, symlink_archive_to_decoy=True)
    from whistle_research import foul_metadata
    with pytest.raises(foul_guard.LegacyOutcomeAccess):
        foul_metadata.main(["--output", str(smoke / "meta"), "--root", str(smoke), "--archive", name,
                            "--workers", "1"])
    assert foul_guard.violations() == []  # recorded in the worker, re-raised in the parent
    assert not (smoke / "meta").exists()


def test_smoke_foul_cohort_main_end_to_end_and_seeded_refusal(smoke, capsys):
    from test_foul_cohort import setup
    from whistle_research import foul_cohort
    for decoy in (smoke / "wmi_games_decoy.csv", smoke / "site-data" / "x.json"):
        decoy.parent.mkdir(exist_ok=True)
        decoy.write_text("game_id,outcome\n")
    metadata, _ = setup(smoke)
    code = foul_cohort.main(["--metadata", str(metadata), "--output", str(smoke / "out"), "--root", str(smoke),
                             "--workers", "1"])
    assert code == 0 and json.loads(capsys.readouterr().out)["ok"] is True
    with pytest.raises(foul_guard.LegacyOutcomeAccess):
        foul_cohort.main(["--metadata", str(smoke / "wmi_games_decoy.csv"), "--output", str(smoke / "out2"),
                          "--root", str(smoke), "--workers", "1"])
    foul_guard.reset_violations()  # the seeded refusal is expected; the smoke fixture checks the rest


def test_smoke_foul_stage1_census_workers_and_main_fail_closed(smoke):
    from whistle_research import foul_metadata, foul_stage1
    name = _smoke_root(smoke)
    foul_metadata.main(["--output", str(smoke / "meta"), "--root", str(smoke), "--archive", name, "--workers", "1"])
    census = foul_stage1.label_census(smoke, [name], 1)
    assert census[0]["games"] == 1 and "unsupported_label_events" not in census[0]
    # main() on the fixture: an empty ESPN snapshot fails closed before anything is written.
    for raw in ("espn", "espn_legacy"):
        (smoke / raw).mkdir()
        (smoke / raw / "manifest.json").write_text("[]")
    from whistle_research import schedule
    report = smoke / "espn_report.json"
    schedule.write_json(report, schedule.compare_metadata(smoke / "espn", smoke / "meta" / "games.csv",
                                                          legacy_raw=smoke / "espn_legacy"))
    (smoke / "cohort").mkdir()
    (smoke / "cohort" / "receipt.json").write_text(json.dumps({"ok": True, "failures": []}))
    with pytest.raises(foul_stage1.Stage1Error, match="verification errors"):
        foul_stage1.main(["--output", str(smoke / "report"), "--root", str(smoke), "--metadata-dir",
                          str(smoke / "meta"), "--cohort-dir", str(smoke / "cohort"), "--espn-raw",
                          str(smoke / "espn"), "--espn-legacy-raw", str(smoke / "espn_legacy"), "--espn-report",
                          str(report), "--workers", "1"])
    assert foul_guard.is_installed() and not (smoke / "report").exists()


def test_smoke_foul_stage1_census_worker_refuses_seeded_decoy(smoke):
    from whistle_research import foul_stage1
    name = _smoke_root(smoke, symlink_archive_to_decoy=True)
    foul_guard.install()
    with pytest.raises(foul_guard.LegacyOutcomeAccess):
        foul_stage1.label_census(smoke, [name], 1)


def test_forbidden_predictors_are_refused():
    foul_guard.assert_no_forbidden_predictors(["crew_prior_rate", "score_margin_bucket", "period"])
    for column in ("crew_pbp", "N_PBP_OFFICIALS", "crew_known", "crew_source", "outcome", "crew_pbp_everywhere"):
        with pytest.raises(foul_guard.ForbiddenPredictor):
            foul_guard.assert_no_forbidden_predictors(["period", column])


def test_pbp_crew_columns_need_the_sensitivity_opt_in():
    """Stage 2 review L5: any `pbp` word is a call-derived crew quantity, refused by pattern, not by name."""
    for column in ("crew_rate_mean_pbp", "crew_defense_bias_pbp", "crew_pbp_rate", "n_pbp_x", "PBP_crew"):
        with pytest.raises(foul_guard.ForbiddenPredictor):
            foul_guard.assert_no_forbidden_predictors(["period", column])
        foul_guard.assert_no_forbidden_predictors(["period", column], allow_pbp_sensitivity=True)
    for column in ("crew_pbp", "n_pbp_officials", "crew_pbp_everywhere", "crew_source"):  # exact names: always
        with pytest.raises(foul_guard.ForbiddenPredictor):
            foul_guard.assert_no_forbidden_predictors([column], allow_pbp_sensitivity=True)
    foul_guard.assert_no_forbidden_predictors(["crew_rate_mean", "crew_defense_bias", "pbpx_rate", "pbps"])


# --- Stage 1 cohort outcome files (second review L1/spec-F1) ---------------------------------

COHORT_NAMES = ("rows.selected.jsonl", "rows_cdnnba_2023.jsonl", "team_foul_states.jsonl",
                "parts/cdnnba_po_2024.selected.jsonl", "parts/cdnnba_2025.states.jsonl")


@pytest.fixture
def cohort_files(tmp_path):
    paths = []
    for name in COHORT_NAMES:
        path = tmp_path / "cohort_v8" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"game_id": "0022300001", "possession_number": 1, "season": "2023-24",
                                    "game_type": "regular_season", "date": "2023-10-24", "outcome": 1,
                                    "defense_counted_fouls": 1}) + "\n")
        paths.append(path)
    return paths


def test_cohort_outcome_files_are_refused_by_name(cohort_files, tmp_path, guard):
    """The reviewer's bypass: read rows.selected.jsonl with pandas and average `outcome` by season."""
    import pandas
    with pytest.raises(foul_guard.CohortFileAccess):
        pandas.read_json(cohort_files[0], lines=True).groupby("season").outcome.mean()
    for path in cohort_files:
        for read in (lambda: open(path).close(), lambda: path.read_text(), lambda: path.read_bytes(),
                     lambda: pandas.read_json(path, lines=True), lambda: os.close(os.open(path, os.O_RDONLY)),
                     lambda: io.FileIO(path).close()):
            with pytest.raises(foul_guard.CohortFileAccess):
                read()
    link = tmp_path / "innocent.json"
    link.symlink_to(cohort_files[0])
    with pytest.raises(foul_guard.CohortFileAccess):
        open(link)
    with pytest.raises(foul_guard.CohortFileAccess):
        foul_guard.allow_cohort_files(cohort_files[:1])  # only foul_lock may grant access
    assert len(guard.violations()) == 1 + 6 * len(cohort_files) + 2
    for name in ("cohort_ledger.csv", "exclusion_table.csv", "receipt.json", "games.csv", "rows.csv",
                 "vocabulary.json"):
        assert not foul_guard.is_cohort_outcome_file(tmp_path / name), name


def _fake_stage1(tmp_path, name, function):
    """A function named like a registered Stage 1 user, defined in another file (must not be allowed)."""
    # One directory per fake: two same-length fakes written into one file within the same second would reuse a
    # stale __pycache__ entry (mtime + size match) and load the previous function.
    path = tmp_path / "impostors" / function / name
    path.parent.mkdir(parents=True)
    path.write_text(f"def {function}(p):\n    return open(p).read()\n")
    spec = importlib.util.spec_from_file_location(f"_fake_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, function)


def test_registered_stage1_users_are_recognised_on_the_stack(cohort_files, tmp_path, guard):
    from whistle_research import foul_stage1
    games = foul_stage1.read_selected(cohort_files[0])  # identity fields only (Stage 1 report)
    assert set(games) == {"0022300001"}
    assert set(games["0022300001"]) == {"season", "game_type", "dates", "possessions"}  # no outcome kept
    assert len(foul_stage1._sha(cohort_files[0])) == 64
    assert guard.violations() == []
    for name, function in foul_guard.COHORT_FILE_USERS:
        impostor = _fake_stage1(tmp_path, name, function)  # same file and function name, wrong directory
        with pytest.raises(foul_guard.CohortFileAccess):
            impostor(cohort_files[0])
    assert len(guard.violations()) == len(foul_guard.COHORT_FILE_USERS)


def test_real_cohort_outcome_files_are_matched():
    """Lists file names only (never opens them)."""
    cohort = ROOT / "output" / "foul-study" / "stage1" / "cohort_v8_r2"
    names = sorted(p.name for p in cohort.glob("*.jsonl")) if cohort.is_dir() else list(COHORT_NAMES)
    assert names
    for name in names:
        assert foul_guard.is_cohort_outcome_file(cohort / name), name


# --- superseded Stage 2 runs (second review L1 residual) -------------------------------------------

def test_superseded_stage2_runs_are_refused_whole(tmp_path, guard, monkeypatch):
    stage2 = ROOT / "output" / "foul-study" / "stage2"
    for rel in ("crowd_v2/crowd_report.json", "crowd.console.log", "crowd_v2.console.log", "features/receipt.json",
                "features/targets/manifest.json", "state_v2/receipt.json", "sequences_v1/receipt.json",
                "sequences_v2/index.npz", "report_v2/feature_coverage.csv", "dev_sanity/result.json",
                "features_v2/locked/features/2020-21.pkl", "features_v3/receipt.json",
                "features_v3/locked/features/2025-26.pkl", "report_v3/feature_coverage.csv",
                "dev_sanity_v3/result.json", "features_v3.console.log", "report_v3.console.log",
                "features_v4/receipt.json", "report_v4/lineup_audit.csv", "dev_sanity_v4/result.json",
                "report_v4.console.log"):
        assert foul_guard.is_superseded_run_file(stage2 / rel), rel
    for rel in ("crowd_v3/crowd_report.json", "crowd_v3.console.log", "crowd_v20/x.json", "state_v3/receipt.json",
                "sequences_v3/index.npz", "features_v5/receipt.json", "report_v5/feature_coverage.csv",
                "dev_sanity_v5/result.json", "features_v30/x.json", "features_v40/x.json"):
        assert not foul_guard.is_superseded_run_file(stage2 / rel), rel
    assert set(foul_guard.CURRENT_STAGE2_RUNS).isdisjoint(
        {rel.rsplit("/", 1)[-1] for rel in foul_guard.SUPERSEDED_STAGE2_RUNS})
    # Runtime: a scratch checkout (the guard's own root) with a superseded run and log; open its files every way.
    root = pathlib.Path(os.path.realpath(tmp_path)) / "repo"
    run = root / "output" / "foul-study" / "stage2" / "crowd_v2"
    run.mkdir(parents=True)
    (run / "crowd_report.json").write_text("{}")
    log = run.parent / "crowd_v2.console.log"
    log.write_text("x")
    monkeypatch.setattr(foul_guard, "_REPO_ROOT", root)
    for path in (run / "crowd_report.json", log):
        for read in (lambda: open(path).close(), lambda: path.read_text(), lambda: json.loads(path.read_bytes())):
            with pytest.raises(foul_guard.TargetFileAccess):
                read()
    assert len(guard.violations()) == 6


# --- copies of Stage 2 outputs outside the bound runs (amendment foul-predictor-v1.1, 2026-12-12) ------------------

S2 = "output/foul-study/stage2"
DEV_COPY = "output/foul-study/stage4dev/run1/stage2dev"   # the layout of the removed development copies
DEV_LOGS = "output/foul-study/stage4dev/run1/logs"
BUILD = "output/foul-study/prospective/stage2_build"
BUILD_RECORD = {"schema": "foul-prospective-build-v1", "season": "2026-27",
                "registry_dir": "research/foul_prospective_2026_27", "location": BUILD,
                "receipts": {f"{d}/receipt.json": hashlib.sha256(b"x").hexdigest()
                             for d in ("state", "sequences", "features")}}
# Context entries (created first; never asserted on): run markers that make a directory a Stage 2 run.
STAGE2_CONTEXT = (
    f"{DEV_COPY}/state/targets/manifest.json", f"{DEV_COPY}/features/data_dictionary.json",
    f"{DEV_COPY}/sequences/vocabulary.json", f"{DEV_COPY}/locked_only/locked/game/manifest.json",
    f"{DEV_COPY}/report_v5/x.txt", "output/foul-study/backup/sequences_x/index.npz",
    f"{S2}/state_v3/targets/manifest.json", f"{S2}/features_v5/data_dictionary.json",
    f"{S2}/sequences_v3/vocabulary.json", f"{BUILD}/state/targets/manifest.json",
    f"{BUILD}/features/data_dictionary.json", f"{BUILD}/other/targets/manifest.json",
    "output/foul-study/prospective/bad_schema/state/targets/manifest.json",
    "output/foul-study/prospective/linked_record/state/targets/manifest.json",
)
# Every refused kind: (path relative to the repository root, words of the reported kind).
REFUSED_COPIES = (
    (f"{DEV_COPY}/state/receipt.json", "Stage 2 receipt"),
    (f"{DEV_COPY}/features/receipt.json", "Stage 2 receipt"),
    (f"{DEV_COPY}/sequences/receipt.json", "Stage 2 receipt"),
    (f"{DEV_COPY}/locked_only/receipt.json", "Stage 2 receipt"),
    (f"{DEV_COPY}/features/lineups.pkl", "lineups.pkl"),
    (f"{DEV_COPY}/sequences/index.npz", "index.npz"),
    (f"{DEV_COPY}/state/state_raw.pkl", "state_raw.pkl"),
    (f"{DEV_COPY}/crowd/crowd_report.json", "crowd_report.json"),
    (f"{DEV_COPY}/report_v5/alignment.json", "alignment.json"),
    (f"{DEV_COPY}/report_v5/lineup_audit.csv", "lineup_audit.csv"),
    (f"{DEV_COPY}/report_v5/feature_coverage.csv", "feature_coverage.csv"),
    (f"{DEV_COPY}/dev_sanity_v5/result.json", "sanity result"),
    (f"{DEV_LOGS}/s2_state.log", "build log"), (f"{DEV_LOGS}/s2_features.log", "build log"),
    (f"{DEV_LOGS}/s2_sequences.log", "build log"), (f"{DEV_LOGS}/s2_crowd.log", "build log"),
    (f"{DEV_LOGS}/s2_crowd_v2.log", "build log"), (f"{DEV_LOGS}/s3_state.log", "build log"),
    (f"{DEV_LOGS}/s4_sequences.log", "build log"), (f"{DEV_LOGS}/s2_dev_sanity.log", "build log"),
    (f"{DEV_LOGS}/s2_state.console.log", "build log"), (f"{DEV_LOGS}/features_v6.log", "build log"),
    (f"{DEV_LOGS}/crowd.log", "build log"),
    (f"{DEV_LOGS}/s5_report.log", "report, beside"),                 # beside s2_state.log
    (f"{DEV_LOGS}/features_v5.console.log", "build log"),           # a copy of an allowed log, elsewhere
    ("output/foul-study/backup/state_v3.console.log", "build log"),
    ("output/foul-study/backup/report.console.log", "report, beside"),   # beside a Stage 2 run directory
    (f"{DEV_COPY}/report_v5.console.log", "report, beside"),            # beside its own report directory
    ("output/foul-study/stage4dev/stage2dev.console.log", "build log"),
    ("research/foul_predictors_2026_12_11/stage4/alignment.json", "alignment.json"),
    ("research/other_2026/index.npz", "index.npz"),
    ("archive/old/crowd_report.json", "crowd_report.json"),
    (f"{BUILD}/other/receipt.json", "Stage 2 receipt"),                  # not in one of the build's Stage 2 dirs
    ("output/foul-study/prospective/bad_schema/state/receipt.json", "Stage 2 receipt"),
    ("output/foul-study/prospective/linked_record/state/receipt.json", "Stage 2 receipt"),
)
# Allowed places: the bound runs, their console logs, the committed report, the bound Stage 1 outputs, a
# prospective build.
ALLOWED_STAGE2 = (
    f"{S2}/state_v3/receipt.json", f"{S2}/features_v5/receipt.json",
    f"{S2}/sequences_v3/receipt.json", f"{S2}/sequences_v3/index.npz", f"{S2}/crowd_v3/crowd_report.json",
    f"{S2}/report_v5/alignment.json", f"{S2}/report_v5/lineup_audit.csv", f"{S2}/report_v5/feature_coverage.csv",
    f"{S2}/dev_sanity_v5/result.json", *(f"{S2}/{run}.console.log" for run in foul_guard.CURRENT_STAGE2_RUNS),
    "research/foul_predictors_2026_12_11/stage2/alignment.json",
    "research/foul_predictors_2026_12_11/stage2/lineup_audit.csv",
    "research/foul_predictors_2026_12_11/stage2/feature_coverage.csv",
    "output/foul-study/stage1/cohort_v8_r2/receipt.json", "output/foul-study/stage1/metadata_v2/build_receipt.json",
    "output/foul-study/stage1/metadata_v2/games.csv", "research/foul_sources_2026_12_11/stage1_receipt.json",
    f"{BUILD}/state/receipt.json", f"{BUILD}/sequences/index.npz", f"{BUILD}/sequences/receipt.json",
    f"{BUILD}/features/receipt.json",
)
# Stage 1, Stage 4 and other outputs that reuse generic names: never matched (no Stage 2 context).
NOT_STAGE2 = (
    "output/foul-study/stage4/final_v4/model_fit/receipt.json",
    "output/foul-study/stage4/final_v4/model_fit/manifest.json",
    "output/foul-study/stage4/final_v4/model_fit/oof_predictions.pkl",
    "output/foul-study/stage4/final_v4/model_fit/models/main.json",
    "output/foul-study/stage4/final_v4/frozen_models/receipt.json",
    "output/foul-study/stage4/final_v4/seq_final/models/gru/model_state.npz",
    "output/foul-study/stage4/final_v4/logs/fit_all.console.log",
    "output/foul-study/stage4/final_v4/logs/previews.console.log",
    "output/foul-study/stage4/tuning_preview/report.console.log",
    "output/foul-study/stage4/review/statistical/skeptic/s1_code.log",
    "output/foul-study/stage4/freeze_prep/dryrun_dev/runner_dev/receipt.json",
    "output/foul-study/stage4/freeze_prep/dryrun_dev/runner_dev/primary/result.json",
    "output/foul-study/stage4/freeze_prep/dryrun_dev/runner_dev/analysis_A/result.json",
    "output/foul-study/stage4/freeze_prep/dryrun_dev/replay_dev/receipt.json",
    "output/foul-study/stage4dev/run2/features_v5/model/fit/manifest.json",
    "output/foul-study/stage4dev/run2/features_v5/logs/chain.log",
    "output/foul-study/stage1/cohort_v8_r2.console.log",
    "output/foul-study/stage1/report_v2.console.log",
    "output/foul-study/stage1/report_v2/stage1_receipt.json",
    "output/foul-study/stage1/report_console.log", "output/v2/features-v6-reviewed-2026-11-02.log",
    "output/v2/foul-predictors-explore-2026-12-11/features-v3.log", "output/foul-study/stage4/x/state_probe.json",
    "output/foul-study/stage4/final_v4/logs/statefulness.log",
    "output/foul-study/stage1/cohort_v8/receipt.json",
    "research/foul_predictors_2026_12_11/freeze/freeze_manifest.json",
    "research/foul_predictors_2026_12_11/models/receipt.json",
    "research/foul_predictors_2026_12_11/results/scoring_ledger.json",
    "research/foul_predictors_2026_12_11/results/attempts/2024-25.json",
    "research/foul_prospective_2026_27/receipt.json",
    f"{BUILD}/prospective_build.json", f"{BUILD}/state/targets/manifest.json",
    f"{S2}/sequences_v3/locked/events/manifest.json",
    ".venv/lib/python3.14/site-packages/x/index.npz", ".git/lineups.pkl",
)


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def stage2_repo(tmp_path, monkeypatch):
    """A scratch repository root (``foul_guard._REPO_ROOT``) holding every case above, written before the guard."""
    root = pathlib.Path(os.path.realpath(tmp_path)) / "repo"
    for rel in (*STAGE2_CONTEXT, *(rel for rel, _ in REFUSED_COPIES), *ALLOWED_STAGE2, *NOT_STAGE2):
        if not (root / rel).exists():
            _touch(root / rel)
    for build in (BUILD, "output/foul-study/prospective/bad_schema"):
        record = dict(BUILD_RECORD, schema="other", location=build) if "bad_schema" in build else BUILD_RECORD
        (root / build / "prospective_build.json").write_text(json.dumps(record))
    linked = dict(BUILD_RECORD, location="output/foul-study/prospective/linked_record")
    real_record = _touch(tmp_path / "elsewhere" / "record.json", json.dumps(linked).encode())
    (root / "output/foul-study/prospective/linked_record/prospective_build.json").symlink_to(real_record)
    monkeypatch.setattr(foul_guard, "_REPO_ROOT", root)
    return root


def test_stage2_copies_are_refused_by_name_and_context(stage2_repo, guard, monkeypatch):
    import pandas
    root = stage2_repo
    for rel, words in REFUSED_COPIES:
        kind = foul_guard.stage2_artifact_kind(root / rel)
        assert kind is not None and words in kind, (rel, kind)
        assert not foul_guard.stage2_location_allowed(root / rel), rel
        assert foul_guard.is_unbound_stage2_artifact(root / rel), rel
    opens = 0
    for rel, _ in REFUSED_COPIES:
        path = root / rel
        readers = [lambda: open(path, "rb").close(), lambda: path.read_bytes(), lambda: os.open(path, os.O_RDONLY),
                   lambda: io.FileIO(path).close()]
        if path.suffix == ".csv":
            readers.append(lambda: pandas.read_csv(path))
        if path.suffix == ".pkl":
            readers.append(lambda: pandas.read_pickle(path))
        for read in readers:
            with pytest.raises(foul_guard.Stage2CopyAccess):
                read()
            opens += 1
    with pytest.raises(foul_guard.Stage2CopyAccess):   # writing a new copy is refused too
        (root / DEV_COPY / "sequences_v9" / "index.npz").parent.mkdir(parents=True)
        (root / DEV_COPY / "sequences_v9" / "index.npz").write_bytes(b"x")
    assert len(guard.violations()) == opens + 1
    # Case-insensitive names; a relative path from inside the repository.
    assert foul_guard.stage2_artifact_kind(root / DEV_COPY / "sequences" / "INDEX.NPZ") is not None
    monkeypatch.chdir(root / DEV_COPY)
    with pytest.raises(foul_guard.Stage2CopyAccess):
        open("features/lineups.pkl", "rb")


def test_stage2_copy_refusal_follows_links(stage2_repo, guard, tmp_path):
    root = stage2_repo
    # A link with an innocent name to a refused copy, and a link with a Stage 2 name to a file outside the repository.
    (root / "output" / "innocent.json").symlink_to(root / DEV_COPY / "crowd" / "crowd_report.json")
    outside = _touch(tmp_path / "outside" / "data.bin")
    (root / "output" / "index.npz").symlink_to(outside)
    for rel in ("output/innocent.json", "output/index.npz"):
        with pytest.raises(foul_guard.Stage2CopyAccess):
            open(root / rel, "rb")
    # A link anywhere to a bound run's file reads the bound file: allowed.
    (root / "output" / "bound_link.npz").symlink_to(root / S2 / "sequences_v3" / "index.npz")
    open(root / "output" / "bound_link.npz", "rb").close()


def read_as_prospective_reader(path):
    """Stands in for a registered reader of a prospective build's receipts (the tests register this code)."""
    return pathlib.Path(path).read_bytes()


def test_stage2_outputs_in_the_allowed_places_open(stage2_repo, guard, monkeypatch):
    import pandas
    root = stage2_repo
    monkeypatch.setattr(foul_guard, "_PROSPECTIVE_READER_CODES",
                        frozenset({(os.path.realpath(__file__), "read_as_prospective_reader")}))
    for rel in ALLOWED_STAGE2:
        assert foul_guard.stage2_location_allowed(root / rel), rel
        assert not foul_guard.is_unbound_stage2_artifact(root / rel), rel
        if rel.startswith(BUILD) and rel.endswith("/receipt.json"):
            # a prospective build's receipts: only for the registered readers (v1.1 guard review, COV-6)
            with pytest.raises(foul_guard.Stage2CopyAccess, match="read only by"):
                (root / rel).read_bytes()
            assert read_as_prospective_reader(root / rel) == b"x"
            continue
        assert (root / rel).read_bytes() == b"x"
        if rel.endswith(".csv"):
            pandas.read_csv(root / rel)
    # Each allowed Stage 2 name is matched (so the place, not the name, is what allows it).
    for rel in ALLOWED_STAGE2:
        if "stage1" not in rel and "foul_sources" not in rel:
            assert foul_guard.stage2_artifact_kind(root / rel) is not None, rel
    assert len(guard.violations()) == sum(rel.startswith(BUILD) and rel.endswith("/receipt.json")
                                          for rel in ALLOWED_STAGE2)


def test_stage4_and_other_outputs_are_never_matched(stage2_repo, guard):
    root = stage2_repo
    for rel in NOT_STAGE2:
        assert foul_guard.stage2_artifact_kind(root / rel) is None, rel
        assert (root / rel).read_bytes()
    # Outside the repository nothing is inspected (builders' own tests write Stage 2 runs to scratch directories).
    outside = root.parent / "scratch_run"
    for name in ("index.npz", "lineups.pkl", "crowd_report.json", "s2_state.log", "features_v5.console.log"):
        _touch(outside / name)
        assert foul_guard.stage2_artifact_kind(outside / name) is None
        open(outside / name, "rb").close()
    assert guard.violations() == []


def run(output, path):
    """Stands in for a registered builder (the test registers this function's code)."""
    return _builder_helper(pathlib.Path(path))


def _builder_helper(path):
    return path.read_bytes()


def test_a_registered_builder_opens_only_its_own_new_run(stage2_repo, guard, monkeypatch):
    root = stage2_repo
    monkeypatch.setattr(foul_guard, "_STAGE2_BUILDER_CODES",
                        frozenset({(os.path.realpath(__file__), "run")}))
    new_run = root / S2 / "state_v4"
    receipt = _touch(new_run / "receipt.json")
    _touch(new_run / "targets" / "manifest.json")
    assert foul_guard.is_unbound_stage2_artifact(receipt)
    assert run(new_run, receipt) == b"x"                     # its own new run, through a helper it calls
    assert run(str(new_run), receipt) == b"x"
    with pytest.raises(foul_guard.Stage2CopyAccess):        # another unbound run, even inside a builder
        run(new_run, root / DEV_COPY / "state" / "receipt.json")
    with pytest.raises(foul_guard.Stage2CopyAccess):        # its run, outside the builder
        receipt.read_bytes()
    with pytest.raises(foul_guard.Stage2CopyAccess):        # a function of that name not registered
        monkeypatch.setattr(foul_guard, "_STAGE2_BUILDER_CODES", frozenset())
        run(new_run, receipt)
    assert len(guard.violations()) == 3


def test_registered_builders_are_the_stage2_writers():
    """Every registered builder exists in the package, takes ``output`` and is recognised by its real code path."""
    import inspect
    assert set(foul_guard.STAGE2_BUILDERS) == {
        ("foul_state.py", "run"), ("foul_sequences.py", "run"), ("foul_features.py", "run"), ("foul_crowd.py", "run"),
        ("foul_stage2.py", "report"), ("foul_stage2.py", "dev_sanity"), ("foul_prospective.py", "build_stage2")}
    for name, function in foul_guard.STAGE2_BUILDERS:
        module = importlib.import_module(f"whistle_research.{name.removesuffix('.py')}")
        builder = getattr(module, function)
        assert foul_guard.STAGE2_BUILDER_OUTPUT_ARG in inspect.signature(builder).parameters, (name, function)
        assert (os.path.realpath(builder.__code__.co_filename), function) in foul_guard._STAGE2_BUILDER_CODES
    assert foul_guard.STAGE2_ALLOWED_FILES == tuple(
        f"output/foul-study/stage2/{run}.console.log" for run in foul_guard.CURRENT_STAGE2_RUNS)
    assert set(foul_guard.STAGE2_ALLOWED_DIRS) >= {f"output/foul-study/stage2/{run}"
                                                   for run in foul_guard.CURRENT_STAGE2_RUNS}
    assert not set(foul_guard.STAGE2_ALLOWED_DIRS) & {f"output/foul-study/stage2/{rel.rsplit('/', 1)[-1]}"
                                                      for rel in foul_guard.SUPERSEDED_STAGE2_RUNS}


def test_real_bound_stage2_runs_are_allowed_by_path_only():
    """The checkout's own bound runs and their console logs, by path only (nothing opened): allowed, and each
    matched Stage 2 name in them is a Stage 2 output (so only the place allows it). Skipped without Stage 2 runs."""
    stage2 = ROOT / "output" / "foul-study" / "stage2"
    if not (stage2 / "features_v5").is_dir():
        pytest.skip("no Stage 2 runs in this checkout")
    for run in foul_guard.CURRENT_STAGE2_RUNS:
        for path in [p for p in (stage2 / run).rglob("*") if p.is_file()] + [stage2 / f"{run}.console.log"]:
            assert foul_guard.stage2_location_allowed(path), path
            assert not foul_guard.is_unbound_stage2_artifact(path), path
    assert foul_guard.stage2_artifact_kind(stage2 / "features_v5" / "receipt.json") is not None
    assert foul_guard.stage2_artifact_kind(stage2 / "sequences_v3" / "index.npz") is not None


# --- v1.1 guard review fixes (2026-12-12) ---------------------------------------------------------------------------

@contextlib.contextmanager
def unguarded():
    """Write test files with the guard off (it refuses writing Stage 2 names too), then install it again."""
    foul_guard.uninstall()
    try:
        yield
    finally:
        foul_guard.install()


def _fake_checkout(root: pathlib.Path) -> pathlib.Path:
    """A directory the guard recognises as a checkout of this project (``.git`` and a regular foul_guard.py)."""
    (root / ".git").mkdir(parents=True)
    _touch(root / "src" / "whistle_research" / "foul_guard.py", b"# stand-in\n")
    return root


@pytest.fixture
def checkouts(tmp_path, monkeypatch):
    """A main checkout ``main`` and a worktree ``wt`` (the guard's own root), outside the temporary directory as far as
    the guard can tell (``_temp_dirs`` patched), plus a scratch clone nested in the main checkout's output/."""
    base = pathlib.Path(os.path.realpath(tmp_path))
    main, wt = _fake_checkout(base / "main"), _fake_checkout(base / "wt")
    clone = _fake_checkout(main / "output" / "foul-study" / "stage4" / "prefreeze" / "x" / "clone")
    for root in (main, clone):
        for rel in (f"{S2}/report_v4/lineup_audit.csv", f"{S2}/state_v2/receipt.json", f"{S2}/state_v2/targets/x.json",
                    f"{S2}/features_v4/receipt.json", f"{S2}/report_v4.console.log", f"{S2}/sequences_v2/index.npz",
                    f"{S2}/crowd_v2/crowd_report.json", f"{S2}/state_v3/receipt.json", f"{S2}/state_v3/targets/x.json",
                    f"{S2}/sequences_v3/index.npz", f"{DEV_COPY}/sequences/index.npz",
                    f"{DEV_COPY}/state/receipt.json", f"{DEV_COPY}/state/targets/manifest.json"):
            _touch(root / rel)
    monkeypatch.setattr(foul_guard, "_temp_dirs", lambda: ("/nonexistent-temp-dir/",))
    monkeypatch.setattr(foul_guard, "_REPO_ROOT", wt)
    return types.SimpleNamespace(base=base, main=main, wt=wt, clone=clone)


SUPERSEDED_IN_CHECKOUT = (f"{S2}/report_v4/lineup_audit.csv", f"{S2}/state_v2/receipt.json",
                          f"{S2}/features_v4/receipt.json", f"{S2}/report_v4.console.log",
                          f"{S2}/sequences_v2/index.npz", f"{S2}/crowd_v2/crowd_report.json")


def test_a_worktree_guard_refuses_the_main_checkouts_superseded_runs_and_copies(checkouts, guard):
    """COV-1: the rules hold under every checkout above a path, not only under the guard's own root."""
    main, clone = checkouts.main, checkouts.clone
    assert [root for root, _ in foul_guard.checkout_roots(str(clone / S2 / "state_v3" / "receipt.json"))] == [
        str(clone), str(main)]
    for root in (main, clone):
        for rel in SUPERSEDED_IN_CHECKOUT:
            assert foul_guard.is_superseded_run_file(root / rel), (root, rel)
            with pytest.raises(foul_guard.TargetFileAccess, match="superseded"):
                open(root / rel, "rb")
        for rel in (f"{DEV_COPY}/sequences/index.npz", f"{DEV_COPY}/state/receipt.json"):
            with pytest.raises(foul_guard.Stage2CopyAccess):
                (root / rel).read_bytes()
        # Each checkout's own bound runs are allowed, judged in the innermost checkout (a clone's are its own).
        for rel in (f"{S2}/state_v3/receipt.json", f"{S2}/sequences_v3/index.npz"):
            assert (root / rel).read_bytes() == b"x"
    # The same files seen from inside the clone (the clone is the guard's root) behave the same way.
    foul_guard._REPO_ROOT = clone
    with pytest.raises(foul_guard.TargetFileAccess, match="superseded"):
        open(main / SUPERSEDED_IN_CHECKOUT[0], "rb")
    assert (clone / S2 / "state_v3" / "receipt.json").read_bytes() == b"x"
    # A directory that only looks half like a checkout is not one: no rule applies outside every checkout.
    half = checkouts.base / "half"
    _touch(half / "src" / "whistle_research" / "foul_guard.py")
    _touch(half / S2 / "report_v4" / "lineup_audit.csv")
    assert foul_guard.checkout_roots(str(half / S2 / "report_v4" / "lineup_audit.csv")) == []
    assert (half / S2 / "report_v4" / "lineup_audit.csv").read_bytes() == b"x"
    assert len(guard.violations()) == 2 * (len(SUPERSEDED_IN_CHECKOUT) + 2) + 1


def test_checkouts_in_the_temporary_directory_are_not_inspected_unless_they_are_the_guards_own(tmp_path, guard,
                                                                                               monkeypatch):
    """Tests build synthetic study repositories (with .git and the package) in the temporary directory."""
    world = _fake_checkout(pathlib.Path(os.path.realpath(tmp_path)) / "world")
    path = _touch(world / S2 / "features" / "receipt.json")
    assert foul_guard.checkout_roots(str(path)) == []
    assert path.read_bytes() == b"x"
    monkeypatch.setattr(foul_guard, "_REPO_ROOT", world)
    with pytest.raises(foul_guard.TargetFileAccess, match="superseded"):
        path.read_bytes()


def _aliases(path: pathlib.Path) -> list[str]:
    """Other spellings of ``path`` that reach the same file on this machine (case, the macOS data-volume prefix)."""
    text, out = str(path), []
    upper = "/" + text.split("/")[1].upper() + text[len(text.split("/")[1]) + 1:]
    if upper != text and os.path.exists(upper) and os.path.samefile(upper, text):
        out.append(upper)
    data = "/System/Volumes/Data" + text
    if os.path.exists(data) and os.path.samefile(data, text):
        out.append(data)
    return out


def test_aliases_of_a_checkout_reach_the_same_rules(tmp_path, guard, monkeypatch):
    """COV-1: a case-changed or /System/Volumes/Data spelling of the checkout is the same checkout."""
    root = pathlib.Path(os.path.realpath(tmp_path)) / "repo"
    for rel in (f"{S2}/features_v4/receipt.json", f"{DEV_COPY}/sequences/index.npz",
                f"{DEV_COPY}/state/receipt.json", f"{DEV_COPY}/state/targets/manifest.json",
                f"{S2}/sequences_v3/index.npz"):
        _touch(root / rel)
    monkeypatch.setattr(foul_guard, "_REPO_ROOT", root)
    aliases = _aliases(root)
    if not aliases:
        pytest.skip("no alias spelling of the temporary directory on this file system")
    for alias in aliases:
        assert foul_guard.is_superseded_run_file(f"{alias}/{S2}/features_v4/receipt.json"), alias
        with pytest.raises(foul_guard.TargetFileAccess, match="superseded"):
            open(f"{alias}/{S2}/features_v4/receipt.json", "rb")
        for rel in (f"{DEV_COPY}/sequences/index.npz", f"{DEV_COPY}/state/receipt.json"):
            with pytest.raises(foul_guard.Stage2CopyAccess):
                open(f"{alias}/{rel}", "rb")
        # The bound place is judged by exact components: a changed-case spelling below the root is refused.
        upper = f"{alias}/{S2}/SEQUENCES_V3/index.npz"
        if os.path.exists(upper):
            with pytest.raises(foul_guard.Stage2CopyAccess):
                open(upper, "rb")
        assert open(f"{alias}/{S2}/sequences_v3/index.npz", "rb").read() == b"x"


SEASON_TABLE_COPIES = ("output/x/2024-25.pkl", "output/x/targets_bak/2024-25.pkl",
                       "output/x/locked_bak/features/2024-25.pkl", "output/x/feat/2024-25.pkl",
                       "output/y/targets/2024-25.pkl.gz", "output/y/locked/events/2024-25.cdnnba_2024.npz.xz",
                       "output/z/2025-26_old.pkl", "output/z/copy-of-2025-26.PKL", "elsewhere/2024-25.npz.bz2")


def test_season_tables_are_refused_wherever_they_lie(tmp_path, guard):
    """COV-2: a target or locked file moved up a level, under a renamed directory, renamed or compressed."""
    with unguarded():
        for rel in SEASON_TABLE_COPIES:
            _touch(tmp_path / rel)
    for rel in SEASON_TABLE_COPIES:
        path = tmp_path / rel
        assert foul_guard.is_season_table_file(path), rel
        for read in (lambda: open(path, "rb"), lambda: path.read_bytes(), lambda: os.open(path, os.O_RDONLY)):
            with pytest.raises(foul_guard.TargetFileAccess, match="season-labelled"):
                read()
    for name in ("2024-25.json", "manifest.json", "2024-2025.pkl", "12024-25.pkl", "season.pkl", "2024-25.csv"):
        path = _touch(tmp_path / "ok" / name)
        assert not foul_guard.is_season_table_file(path), name
        assert path.read_bytes() == b"x"
    assert len(guard.violations()) == 3 * len(SEASON_TABLE_COPIES)


def test_allowance_is_decided_on_the_resolved_path_and_the_layout_of_the_place(stage2_repo, guard):
    """COV-3: a link out of an allowed place allows nothing, and a copy nested in an allowed place is refused."""
    root = stage2_repo
    copy = root / "output" / "foul-study" / "stage4dev" / "copy"
    link = root / S2 / "features_v5" / "devlink"
    nested = (f"{S2}/state_v3/devcopy/sequences/index.npz", f"{S2}/state_v3/locked/devcopy/index.npz",
              f"{S2}/state_v3/targets/sub/index.npz", f"{S2}/report_v5/old/lineup_audit.csv",
              "research/foul_sources_2026_12_11/tmp/lineups.pkl", "research/foul_sources_2026_12_11/cache/x/index.npz",
              "research/foul_predictors_2026_12_11/stage2/v4/lineup_audit.csv")
    with unguarded():
        for rel in ("sequences/index.npz", "state/receipt.json", "state/targets/manifest.json",
                    "report/lineup_audit.csv"):
            _touch(copy / rel)
        link.symlink_to(os.path.relpath(copy, link.parent))
        for rel in nested:
            _touch(root / rel)
    for path in [link / "sequences" / "index.npz", link / "state" / "receipt.json",
                 link / "report" / "lineup_audit.csv", *(root / rel for rel in nested)]:
        assert not foul_guard.stage2_location_allowed(path), path
        with pytest.raises(foul_guard.Stage2CopyAccess):
            open(path, "rb")
    # The entries the bound places hold stay allowed (top level, targets/<store file>, locked/<table>/<store file>).
    for rel in (f"{S2}/state_v3/receipt.json", f"{S2}/state_v3/targets/manifest.json",
                f"{S2}/sequences_v3/locked/events/manifest.json", f"{S2}/features_v5/locked/features/2020-21.pkl",
                "research/foul_sources_2026_12_11/cache/cdnnba_2020.tar.xz"):
        assert foul_guard.stage2_location_allowed(root / rel), rel
    assert len(guard.violations()) == 3 + len(nested)


RENAMED_COPIES = (
    ("lineups_v2.pkl", "lineups"), ("lineups.pkl.gz", "lineups"), ("index_old.npz", "index"),
    ("index.npz.gz", "index"), ("alignment_v5.json", "alignment"), ("alignment.json.gz", "alignment"),
    ("lineup_audit_v4.csv", "lineup_audit"), ("lineup_audit.csv.gz", "lineup_audit"),
    ("crowd_report.dev.json", "crowd_report"), ("feature_coverage (1).csv", "feature_coverage"),
    ("state_v9.pkl.xz", "state"), ("features_v6.out", "build log"), ("sequences_v4.stdout", "build log"),
    ("s2_state.log.gz", "build log"), ("state_v3.console.log.gz", "build log"), ("crowd.err", "build log"))


def test_renamed_compressed_and_archived_copies_are_refused(stage2_repo, guard):
    """COV-5: version infixes, compression suffixes, log extensions and archives under output/foul-study."""
    import zipfile
    root = stage2_repo
    where = root / "output" / "foul-study" / "stage4dev" / "renamed"
    contexts = (f"{DEV_COPY}/state/receipt.json.gz", f"{DEV_COPY}/state/receipt_old.json",
                f"{DEV_COPY}/dev_sanity_v5/result.json.bz2")
    member = _touch(root.parent / "member" / "index.npz")
    archives = ("run.tar", "run.tar.xz", "run.tgz", "run.zip")
    with unguarded():
        for name, _ in RENAMED_COPIES:
            _touch(where / name)
        for rel in contexts:
            _touch(root / rel)
        for name in archives:
            if name.endswith(".zip"):
                with zipfile.ZipFile(where / name, "w") as handle:
                    handle.write(member, "sequences/index.npz")
            else:
                mode = "w:xz" if name.endswith(".xz") else "w:gz" if name.endswith(".tgz") else "w"
                with tarfile.open(where / name, mode) as handle:
                    handle.add(member, arcname="sequences/index.npz")
    for name, words in RENAMED_COPIES:
        path = where / name
        kind = foul_guard.stage2_artifact_kind(path)
        assert kind is not None and words in kind, (name, kind)
        with pytest.raises(foul_guard.Stage2CopyAccess):
            open(path, "rb")
    # A compressed or renamed receipt in a Stage 2 run directory and a compressed sanity result.
    for rel in contexts:
        with pytest.raises(foul_guard.Stage2CopyAccess):
            open(root / rel, "rb")
    # Archives under output/foul-study/ are refused (a member would be read in memory otherwise), elsewhere not.
    for name in archives:
        assert "archive" in foul_guard.stage2_artifact_kind(where / name)
        with pytest.raises(foul_guard.Stage2CopyAccess):
            if name.endswith(".zip"):
                zipfile.ZipFile(where / name).read("sequences/index.npz")
            else:
                tarfile.open(where / name).extractfile("sequences/index.npz").read()
    for rel in ("research/foul_sources_2026_12_11/cache/cdnnba_2020.tar.xz", "output/v2/inputs/datanba_2020.tar.xz",
                "output/foul-study/stage1/review/cdnnba_2025.tar.xz.heave_games.json"):
        assert foul_guard.stage2_artifact_kind(_touch(root / rel)) is None, rel
    # Free-named logs are not matched by name (a stated limit).
    for name in ("state_build.log", "build_features_v6.log", "nohup.out", "crowd-v3.log", "notes.txt"):
        assert foul_guard.stage2_artifact_kind(_touch(where / "free" / name)) is None, name
    assert len(guard.violations()) == len(RENAMED_COPIES) + len(contexts) + len(archives)


def test_a_receipt_beside_only_a_state_or_pre_review_table_is_a_stage2_receipt(stage2_repo, guard):
    """COV-8: the run-directory markers include the state*.pkl and pre-review table names, as the text says."""
    root = stage2_repo
    tables = ("state_v9.pkl", "game.pkl", "team_game.pkl", "2024-25.targets_raw.pkl", "index_v2.npz")
    with unguarded():
        for table in tables:
            _touch(root / "output" / "oldcopy" / table.replace(".", "_") / table)
            _touch(root / "output" / "oldcopy" / table.replace(".", "_") / "receipt.json")
    for table in tables:
        receipt = root / "output" / "oldcopy" / table.replace(".", "_") / "receipt.json"
        assert "Stage 2 receipt" in (foul_guard.stage2_artifact_kind(receipt) or ""), table
        with pytest.raises(foul_guard.Stage2CopyAccess):
            open(receipt, "rb")
    lone = _touch(root / "output" / "foul-study" / "stage4" / "model" / "receipt.json")
    _touch(lone.parent / "oof_predictions.pkl")
    assert foul_guard.stage2_artifact_kind(lone) is None
    assert len(guard.violations()) == 5


def _write_build(root: pathlib.Path, rel: str, record: dict | None = None) -> pathlib.Path:
    build = root / rel
    for name in ("state", "sequences", "features"):
        _touch(build / name / "receipt.json", f"{name} receipt".encode())
        _touch(build / name / "targets" / "manifest.json")
    _touch(build / "sequences" / "index.npz")
    receipts = {f"{n}/receipt.json": hashlib.sha256(f"{n} receipt".encode()).hexdigest()
                for n in ("state", "sequences", "features")}
    record = {**BUILD_RECORD, "location": rel, "receipts": receipts, **(record or {})}
    (build / "prospective_build.json").write_text(json.dumps(record))
    return build


def test_a_prospective_build_is_allowed_only_where_its_record_binds_it(stage2_repo, guard, monkeypatch):
    """COV-6: a forged three-field record, a whole-directory copy (record included) and files rebuilt under an old
    record allow nothing; a genuine build's receipts are read only by the registered readers."""
    import shutil
    root = stage2_repo
    monkeypatch.setattr(foul_guard, "_PROSPECTIVE_READER_CODES",
                        frozenset({(os.path.realpath(__file__), "read_as_prospective_reader")}))
    with unguarded():
        genuine = _write_build(root, "output/foul-study/prospective/genuine")
    assert foul_guard.checkout_location(genuine) == "output/foul-study/prospective/genuine"
    assert (genuine / "sequences" / "index.npz").read_bytes() == b"x"
    assert read_as_prospective_reader(genuine / "state" / "receipt.json") == b"state receipt"
    for name in ("state", "sequences", "features"):
        with pytest.raises(foul_guard.Stage2CopyAccess, match="read only by"):
            (genuine / name / "receipt.json").read_bytes()
    foul_guard.uninstall()
    copy = root / "output" / "foul-study" / "prospective" / "genuine_copy"
    shutil.copytree(genuine, copy)
    forged = root / "output" / "forged"
    for name in ("features", "sequences"):
        _touch(forged / name / "receipt.json")
        _touch(forged / name / "data_dictionary.json")
    _touch(forged / "sequences" / "index.npz")
    _touch(forged / "features" / "lineups.pkl")
    (forged / "prospective_build.json").write_text(json.dumps({k: BUILD_RECORD[k] for k in
                                                               ("schema", "season", "registry_dir")}))
    stale = _write_build(root, "output/foul-study/prospective/stale")
    (stale / "state" / "receipt.json").write_bytes(b"rebuilt state receipt")
    foul_guard.install()
    refused = [copy / "sequences" / "index.npz", copy / "state" / "receipt.json", forged / "sequences" / "index.npz",
               forged / "features" / "receipt.json", forged / "features" / "lineups.pkl", stale / "state" / "receipt.json"]
    for path in refused:
        assert not foul_guard.stage2_location_allowed(path), path
        with pytest.raises(foul_guard.Stage2CopyAccess, match="outside the bound"):
            read_as_prospective_reader(path)
    # The stale record still binds the directories whose receipts it records.
    assert foul_guard.stage2_location_allowed(stale / "sequences" / "index.npz")
    assert len(guard.violations()) == 3 + len(refused)


def test_openers_bound_at_import_and_descriptor_relative_opens_are_guarded(tmp_path, guard):
    """COV-7: bz2 and tokenize (so linecache) keep the open they imported; posix.open; os.open with dir_fd;
    /.vol and /.nofollow paths."""
    import bz2
    import linecache
    import posix
    import shutil
    import tokenize
    legacy = tmp_path / "wmi_synthetic.csv.bz2"
    with unguarded():
        target = _touch(tmp_path / "out" / "targets" / "2024-25.pkl", b"line one\n")
        with bz2.open(legacy, "wt") as handle:
            handle.write("game_id,wmi\n")
    with pytest.raises(foul_guard.LegacyOutcomeAccess):
        bz2.open(legacy, "rt").read()
    with pytest.raises(foul_guard.TargetFileAccess):
        tokenize.open(target)
    linecache.clearcache()
    assert linecache.getlines(str(target)) == []          # linecache swallows the refusal; it is still recorded
    assert str(target) in guard.violations()
    with pytest.raises(foul_guard.TargetFileAccess):
        posix.open(target, os.O_RDONLY)
    directory = os.open(tmp_path / "out" / "targets", os.O_RDONLY)
    try:
        for opener in (os.open, posix.open):
            with pytest.raises(foul_guard.TargetFileAccess):
                opener("2024-25.pkl", os.O_RDONLY, dir_fd=directory)
        handle = os.open("manifest_free.txt", os.O_WRONLY | os.O_CREAT, dir_fd=directory)  # resolved, then allowed
        os.close(handle)
    finally:
        os.close(directory)
    special = []
    if sys.platform == "darwin":
        info = os.stat(target)
        special = [f"/.vol/{info.st_dev}/{info.st_ino}", f"/.nofollow{target}", f"/.resolve/1{target}"]
    for path in special:
        with pytest.raises(foul_guard.TargetFileAccess, match="special"):
            open(path, "rb")
    # A descriptor-relative tree walk (shutil.rmtree) still works under the guard.
    _touch(tmp_path / "tree" / "a" / "b.txt")
    shutil.rmtree(tmp_path / "tree")
    assert not (tmp_path / "tree").exists()
    assert len(guard.violations()) == 1 + 1 + 1 + 1 + 2 + len(special)
