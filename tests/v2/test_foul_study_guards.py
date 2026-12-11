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


def offending_literals(source):
    bad = []
    for text in string_literals(source):
        low = text.lower()
        if any(s in low for s in FORBIDDEN_SUBSTRINGS):
            bad.append(text)
        elif any(c in low for c in "*?[") and any(c.isalnum() for c in low) and any(
                fnmatch.fnmatch(example, low) or fnmatch.fnmatch(example.rsplit("/", 1)[-1], low)
                for example in LEGACY_EXAMPLES):
            bad.append(text)
    return bad


@pytest.mark.parametrize("path", [p for p in study_modules() if p.name not in GUARD_EXEMPT], ids=_rel)
def test_static_no_legacy_outcome_paths(path):
    assert offending_literals(path.read_text(encoding="utf-8")) == [], _rel(path)


def test_exemptions_and_coverage():
    names = {p.name for p in study_modules()}
    assert GUARD_EXEMPT <= names and "foul_archives.py" in names
    assert GUARD_EXEMPT == {"foul_guard.py"}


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
    assert foul_guard.protected_seasons(1) == foul_archives.PROTECTED_PHASE1
    assert foul_guard.protected_seasons(2) == foul_archives.PROTECTED_PHASE2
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
