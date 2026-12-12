"""Independent replay (`research/foul_predictors_2026_12_11/stage5/independent_replay.py`, spec section 10P).

Independence: the script's static import graph (and a clean-interpreter import) never reaches the
main pipeline's feature/model/eval modules or plan_stage5. Agreement criterion: the tolerance
comparison and runner-result normalization. Plus the replay's own metric, bootstrap, decision,
reference-model, configuration and feature code on small synthetic inputs (no study data).
"""
import ast
import importlib.util
import json
import math
import os
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from whistle_research import foul_guard
from whistle_research.possessions import NormalizedEvent

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "whistle_research"
SCRIPT = ROOT / "research" / "foul_predictors_2026_12_11" / "stage5" / "independent_replay.py"


def _load():
    spec = importlib.util.spec_from_file_location("_foul_replay_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


replay = _load()


# --- independence ------------------------------------------------------------------------------

def _imports(path: Path) -> set[str]:
    """whistle_research module names imported anywhere in a file (static), incl. importlib calls."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("whistle_research."):
                    found.add(alias.name.split(".")[1])
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "whistle_research":
                found.update(alias.name for alias in node.names)
            elif node.module.startswith("whistle_research."):
                found.add(node.module.split(".")[1])
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if name in ("importlib.import_module", "__import__", "import_module") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.add(arg.value.removeprefix("whistle_research."))
                else:
                    found.add(f"<dynamic:{ast.unparse(arg)}>")
    return found


def _closure(start: Path, *, leaves=(), imports=_imports) -> dict[str, set[str]]:
    """{module: whistle_research imports} reached from ``start``; the imports of a module in ``leaves`` are listed
    but not followed (spec 10P: what foul_lock imports for its own lock evaluation is not the replay's import)."""
    graph, todo = {}, [("replay.py", start)]
    while todo:
        name, path = todo.pop()
        if name in graph:
            continue
        graph[name] = imports(path)
        if name in leaves:
            continue
        for dep in graph[name]:
            if not dep.startswith("<") and (SRC / f"{dep}.py").is_file():
                todo.append((dep, SRC / f"{dep}.py"))
    return graph


def _module_level_imports(path: Path) -> set[str]:
    """whistle_research modules a file imports when it is imported (module-level statements, including top-level
    ``if``/``try`` blocks; never function or class bodies)."""
    found = set()
    todo = list(ast.parse(path.read_text(encoding="utf-8")).body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found |= _imports_of(node)
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            todo.extend([*node.body, *getattr(node, "orelse", []), *getattr(node, "finalbody", []),
                         *(s for h in getattr(node, "handlers", []) for s in h.body)])
    return found


def _imports_of(node) -> set[str]:
    if isinstance(node, ast.Import):
        return {a.name.split(".")[1] for a in node.names if a.name.startswith("whistle_research.")}
    if node.module == "whistle_research":
        return {alias.name for alias in node.names}
    if (node.module or "").startswith("whistle_research."):
        return {node.module.split(".")[1]}
    return set()


# foul_lock functions that evaluate the outcome lock (from git, importing foul_spec / foul_freeze on the way) or, from
# amendment foul-predictor-v1.1, call into foul_prospective (the registry, phase 3 and the prospective build, whose
# verification imports the Stage 2 builders); the replay may only run them in its child interpreter (LOCK_CHILD),
# never in its own process.
LOCK_EVALUATING = {"summarize_guard", "load_targets", "lock_state", "locked_seasons", "_check", "_phase1", "_phase2",
                   "_local_spec_sha256", "_import_optional", "_bound_paths", "_freeze_tag", "_published",
                   "study_seasons", "_local_registry", "_phase3", "_season_labels", "_prospective_source",
                   "_tag_checkout_problems", "_ignored_code_problems", "_ls_files", "load_locked_arrays"}


def _foul_lock_functions_calling(names: set[str]) -> set[str]:
    """Top-level foul_lock functions whose bodies reference ``foul_prospective`` or call a function in ``names``."""
    tree = ast.parse((SRC / "foul_lock.py").read_text(encoding="utf-8"))
    out = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Attribute) and ast.unparse(sub.value) == "foul_prospective") or (
                        isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in names):
                    out.add(node.name)
    return out


def _foul_lock_attributes(path: Path) -> set[str]:
    return {node.attr for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Attribute) and ast.unparse(node.value) in ("foul_lock", "replay.foul_lock")}


def test_replay_import_graph_excludes_forbidden_modules():
    """Spec 10P: "modules that foul_lock imports for its own lock evaluation are not the replay's imports". The
    replay's static closure is followed with foul_lock as a leaf (its subtree, from v1.1 foul_prospective and the
    Stage 2 builders its build verification imports, is reached only through foul_lock); what the replay process
    loads when it imports foul_lock (module-level imports, transitively) must still hold no forbidden module; and the
    replay never calls a lock-evaluating foul_lock function in its own process. The runtime check
    (``assert_independent``) is tested separately."""
    graph = _closure(SCRIPT, leaves=("foul_lock",))
    reached = set(graph) | {d for deps in graph.values() for d in deps}
    forbidden = set(replay.FORBIDDEN_MODULES)
    assert {"foul_state", "foul_features", "foul_sequences", "foul_model", "foul_seqmodel", "foul_eval",
            "foul_analysis", "foul_runner", "foul_spec", "foul_freeze", "plan_stage5", "team_fouls"} <= forbidden
    assert not reached & forbidden, sorted(reached & forbidden)
    # spec 10P: foul_guard, foul_lock, foul_archives, foul_parser (with possessions and reconcile, reconstruction
    # only) are the only whistle_research modules it imports
    assert {"foul_archives", "foul_guard", "foul_lock", "foul_parser"} <= graph["replay.py"]
    assert graph["replay.py"] <= set(replay.ALLOWED_DIRECT) == {"foul_archives", "foul_guard", "foul_lock",
                                                                 "foul_parser", "possessions", "reconcile"}
    # Import time: everything foul_lock loads in the replay process (module-level imports only) is allowed.
    loaded = _closure(SRC / "foul_lock.py", imports=_module_level_imports)
    at_import = set(loaded) - {"replay.py"} | {d for deps in loaded.values() for d in deps}
    assert "foul_prospective" in at_import and not at_import & forbidden, sorted(at_import & forbidden)
    # Unresolved dynamic imports fail the closure wherever they occur, except foul_lock's, which sit only in the
    # lock-evaluating functions; the replay runs those in its child interpreter only (checked below).
    dynamic = {name: sorted(d for d in deps if d.startswith("<dynamic")) for name, deps in graph.items()}
    assert {name for name, deps in dynamic.items() if deps} <= {"foul_lock"}, dynamic
    # Every foul_lock function that calls into foul_prospective or imports dynamically is lock-evaluating (the
    # direct ones; load_locked_frame, which the replay calls in-process for development seasons only, evaluates
    # nothing there: _check skips the lock and _prospective_source returns before foul_prospective for them).
    direct = _foul_lock_functions_calling({"_import_optional"})
    assert direct <= LOCK_EVALUATING, sorted(direct - LOCK_EVALUATING)
    assert {"study_seasons", "_local_registry", "_phase3", "_season_labels"} <= LOCK_EVALUATING
    used = _foul_lock_attributes(SCRIPT)
    assert not used & LOCK_EVALUATING, sorted(used & LOCK_EVALUATING)
    assert "foul_lock.summarize_guard" in replay.LOCK_CHILD and "foul_lock.load_targets" in replay.LOCK_CHILD


def _child_code_imports() -> set[str]:
    """whistle_research modules imported by the code strings the replay runs in child interpreters (R5)."""
    found = set()
    for node in ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "whistle_research" in node.value \
                and ("import " in node.value):
            try:
                tree = ast.parse(node.value)
            except SyntaxError:
                continue
            for inner in ast.walk(tree):
                if isinstance(inner, ast.ImportFrom) and inner.module == "whistle_research":
                    found.update(alias.name for alias in inner.names)
                elif isinstance(inner, ast.ImportFrom) and (inner.module or "").startswith("whistle_research."):
                    found.add(inner.module.split(".")[1])
                elif isinstance(inner, ast.Import):
                    found.update(a.name.split(".")[1] for a in inner.names if a.name.startswith("whistle_research."))
    return found


def test_child_interpreters_import_only_allowed_modules():
    """R5: the code strings run in child interpreters import only modules spec 10P allows (foul_freeze is reached
    only through foul_lock's own lock evaluation)."""
    assert _child_code_imports() == {"foul_guard", "foul_lock"}
    assert not hasattr(replay, "FREEZE_CHILD") and "foul_freeze" not in replay.LOCK_CHILD


def test_replay_markers_share_the_runner_attempt_directory():
    """L-3 / R2: the runner's clean-checkout check allows its attempt directory; replay markers live there with a
    name that cannot collide with the runner's <season>.json markers."""
    from whistle_research import foul_runner
    assert replay.REPLAY_ATTEMPTS_RELDIR == foul_runner.ATTEMPTS_RELDIR
    assert replay._replay_marker("2024-25") == f"{foul_runner.ATTEMPTS_RELDIR}/replay-2024-25.json"
    assert replay._replay_marker("2024-25") != foul_runner._marker_rel("2024-25")
    assert replay.RESULTS_LEDGER_RELPATH == foul_runner.LEDGER_RELPATH


def test_import_scan_catches_positive_controls(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("from whistle_research import foul_features\nimport whistle_research.foul_model as m\n"
                   "def f():\n    from whistle_research.foul_eval import x\n"
                   "    importlib.import_module('whistle_research.foul_state')\n", encoding="utf-8")
    assert {"foul_features", "foul_model", "foul_eval", "foul_state"} <= _imports(bad)


def test_clean_interpreter_import_loads_no_forbidden_module():
    code = (f"import importlib.util, sys\nspec = importlib.util.spec_from_file_location('r', {str(SCRIPT)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "print(sorted(k.split('.')[1] for k in sys.modules if k.startswith('whistle_research.')))\n")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    loaded = set(json.loads(done.stdout.strip().replace("'", '"')))
    assert "foul_parser" in loaded
    assert not loaded & set(replay.FORBIDDEN_MODULES), sorted(loaded & set(replay.FORBIDDEN_MODULES))


def test_runtime_independence_check(monkeypatch):
    for name in list(sys.modules):  # other test modules in this process may have imported forbidden modules
        if name.startswith("whistle_research.") and name.split(".", 1)[1] in replay.FORBIDDEN_MODULES:
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "whistle_research.foul_model", object())
    assert replay.loaded_forbidden_modules() == ["foul_model"]
    with pytest.raises(replay.ReplayError, match="independence"):
        replay.assert_independent("test")


def test_pools_are_guarded_and_main_installs_guard_first():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    pools = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "ProcessPoolExecutor"]
    assert pools and all({k.arg: ast.unparse(k.value) for k in p.keywords}.get("initializer") == "foul_guard.install"
                         for p in pools)
    submits = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr in ("submit", "map") and "pool" in ast.unparse(n.func.value).lower()]
    assert submits and all(ast.unparse(n.args[0]) == "foul_guard.call_guarded" for n in submits)
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    assert ast.unparse(main.body[0]) == "foul_guard.install()"


def test_no_direct_target_or_legacy_reads():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "targets/" not in text and "read_pickle(args.targets" not in text
    for literal in (n.value for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Constant)
                    and isinstance(n.value, str) and "\x00" not in n.value):
        assert not foul_guard.is_forbidden(literal), literal


# --- agreement criterion --------------------------------------------------------------------------

def _summary(skills, intervals, decision):
    return {"seasons": {s: {"mcfadden": k, "ci95": list(i)} for s, k, i in zip(("2024-25", "2025-26"), skills,
                                                                              intervals)},
            "decision": decision}


def test_compare_identical_agrees():
    a = _summary((0.025, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), "useful")
    out = replay.compare_with_runner(a, json.loads(json.dumps(a)))
    assert out["agree"] and all(s["ok"] for s in out["seasons"].values()) and out["decision"]["same"]


@pytest.mark.parametrize("delta,ok", [(0.002, True), (-0.002, True), (0.00200001, False), (-0.0021, False)])
def test_skill_tolerance_boundary(delta, ok):
    a = _summary((0.025, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), "useful")
    b = _summary((0.025 + delta, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), "useful")
    out = replay.compare_with_runner(a, b)
    assert out["seasons"]["2024-25"]["checks"]["skill"] is ok
    assert out["agree"] is ok


@pytest.mark.parametrize("end,delta,ok", [(0, 0.0005, True), (1, -0.0005, True), (0, 0.000501, False),
                                          (1, 0.0006, False)])
def test_interval_tolerance_boundary(end, delta, ok):
    a = _summary((0.025, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), "useful")
    shifted = [-0.005, -0.004]
    shifted[end] += delta
    b = _summary((0.025, 0.022), ((-0.007, -0.006), tuple(shifted)), "useful")
    out = replay.compare_with_runner(a, b)
    assert out["seasons"]["2025-26"]["checks"]["ci_lo" if end == 0 else "ci_hi"] is ok
    assert out["agree"] is ok


def test_compare_requires_same_category_and_seasons():
    a = _summary((0.025, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), "useful")
    b = _summary((0.025, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), "real_but_below_bar")
    assert not replay.compare_with_runner(a, b)["agree"]
    b = _summary((0.025, 0.022), ((-0.007, -0.006), (-0.005, -0.004)), None)
    assert not replay.compare_with_runner(a, b)["agree"]
    b = {"seasons": {"2024-25": a["seasons"]["2024-25"]}, "decision": "useful"}
    out = replay.compare_with_runner(a, b)
    assert not out["agree"] and out["seasons"]["2025-26"]["reason"] == "season missing from runner"
    # one replayed season (no replay category yet): seasons decide, the category is not compared
    single = {"seasons": {"2024-25": a["seasons"]["2024-25"]}, "decision": None}
    out = replay.compare_with_runner(single, {"seasons": single["seasons"], "decision": None})
    assert out["agree"] and out["decision"]["compared"] is False


def test_normalize_runner_results_formats():
    whole = {"seasons": {"2024-25": {"mcfadden": 0.021, "delta_log_loss": {"mean": -0.006, "ci95": [-0.007, -0.005]}},
                         "2025-26": {"mcfadden_skill": 0.019, "delta_log_loss_ci95": [-0.004, -0.001]}},
             "decision": "Real but below the bar"}
    out = replay.normalize_runner_results([whole])
    assert out["decision"] == "real_but_below_bar"
    assert out["seasons"]["2024-25"] == {"mcfadden": 0.021, "ci95": [-0.007, -0.005]}
    per_season = [{"season": "2024-25", "skill": 0.021, "delta_log_loss": {"lo": -0.007, "hi": -0.005}},
                  {"season": "2025-26", "mcfadden": {"model": 0.019}, "ci95": [-0.004, -0.001],
                   "decision": {"category": "real_but_below_bar"}}]
    assert replay.normalize_runner_results(per_season) == out
    listed = {"per_season": [dict(per_season[0]), dict(per_season[1])], "category": "real-but-below-bar"}
    assert replay.normalize_runner_results([listed])["seasons"] == out["seasons"]


def test_normalize_runner_results_reads_foul_runner_shapes():
    decision = {"category": "useful", "label": "Useful: ...",
                "seasons": {"2024-25": {"skill": 0.024, "delta_mean_log_loss": -0.006,
                                        "delta_interval_95": [-0.007, -0.005], "statistical": True, "practical": True},
                            "2025-26": {"skill": 0.021, "delta_mean_log_loss": -0.004,
                                        "delta_interval_95": [-0.005, -0.003], "statistical": True,
                                        "practical": True}}}
    out = replay.normalize_runner_results([decision])
    assert out == {"decision": "useful", "seasons": {"2024-25": {"mcfadden": 0.024, "ci95": [-0.007, -0.005]},
                                                     "2025-26": {"mcfadden": 0.021, "ci95": [-0.005, -0.003]}}}
    steps = [{"season": s, "model": "main (calibrated as frozen)", "reference": "reference", "base_rate": 0.17,
              "bar": {"skill": v["skill"], "delta_mean_log_loss": v["delta_mean_log_loss"],
                      "delta_interval_95": v["delta_interval_95"], "statistical": True, "practical": True}}
             for s, v in decision["seasons"].items()]
    assert replay.normalize_runner_results([*steps, {"category": "useful"}]) == out


@pytest.mark.parametrize("bad", [
    [{"seasons": {"2024-25": {"mcfadden": 0.02}}}],                                   # no interval
    [{"season": "2024-25", "mcfadden": 0.02, "ci95": [-1, 0]}] * 2,                  # season twice
    [{"season": "2024-25", "mcfadden": 0.02, "ci95": [-1, 0], "decision": "great"}],  # unknown category
    [{"decision": "useful"}],                                                        # no season
    [{"season": "2024-25", "mcfadden": 0.02, "ci95": [-1, 0], "decision": "useful"},
     {"season": "2025-26", "mcfadden": 0.02, "ci95": [-1, 0], "decision": "unsupported"}],
])
def test_normalize_runner_results_fails_closed(bad):
    with pytest.raises(replay.ReplayError):
        replay.normalize_runner_results(bad)


# --- decision rule ---------------------------------------------------------------------------------

@pytest.mark.parametrize("seasons,category", [
    ([(True, True), (True, True)], "useful"),
    ([(True, True), (True, False)], "real_but_below_bar"),
    ([(True, False), (True, False)], "real_but_below_bar"),
    ([(False, True), (False, False)], "unsupported"),
    ([(True, True), (False, True)], "inconclusive"),
    ([(False, False), (True, False)], "inconclusive"),
    ([(True, True)], "useful"),
    ([(True, False)], "real_but_below_bar"),
    ([(False, True)], "unsupported"),
])
def test_decision_categories(seasons, category):
    per = [{"statistical": s, "practical": p} for s, p in seasons]
    assert replay.decide(per) == category


def test_season_conditions_use_strict_interval_and_bar():
    assert replay.season_conditions(0.02, (-0.01, -1e-9)) == {"statistical": True, "practical": True}
    assert replay.season_conditions(0.0199999, (-0.01, 0.0)) == {"statistical": False, "practical": False}


# --- metrics and bootstrap --------------------------------------------------------------------------

def test_log_loss_and_mcfadden_match_definitions():
    from sklearn.metrics import log_loss

    rng = np.random.default_rng(0)
    y = rng.integers(0, 2, 500)
    p = rng.uniform(0.01, 0.99, 500)
    assert math.isclose(replay.row_log_loss(y, p).mean(), log_loss(y, p), rel_tol=1e-12)
    base = 0.3
    expected = 1 - log_loss(y, p) / log_loss(y, np.full(500, base))
    assert math.isclose(replay.mcfadden(y, p, base), expected, rel_tol=1e-12)
    assert np.all(np.isfinite(replay.row_log_loss([1, 0], [0.0, 1.0])))      # clipped


def test_auc_matches_sklearn():
    from sklearn.metrics import roc_auc_score

    rng = np.random.default_rng(1)
    y = rng.integers(0, 2, 300)
    p = np.round(rng.uniform(size=300), 2)                                    # ties included
    assert math.isclose(replay.roc_auc(y, p), roc_auc_score(y, p), rel_tol=1e-12)


def test_paired_bootstrap_matches_reference_loop():
    rng = np.random.default_rng(2)
    games = np.repeat([f"g{i:03d}" for i in range(40)][::-1], rng.integers(5, 15, 40))
    delta = rng.normal(-0.01, 0.1, len(games))
    out = replay.paired_bootstrap(games, delta, seed=99, k=2, resamples=300)
    order = sorted(set(games))
    sums = np.array([delta[games == g].sum() for g in order])
    counts = np.array([(games == g).sum() for g in order], dtype=float)
    draws = np.random.default_rng([99, 2]).integers(len(order), size=(300, len(order)))
    stats = np.array([sums[d].sum() / counts[d].sum() for d in draws])
    assert out["ci95"] == pytest.approx(list(np.quantile(stats, [0.025, 0.975])), abs=1e-15)
    assert out["mean"] == pytest.approx(delta.mean(), abs=1e-15)
    assert out["games"] == 40 and out["seed"] == [99, 2]
    again = replay.paired_bootstrap(games[::-1], delta[::-1], seed=99, k=2, resamples=300)
    assert again["ci95"] == out["ci95"]                                         # row order irrelevant


def test_platt_fit_recovers_coefficients():
    rng = np.random.default_rng(3)
    p = rng.uniform(0.05, 0.6, 200_000)
    logit = np.log(p / (1 - p))
    y = (rng.uniform(size=p.size) < 1 / (1 + np.exp(-(0.2 + 1.3 * logit)))).astype(int)
    a, b = replay.platt_fit(y, p)
    assert a == pytest.approx(0.2, abs=0.05) and b == pytest.approx(1.3, abs=0.05)
    q = replay.platt_apply(p, a, b)
    assert np.all((q > 0) & (q < 1))


# --- reference model ------------------------------------------------------------------------------------

def _context_frame(n, seed):
    rng = np.random.default_rng(seed)
    clock = rng.uniform(0, 720, n)
    margin = rng.integers(-20, 21, n).astype(float)
    margin[rng.uniform(size=n) < 0.02] = np.nan
    frame = pd.DataFrame({
        "offense_home": rng.integers(0, 2, n).astype(float), "period": rng.integers(1, 6, n).astype(float),
        "clock": clock, "offense_margin": margin, "clock_squared": clock ** 2, "margin_squared": margin ** 2,
        "playoff": (rng.uniform(size=n) < 0.1).astype(float),
        "defense_team_fouls": rng.integers(0, 7, n).astype(float),
        "offense_team_fouls": rng.integers(0, 7, n).astype(float),
        "defense_in_penalty": rng.integers(0, 2, n).astype(float),
        "offense_in_penalty": rng.integers(0, 2, n).astype(float),
        "late_close": rng.integers(0, 2, n).astype(float),
        "offense_team_id": rng.integers(1, 9, n), "defense_team_id": rng.integers(1, 9, n),
    })
    frame.loc[rng.uniform(size=n) < 0.03, "defense_team_fouls"] = np.nan
    y = (rng.uniform(size=n) < 1 / (1 + np.exp(-(-1.6 + 0.002 * clock / 100 + 0.2 * frame["defense_in_penalty"])))
         ).astype(int)
    return frame, y.to_numpy()


def test_reference_reimplementation_equals_plan_stage5_pipeline():
    """The replay's own pipeline reproduces plan_stage5._pipeline on the same design (test-only import)."""
    from whistle_research import plan_stage5

    train, y = _context_frame(3000, 4)
    test, _ = _context_frame(800, 5)
    test.loc[:5, "offense_team_id"] = 99                                       # unseen team -> zeros
    assert tuple(plan_stage5.NUMERIC) == replay.REFERENCE_NUMERIC
    assert tuple(plan_stage5.CATEGORICAL) == replay.REFERENCE_TEAMS
    assert plan_stage5.MAX_ITER == replay.REFERENCE_MAX_ITER and plan_stage5.CLIP == replay.CLIP

    def design(frame):
        numeric = frame[list(plan_stage5.NUMERIC)].to_numpy(float)
        teams = frame[list(plan_stage5.CATEGORICAL)].to_numpy(float)
        return plan_stage5._design(numeric, teams, None, np.arange(len(frame)), with_history=False)

    theirs = plan_stage5._pipeline(2 * len(plan_stage5.NUMERIC), replay.REFERENCE_C).fit(design(train), y)
    ours = replay.fit_reference(train, y)
    np.testing.assert_allclose(replay.predict_reference(ours, test), theirs.predict_proba(design(test))[:, 1],
                               rtol=0, atol=1e-12)


# --- configuration -------------------------------------------------------------------------------------

def test_resolve_config_accepts_sidecar_and_manifest_shapes():
    flat = {"family": "HistGradientBoostingClassifier", "params": {"learning_rate": 0.03}, "best_iteration": 412,
            "calibration": {"a": 0.1, "b": 0.95}}
    out = replay.resolve_config(flat)
    assert out["family"] == "hgb" and out["n_iter"] == 412
    assert out["calibration"] == {"method": "platt", "intercept": 0.1, "slope": 0.95}
    assert out["fixed_params"] == replay.HGB_FIXED and out["fixed_params_checked"] is False
    block = {"family": "lightgbm", "params": {"num_leaves": 31}, "n_iter": 90, "calibration": None,
             "features": list(replay.MAIN_FEATURES), "design": replay.design_columns(replay.MAIN_FEATURES),
             "threads": {"threadpool_limits": 8, "lightgbm_num_threads": 8}, "fixed": dict(replay.LGBM_FIXED)}
    out = replay.resolve_config({"main_model": block, "models": {}})  # the freeze manifest
    assert out["family"] == "lightgbm" and out["n_iter"] == 90 and out["calibration"] == {"method": "none"}
    assert out["fixed_params"] == replay.LGBM_FIXED and out["fixed_params_checked"] and out["design_checked"]
    for bad in ({**block, "fixed": {**replay.LGBM_FIXED, "num_threads": 1}},
                {**block, "threads": {"threadpool_limits": 4}},
                {**block, "design": list(replay.MAIN_FEATURES)},
                {**block, "features": list(replay.MAIN_FEATURES)[::-1]}):
        with pytest.raises(replay.ReplayError):
            replay.resolve_config({"main_model": bad})


@pytest.mark.parametrize("value,expected", [
    (None, {"method": "none"}),
    ("none", {"method": "none"}),
    ({"a": 0.2, "b": 0.9}, {"method": "platt", "intercept": 0.2, "slope": 0.9}),   # foul_model sidecar map
    ({"intercept": 0.2, "slope": 0.9}, {"method": "platt", "intercept": 0.2, "slope": 0.9}),
    ({"method": "platt", "map": {"a": 0.2, "b": 0.9}}, {"method": "platt", "intercept": 0.2, "slope": 0.9}),
    ({"method": "none", "platt": None, "slope": 1.0, "intercept": 0.0}, {"method": "none"}),
])
def test_calibration_shapes(value, expected):
    assert replay._resolve_calibration(value) == expected


def test_calibration_shapes_fail_closed():
    for bad in ({"method": "isotonic"}, {"method": "platt", "intercept": 0.1}, 3):
        with pytest.raises(replay.ReplayError):
            replay._resolve_calibration(bad)


def test_main_design_codes_prev_end_as_indicators_and_keeps_column_order():
    table = pd.DataFrame({c: [1.0, 2.0] for c in replay.MAIN_FEATURES})
    table["prev_end"] = ["period_start", "made_fg"]
    x = replay.main_design(table)
    columns = replay.design_columns()
    j = columns.index("prev_end=made_fg")
    assert x.shape == (2, len(replay.MAIN_FEATURES) - 1 + len(replay.PREV_END)) and x.dtype == float
    block = x[:, j:j + len(replay.PREV_END)]
    assert block.sum(axis=1).tolist() == [1.0, 1.0] and block[0, 8] == 1.0 and block[1, 0] == 1.0
    order = ("prev_end", "clock")
    assert replay.main_design(table, order)[:, -1].tolist() == [1.0, 2.0]
    table.loc[0, "prev_end"] = "unknown"
    with pytest.raises(replay.ReplayError):
        replay.main_design(table)


def test_season_key_is_the_declared_index():
    assert (replay.season_key("2024-25"), replay.season_key("2025-26"), replay.season_key("2026-27")) == (1, 2, 3)
    assert replay.season_key("2021-22") == 0
    for bad in ("2024-26", "24-25", "2024"):
        with pytest.raises(replay.ReplayError):
            replay.season_key(bad)


def test_declared_constants_equal_the_spec_declarations():
    """The replay's copies of the spec's constants (test-only import of foul_spec, foul_model, foul_eval)."""
    spec = pytest.importorskip("whistle_research.foul_spec")
    model = pytest.importorskip("whistle_research.foul_model")
    evaluation = pytest.importorskip("whistle_research.foul_eval")
    assert replay.HGB_FIXED == spec.HGB_FIXED and replay.LGBM_FIXED == spec.LIGHTGBM_FIXED
    assert replay.THREADS == spec.THREADS == 8 and replay.HGB_RANDOM_STATE == spec.SEED == replay.BOOTSTRAP_SEED
    assert list(replay.EARLY_STOP_STREAM) == spec.stream("early_stopping_holdout")
    assert (replay.EARLY_STOP_PATIENCE, replay.EARLY_STOP_MAX_ITER) == (
        spec.LIGHTGBM_EARLY_STOPPING["stopping_rounds"], spec.MAX_ITER_TREES) == (spec.HGB_FIXED["n_iter_no_change"],
                                                                                   3000)
    assert replay.CALIBRATION_BAND == spec.CALIBRATION_BAND and replay.CLIP == spec.CLIP
    assert replay.SEASON_INDEX == spec.SEASON_INDEX == evaluation.SEASON_INDEX
    assert replay.RESAMPLES == spec.RESAMPLES and replay.BAR_SKILL == spec.SKILL_THRESHOLD
    assert (replay.SKILL_TOLERANCE, replay.INTERVAL_TOLERANCE, replay.FLOAT_SLACK) == (
        spec.REPLAY_SKILL_TOLERANCE, spec.REPLAY_INTERVAL_TOLERANCE, spec.REPLAY_FLOAT_SLACK)
    assert replay.SCRIPT_RELPATH == spec.REPLAY_SCRIPT and replay.FREEZE_MANIFEST_RELPATH == spec.FREEZE_MANIFEST
    assert replay.RESULTS_LEDGER_RELPATH == spec.RESULTS_LEDGER
    assert replay.design_columns(replay.MAIN_FEATURES) == list(model.design_features("tree", model.MAIN_FEATURES))
    assert tuple(model.MAIN_FEATURES) == replay.MAIN_FEATURES
    games = np.repeat([f"g{i:03d}" for i in range(57)], 3)
    assert np.array_equal(replay.holdout_games(games), model.holdout_mask(games))  # the same holdout rule
    assert all(replay.season_key(s) == evaluation.season_key(s) for s in ("2021-22", "2024-25", "2025-26"))
    rng = np.random.default_rng(4)
    y, p, era = (rng.random(4000) < 0.3).astype(int), rng.uniform(0.05, 0.7, 4000), (rng.random(4000) < 0.4) * 1.0
    a, c, b, note = replay.calibration_fit(y, p, era)
    assert (a, c, b) == pytest.approx(spec.calibration_fit(y, p, era), abs=1e-9) and note is None


@pytest.mark.parametrize("bad", [
    {"params": {}, "n_iter": 3},
    {"family": "xgboost", "params": {}, "n_iter": 3},
    {"family": "hgb", "n_iter": 3},
    {"family": "hgb", "params": {}, "n_iter": 3, "best_iteration": 4},
    {"family": "hgb", "params": {}, "n_iter": 0},
    {"family": "hgb", "params": {}, "n_iter": 3, "calibration": {"method": "isotonic"}},
    {"family": "hgb", "params": {}, "n_iter": 3, "features": ["period", "clock"]},
    {"family": "hgb", "params": {}, "n_iter": 3, "calibration": {"method": "platt", "intercept": 0.1}},
])
def test_resolve_config_fails_closed(bad):
    with pytest.raises(replay.ReplayError):
        replay.resolve_config(bad)


def test_splits_are_objects_not_hard_coded():
    assert replay.DEV_SPLIT.train == ("2020-21",) and replay.DEV_SPLIT.evaluate == ("2021-22",)
    final = replay.FINAL_SPLIT
    assert final.train == ("2020-21", "2021-22", "2022-23", "2023-24")
    assert final.evaluate == ("2024-25", "2025-26") and final.tune_evaluate == "2023-24"
    assert final.target_seasons(False) == ("2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26")
    with pytest.raises(replay.ReplayError):
        replay.Split("x", ("2020-21",), ("2020-21",), ("2020-21",), "2021-22")


def test_main_features_follow_the_stage2_declaration():
    features = pytest.importorskip("whistle_research.foul_features")
    assert replay.MAIN_FEATURES == tuple(features.MAIN_TREE_FEATURES)
    assert {g: c for g, c in replay.MAIN_GROUPS} == {g: tuple(features.FEATURE_GROUPS[g]) for g in features.MAIN_GROUPS}
    for name in ("FIRST_DATE_FOUL_RATE", "K_PLAYER", "K_TEAM", "K_REFEREE", "K_RIM_FGA", "K_FTA", "USAGE_FTA_WEIGHT",
                 "STAR_TOP_N", "STAR_MIN_OFF_POSS", "REST_CAP_DAYS", "ERA_2024B_DATE"):
        assert getattr(replay, name) == getattr(features, name), name


# --- LightGBM runtime helper ----------------------------------------------------------------------------

def test_ensure_lightgbm_runtime_reexecs_once(monkeypatch, tmp_path):
    import builtins

    real_import = builtins.__import__

    def failing(name, *args, **kwargs):
        if name == "lightgbm":
            raise OSError("dlopen(lib_lightgbm.dylib): Library not loaded: @rpath/libomp.dylib")
        return real_import(name, *args, **kwargs)

    dylibs = tmp_path / ".dylibs"
    dylibs.mkdir()
    (dylibs / "libomp.dylib").write_bytes(b"")
    calls = []
    monkeypatch.setattr(builtins, "__import__", failing)
    monkeypatch.setattr(replay.sys, "platform", "darwin")
    monkeypatch.setattr(replay, "_sklearn_dylibs", lambda: dylibs)
    monkeypatch.setattr(replay.os, "execve", lambda exe, argv, env: calls.append((exe, argv, env)))
    monkeypatch.delenv("DYLD_FALLBACK_LIBRARY_PATH", raising=False)
    replay.ensure_lightgbm_runtime()
    assert len(calls) == 1 and calls[0][2]["DYLD_FALLBACK_LIBRARY_PATH"] == str(dylibs)
    assert calls[0][1][0] == sys.executable
    monkeypatch.setenv("DYLD_FALLBACK_LIBRARY_PATH", str(dylibs))           # already set: no loop
    with pytest.raises(OSError):
        replay.ensure_lightgbm_runtime()
    assert len(calls) == 1


# --- feature code on synthetic inputs -------------------------------------------------------------------

HOME, AWAY = 100, 200


def _event(n, kind, team=None, period=1, clock=700.0, subtype="", result="", classification="control", **raw):
    return NormalizedEvent("g", n, n, n, period, clock, team, team, kind, subtype, result, None, None,
                           classification, json.dumps(raw))


def _raws(events):
    return [None if e.kind == "memo" else json.loads(e.raw_json) for e in events]


def _lineup_events(period=1, start=1):
    """Five home and five away players appear by action; returns events numbered from ``start``."""
    out, n = [], start
    for team, base in ((HOME, 10), (AWAY, 20)):
        for k in range(5):
            out.append(_event(n, "2pt", team, period, subtype="jump shot", result="missed", personId=base + k))
            n += 1
    return out


def test_prefix_snapshot_state_before_start_event():
    ev = _lineup_events()                                                       # actions 1-10
    ev += [_event(11, "2pt", HOME, result="made", personId=10),
           _event(12, "timeout", HOME),
           _event(13, "foul", AWAY, subtype="personal", personId=20, foulPersonalTotal=2, foulDrawnPersonId=11),
           _event(14, "freethrow", HOME, subtype="2 of 2", result="missed", personId=11),
           _event(15, "rebound", AWAY, subtype="defensive", personId=21)]
    starts = [0, 11, 13]
    sides = [(1, HOME, AWAY), (1, AWAY, HOME), (1, HOME, AWAY)]
    snaps = replay.prefix_snapshots(ev, _raws(ev), starts, sides, counted={13}, teams=(HOME, AWAY))
    first, second, third = snaps
    assert first["prev_end"] == "period_start" and first["def_players"] is None
    assert math.isnan(first["game_foul_rate_so_far"]) and first["game_possessions_so_far"] == 0
    assert second["prev_end"] == "made_fg" and second["after_timeout"] == 0.0
    assert second["off_players"] == (20, 21, 22, 23, 24) and second["def_players"] == (10, 11, 12, 13, 14)
    # the start event (index 11, the timeout) is excluded from its own possession's state
    assert third["prev_end"] == "made_fg" and third["after_timeout"] == 1.0
    assert third["def_committed_so_far"] == 1 and third["off_committed_so_far"] == 0
    assert third["foul_differential"] == 1 and third["game_foul_rate_so_far"] == pytest.approx(1 / 2)
    assert third["def_max_pf"] == 2 and third["def_sum_pf"] == 2 and third["def_in_trouble"] == 1
    assert third["off_max_pf"] == 0 and third["off_in_trouble"] == 0
    # lags: possession 1 had no counted foul, possession 2 had one (action 13)
    assert math.isnan(first["recent_foul"]) and math.isnan(second["recent_foul"]) and third["recent_foul"] == 1
    # no period-start event in this fixture: team-foul counts are unknown, the late count is kept
    assert third["_team_fouls"] == {HOME: (None, 0), AWAY: (None, 0)}


def test_team_fouls_follow_rule_12_and_memo_uncertainty():
    ev = [_event(1, "period", None, subtype="start")] + _lineup_events(start=2)
    ev += [_event(20, "foul", AWAY, clock=300.0, subtype="personal", personId=20, foulDrawnPersonId=10),
           _event(21, "foul", AWAY, clock=100.0, subtype="shooting", personId=21, foulDrawnPersonId=10),
           _event(22, "foul", HOME, clock=90.0, subtype="offensive", personId=10, foulDrawnPersonId=21)]
    snaps = replay.prefix_snapshots(ev, _raws(ev), [len(ev)], [(1, HOME, AWAY)], set(), (HOME, AWAY))
    assert snaps[0]["_team_fouls"] == {HOME: (0, 0), AWAY: (2, 1)}
    out = replay.team_foul_features(snaps[0], 1, 80.0, HOME, AWAY)
    assert out == {"defense_team_fouls": 2, "offense_team_fouls": 0, "defense_in_penalty": 1,
                   "offense_in_penalty": 0, "fouls_to_give_defense": 0, "defense_last2min_foul": 1}
    early = replay.team_foul_features({"_team_fouls": {HOME: (0, 0), AWAY: (2, 0)}}, 1, 400.0, HOME, AWAY)
    assert early["fouls_to_give_defense"] == 2 and early["defense_last2min_foul"] == 0
    late = replay.team_foul_features({"_team_fouls": {HOME: (0, 0), AWAY: (2, 0)}}, 5, 100.0, HOME, AWAY)
    assert late["fouls_to_give_defense"] == 1 and late["defense_in_penalty"] == 0
    memo = ev + [_event(30, "memo", None)]
    snaps = replay.prefix_snapshots(memo, _raws(memo), [len(memo)], [(1, HOME, AWAY)], set(), (HOME, AWAY))
    assert snaps[0]["_team_fouls"] == {HOME: (None, 0), AWAY: (None, 1)}


def test_prefix_lineup_unknown_after_bad_substitution_and_foul_out():
    ev = _lineup_events()
    ev += [_event(11, "substitution", HOME, subtype="out", personId=10),
           _event(12, "substitution", HOME, subtype="in", personId=15)]
    snaps = replay.prefix_snapshots(ev, _raws(ev), [len(ev)], [(1, HOME, AWAY)], set(), (HOME, AWAY))
    assert snaps[0]["off_players"] == (11, 12, 13, 14, 15)
    ev2 = _lineup_events() + [_event(11, "foul", AWAY, subtype="personal", personId=20, foulPersonalTotal=6)]
    snaps = replay.prefix_snapshots(ev2, _raws(ev2), [len(ev2)], [(1, HOME, AWAY)], set(), (HOME, AWAY))
    assert snaps[0]["def_players"] is None and math.isnan(snaps[0]["def_max_pf"])
    ev3 = _lineup_events() + [_event(11, "substitution", HOME, subtype="in", personId="")]
    snaps = replay.prefix_snapshots(ev3, _raws(ev3), [len(ev3)], [(1, HOME, AWAY)], set(), (HOME, AWAY))
    assert snaps[0]["off_players"] is None and snaps[0]["def_players"] is not None


@pytest.mark.parametrize("kind,subtype,result,raw,label", [
    ("3pt", "jump shot", "missed", {}, "missed_fg"),
    ("freethrow", "1 of 2", "made", {}, "other"),
    ("freethrow", "2 of 2", "made", {}, "made_ft_last"),
    ("turnover", "bad pass", "", {"stealPersonId": 7}, "turnover_live"),
    ("turnover", "out-of-bounds", "", {"stealPersonId": "0"}, "turnover_dead"),
    ("turnover", "offensive foul", "", {}, "offensive_foul"),
    ("foul", "offensive", "", {}, "offensive_foul"),
    ("foul", "personal", "", {}, None),
    ("rebound", "offensive", "", {}, None),
    ("rebound", "defensive", "", {}, "other"),
    ("jumpball", "", "", {}, "jump_ball"),
    ("timeout", "full", "", {}, None),
    ("violation", "kicked ball", "", {}, None),
    ("steal", "", "", {}, "other"),
])
def test_prev_end_labels(kind, subtype, result, raw, label):
    event = _event(1, kind, HOME, subtype=subtype, result=result, **raw)
    assert replay.prev_end_label(event, raw) == label


def test_prev_end_ignores_technical_free_throws():
    event = _event(1, "freethrow", HOME, subtype="1 of 1", result="made", classification="administrative")
    assert replay.prev_end_label(event, {}) is None


def test_retro_lineup_uses_later_evidence_and_flags_ambiguity():
    ev = _lineup_events()
    ev += [_event(11, "2pt", HOME, result="made", personId=10)]
    # a home player whose only evidence is after the start still counts as on court
    ev_late = ev[:4] + ev[5:] + [_event(12, "2pt", HOME, result="made", personId=14)]
    out = replay.retro_lineups(ev_late, _raws(ev_late), [2], [1], (HOME, AWAY))
    assert out[0][HOME] == (10, 11, 12, 13, 14)
    # "in" after the start contradicts an action before it -> the side is unknown
    ev_bad = ev + [_event(12, "substitution", HOME, subtype="in", personId=12)]
    out = replay.retro_lineups(ev_bad, _raws(ev_bad), [10], [1], (HOME, AWAY))
    assert out[0][HOME] is None and out[0][AWAY] == (20, 21, 22, 23, 24)


def test_context_features_endgame_definitions():
    rows = pd.DataFrame({"period": [4, 4, 4, 2, 5], "clock": [100.0, 20.0, 170.0, 50.0, 10.0],
                         "score_difference": [-5, 3, None, -2, 0]})
    out = replay.context_features(rows)
    assert out["offense_margin"].tolist()[:2] == [5.0, -3.0]
    assert out["game_seconds_left"].tolist() == [100.0, 20.0, 170.0, 2 * 720 + 50.0, 10.0]
    assert out["is_overtime"].tolist() == [0.0, 0.0, 0.0, 0.0, 1.0]
    assert out["late_close"].tolist()[:2] == [1.0, 1.0] and math.isnan(out["late_close"][2])
    assert out["late_close"][3] == 0.0
    assert out["endgame_window"].tolist() == [1.0, 1.0, 1.0, 0.0, 1.0]
    assert out["defense_trailing_late"].tolist()[:2] == [1.0, 0.0] and math.isnan(out["defense_trailing_late"][2])
    assert out["defense_trailing_late"][3] == 0.0                              # outside the window
    assert out["deficit_possessions"].tolist()[:2] == [2.0, 0.0] and out["deficit_possessions"][3] == 1.0
    assert out["possessions_left_est"][0] == pytest.approx(100 / 28) and math.isnan(out["possessions_left_est"][3])
    assert out["deficit_vs_time"][0] == pytest.approx(2 - 100 / 28)
    assert math.isnan(out["deficit_vs_time"][3]) and math.isnan(out["deficit_vs_time"][2])
    assert out["foul_up_3"].tolist()[:2] == [0.0, 1.0] and out["foul_up_3"][4] == 0.0


def test_schedule_table_rest_opener_and_series_number():
    def game(gid, season, gtype, day, home, away):
        return gid, {"season": season, "game_type": gtype, "date": day, "home_team_id": home, "away_team_id": away}

    meta = dict([game("a", "2020-21", "regular_season", "2021-05-01", 1, 2),
                 game("b", "2020-21", "regular_season", "2021-05-02", 1, 3),
                 game("c", "2020-21", "playoffs", "2021-05-20", 2, 1),
                 game("d", "2020-21", "playoffs", "2021-05-22", 1, 2),
                 game("e", "2021-22", "regular_season", "2021-10-20", 3, 1)])
    rest, setting = replay.schedule_table(meta)
    assert rest[("a", 1)] == (7.0, 1.0)                                        # first game: opener, capped rest
    assert rest[("b", 1)] == (1.0, 0.0) and rest[("c", 1)] == (7.0, 0.0)
    assert rest[("e", 1)] == (7.0, 1.0)                                        # new season: opener, capped rest
    assert setting["c"]["playoff_game_number"] == 1.0 and setting["d"]["playoff_game_number"] == 2.0
    assert math.isnan(setting["a"]["playoff_game_number"]) and setting["e"]["era_2021"] == 1.0
    # An NBA Cup final (in no metadata) counts for rest only.
    cup, _ = replay.schedule_table(meta, cup_finals=(("2021-05-21", 1, 3),))
    assert cup[("d", 1)] == (1.0, 0.0) and cup[("d", 2)] == rest[("d", 2)] and ("cup_final_2021-05-21_1", 1) not in cup


def _rate_inputs():
    rows = pd.DataFrame({
        "date": ["2021-01-01", "2021-01-01", "2021-01-02"], "game_id": ["g1", "g1", "g2"],
        "offense_team_id": [1, 2, 1], "defense_team_id": [2, 1, 2], "offense_home": [1.0, 0.0, 0.0],
        "def_players": [(6, 7, 8, 9, 10), None, (6, 7, 8, 9, 10)],
        "off_players": [(1, 2, 3, 4, 5), None, (1, 2, 3, 4, 5)]})
    players = pd.DataFrame([{"game_id": "g1", "date": "2021-01-01", "person_id": p, "def_poss": 100 if p > 5 else 0,
                             "off_poss": 100 if p <= 5 else 0, "fouls_committed": 10 if p == 6 else 0,
                             "fouls_drawn": 20 if p == 1 else 0, "fga": 12, "fga_rim": 5, "fga_distance_known": 10,
                             "fta": 4, "ftm": 3,
                             "reb": 2, "tov": 1} for p in range(1, 11)])
    teams = pd.DataFrame([{"game_id": "g1", "date": "2021-01-01", "team_id": 1, "def_poss": 100, "off_poss": 100,
                           "fouls_committed": 15, "fouls_drawn": 20},
                          {"game_id": "g1", "date": "2021-01-01", "team_id": 2, "def_poss": 100, "off_poss": 100,
                           "fouls_committed": 20, "fouls_drawn": 15}])
    games = pd.DataFrame([{"game_id": "g1", "date": "2021-01-01", "possessions": 200, "fouls": 35,
                           "home_fouls": 15, "away_fouls": 20},
                          {"game_id": "g0", "date": "2021-01-01", "possessions": 100, "fouls": 5,
                           "home_fouls": 2, "away_fouls": 3}])
    crews = {"g1": ("r1", "r2", "r3"), "g2": ("r1", "r2", "r4"), "g0": ("r5", "r6", "r7")}
    return rows, players, teams, games, crews


def test_prior_rates_use_strictly_earlier_dates():
    rows, players, teams, games, crews = _rate_inputs()
    out = replay.prior_rate_features(rows, players, teams, games, crews)
    first = replay.FIRST_DATE_PLAYER_RATE
    # first date: no history -> every player at the declared prior; profile rates missing
    assert out.loc[0, "def_lineup_commit_sum"] == pytest.approx(5 * first)
    assert math.isnan(out.loc[0, "off_lineup_rim_share_mean"]) and math.isnan(out.loc[0, "off_star"])
    assert math.isnan(out.loc[1, "def_lineup_commit_sum"])                     # unknown lineup
    assert out.loc[0, "crew_rate_mean"] == pytest.approx(replay.FIRST_DATE_FOUL_RATE)
    assert out.loc[0, "def_team_commit_rate"] == pytest.approx(replay.FIRST_DATE_FOUL_RATE)
    # next date: g1's tallies are visible
    league_commit = 10 / 500
    p6 = (10 + 300 * league_commit) / (100 + 300)
    others = (0 + 300 * league_commit) / (100 + 300)
    assert out.loc[2, "def_lineup_commit_max"] == pytest.approx(p6)
    assert out.loc[2, "def_lineup_commit_sum"] == pytest.approx(p6 + 4 * others)
    assert out.loc[2, "off_lineup_rim_share_mean"] == pytest.approx(0.5)
    assert out.loc[2, "off_lineup_ft_pct_min"] == pytest.approx(0.75)
    league_team = 35 / 200
    assert out.loc[2, "def_team_commit_rate"] == pytest.approx((20 + 1000 * league_team) / (100 + 1000))
    league_game = (35 + 5) / (200 + 100)
    rate = (35 + 2000 * league_game) / (200 + 2000)
    assert out.loc[2, "crew_rate_max"] == pytest.approx(rate)
    assert out.loc[2, "crew_rate_min"] == pytest.approx(league_game)           # r4 has no history
    assert out.loc[2, "crew_rate_mean"] == pytest.approx((2 * rate + league_game) / 3)
    bias_league = (15 + 2 - 20 - 3) / 300
    home_bias = ((-5 + 2000 * bias_league) / 2200 * 2 + bias_league) / 3
    assert out.loc[2, "crew_defense_bias"] == pytest.approx(home_bias)          # defense at home: + sign
    flipped = replay.prior_rate_features(rows.assign(offense_home=[1.0, 0.0, 1.0]), players, teams, games, crews)
    assert flipped.loc[2, "crew_defense_bias"] == pytest.approx(-home_bias)     # defense away: - sign
    # The current game's crew only from its pre-game assignment; history crews from any source.
    no_current = replay.prior_rate_features(rows, players, teams, games, crews, {**crews, "g2": None})
    assert no_current.loc[[2], ["crew_rate_mean", "crew_defense_bias"]].isna().all().all()
    assert no_current.loc[0, "crew_rate_mean"] == out.loc[0, "crew_rate_mean"]


def test_prior_rates_ignore_same_date_games():
    rows, players, teams, games, crews = _rate_inputs()
    same_day = players.assign(date="2021-01-02", game_id="g2")
    both = pd.concat([players, same_day], ignore_index=True)
    a = replay.prior_rate_features(rows, players, teams, games, crews)
    b = replay.prior_rate_features(rows, both, teams, games, crews)
    pd.testing.assert_frame_equal(a, b)


# --- learner and end-to-end scoring on synthetic data ----------------------------------------------------

def _synthetic_data(seasons=("2020-21", "2021-22"), games_per=60, seed=6):
    rng = np.random.default_rng(seed)
    parts = []
    for season in seasons:
        n_games = games_per
        for g in range(n_games):
            n = 80
            frame = pd.DataFrame({c: rng.normal(size=n) for c in replay.MAIN_FEATURES if c != "prev_end"})
            frame["prev_end"] = rng.choice(replay.PREV_END, n)
            for c in replay.REFERENCE_NUMERIC:
                frame[c] = rng.integers(0, 3, n).astype(float)
            frame["offense_team_id"] = rng.integers(1, 5, n)
            frame["defense_team_id"] = rng.integers(1, 5, n)
            signal = 0.9 * frame["def_lineup_commit_sum"] + 0.6 * (frame["prev_end"] == "made_fg")
            frame["y_any"] = (rng.uniform(size=n) < 1 / (1 + np.exp(-(-1.5 + signal)))).astype(int)
            frame["game_id"] = f"{season[:4]}{g:04d}"
            frame["possession_number"] = np.arange(1, n + 1)
            frame["season"] = season
            frame["game_type"] = "regular_season"
            frame["era_2024b"] = 0.0  # development seasons: before the 2024-02 era shift
            parts.append(frame)
    return pd.concat(parts, ignore_index=True)


def test_fit_and_score_hgb_end_to_end_is_deterministic():
    data = _synthetic_data()
    config = replay.resolve_config({"family": "hgb", "params": {"learning_rate": 0.1, "max_leaf_nodes": 7,
                                                                 "min_samples_leaf": 50}, "n_iter": 30})
    one = replay.fit_and_score(data, replay.DEV_SPLIT, config, bootstrap_seed=5)
    two = replay.fit_and_score(data, replay.DEV_SPLIT, config, bootstrap_seed=5)
    season = one["seasons"]["2021-22"]
    assert season == two["seasons"]["2021-22"]
    assert season["mcfadden_model"] > season["mcfadden_reference"]
    assert season["delta_log_loss"]["ci95"][1] < 0 and season["statistical"]
    assert replay.decide([season]) in replay.CATEGORIES
    assert one["training"]["base_rate"] == pytest.approx(data.loc[data.season == "2020-21", "y_any"].mean())


def test_dev_fallback_selects_iterations_by_the_declared_holdout():
    data = _synthetic_data(seasons=("2020-21", "2021-22"), games_per=40)
    config = replay.resolve_config(replay.DEV_FALLBACK_CONFIG)
    config["params"] = {"learning_rate": 0.2, "max_leaf_nodes": 7, "min_samples_leaf": 50}
    out = replay.fit_and_score(data, replay.DEV_SPLIT, config, bootstrap_seed=5)
    it = out["iterations"]
    assert it["source"] == "dev_early_stopping" and it["n_iter"] >= 1 and it["holdout_games"] == 4  # floor(4.5)
    cal = out["calibration"]
    assert cal["applied"].startswith("none") and cal["frozen"] is None
    assert cal["replay_estimate"]["c"] is None and "constant" in cal["replay_estimate"]["note"]  # dev: era constant
    assert set(out["seasons_alternative_calibration"]) == {"2021-22"}


def test_frozen_platt_is_primary_and_the_replay_estimate_is_an_alternative():
    data = _synthetic_data(seasons=("2020-21", "2021-22"), games_per=40)
    config = replay.resolve_config({"family": "hgb", "n_iter": 20, "calibration": {"a": 0.3, "b": 0.8},
                                    "params": {"learning_rate": 0.1, "max_leaf_nodes": 7, "min_samples_leaf": 50}})
    out = replay.fit_and_score(data, replay.DEV_SPLIT, config, bootstrap_seed=5)
    cal = out["calibration"]
    assert cal["applied"] == "frozen Platt map" and cal["frozen"] == {"a": 0.3, "b": 0.8}
    assert cal["replay_estimate"]["role"].startswith("alternative")
    main = out["seasons"]["2021-22"]
    assert main["k"] == 0 and main["delta_log_loss"]["seed"] == [5, 0]
    # primary = sigmoid(0.3 + 0.8 logit(raw)) of the replay's own refit
    train = data[data["season"] == "2020-21"].sort_values(["game_id", "possession_number"]).reset_index(drop=True)
    part = data[data["season"] == "2021-22"].sort_values(["game_id", "possession_number"]).reset_index(drop=True)
    model = replay.fit_main(replay.main_design(train, config["features"]), train["y_any"].to_numpy(int), config)
    raw = replay.clip(replay.predict_main(model, replay.main_design(part, config["features"])))
    expected = replay.row_log_loss(part["y_any"].to_numpy(int), replay.clip(replay.platt_apply(raw, 0.3, 0.8))).mean()
    assert main["log_loss_model"] == pytest.approx(expected, abs=1e-12)
    # the tuning refit uses all tuning-fold training rows (no holdout) for n* iterations
    assert cal["replay_estimate"]["tuning_fit_rows"] == int((data["season"] == "2020-21").sum())


def test_lightgbm_family_runs_when_available():
    try:
        import lightgbm  # noqa: F401
    except Exception:  # missing wheel or missing OpenMP runtime: core-only environments skip
        pytest.skip("lightgbm unavailable")
    data = _synthetic_data(games_per=30)
    config = replay.resolve_config({"family": "lightgbm", "n_iter": 20,
                                    "params": {"num_leaves": 7, "learning_rate": 0.1, "min_child_samples": 50,
                                               "deterministic": True, "seed": 1, "num_threads": 1}})
    out = replay.fit_and_score(data, replay.DEV_SPLIT, config, bootstrap_seed=5)
    assert math.isfinite(out["seasons"]["2021-22"]["mcfadden_model"])


# --- fail-closed run guards --------------------------------------------------------------------------------

def test_final_split_refuses_a_config_file(tmp_path, monkeypatch):
    for name in replay.FORBIDDEN_MODULES:       # other tests import them into this process
        monkeypatch.delitem(sys.modules, f"whistle_research.{name}", raising=False)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"family": "hgb", "params": {}, "n_iter": 5}), encoding="utf-8")
    args = replay.build_parser().parse_args(["--split", "final", "--cohort", "c", "--metadata", "m", "--targets", "t",
                                             "--output", str(tmp_path / "out"), "--config", str(config)])
    with pytest.raises(replay.ReplayError, match="verified freeze manifest only"):
        replay.run(args)
    assert not (tmp_path / "out").exists()


def test_final_split_refuses_inputs_outside_the_checkout(tmp_path, monkeypatch):
    """Stage 4 review LL-2: with --split final every input must resolve inside the checkout whose git state decides
    the lock (repo_root()), before the lock check or any input is read; a scratch clone cannot read the real
    repository's cohort, targets or archive caches."""
    for name in replay.FORBIDDEN_MODULES:
        monkeypatch.delitem(sys.modules, f"whistle_research.{name}", raising=False)
    checkout, elsewhere = tmp_path / "scratch", tmp_path / "real"
    for directory in (checkout, elsewhere):
        (directory / "cohort").mkdir(parents=True)
    (checkout / "link").symlink_to(elsewhere / "cohort", target_is_directory=True)
    monkeypatch.setattr(replay, "repo_root", lambda: checkout)
    monkeypatch.chdir(checkout)
    monkeypatch.setattr(replay, "final_verification", lambda *a, **k: pytest.fail("lock check before the input check"))
    monkeypatch.setattr(replay, "verify_cohort", lambda *a: pytest.fail("cohort read"))

    def args(*extra):
        return replay.build_parser().parse_args(["--split", "final", "--metadata", "m", "--targets", "t",
                                                 "--output", str(tmp_path / "out"), *extra])

    for extra, flag in ((("--cohort", str(elsewhere / "cohort")), "--cohort"),
                        (("--cohort", "link"), "--cohort"),
                        (("--cohort", "cohort", "--root", str(elsewhere)), "--root"),
                        (("--cohort", "cohort", "--targets", "../real/cohort"), "--targets"),
                        (("--cohort", "cohort", "--prior-receipt", str(elsewhere / "r.json")), "--prior-receipt"),
                        (("--cohort", "cohort", "--runner-results", str(elsewhere / "x.json")), "--runner-results")):
        with pytest.raises(replay.ReplayError, match=f"inputs from this checkout only.*{flag}"):
            replay.run(args(*extra))
    assert replay.final_input_problems(args("--cohort", "cohort")) == []
    assert not (tmp_path / "out").exists()


def test_frozen_config_reads_the_verified_manifest_block(tmp_path):
    manifest = tmp_path / replay.FREEZE_MANIFEST_RELPATH
    manifest.parent.mkdir(parents=True)
    block = {"family": "hgb", "params": {"learning_rate": 0.03}, "n_iter": 77, "calibration": {"a": 0.1, "b": 1.3}}
    data = json.dumps({"main_model": block}).encode()
    manifest.write_bytes(data)
    import hashlib
    source, config = replay.frozen_config(hashlib.sha256(data).hexdigest(), tmp_path)
    assert source["block"] == "main_model" and config["n_iter"] == 77
    assert config["calibration"] == {"method": "platt", "intercept": 0.1, "slope": 1.3}
    with pytest.raises(replay.ReplayError, match="changed after verification"):
        replay.frozen_config("0" * 64, tmp_path)


def _final_args(tmp_path, *extra):
    return replay.build_parser().parse_args(["--split", "final", "--cohort", "c", "--metadata", "m", "--targets", "t",
                                             "--output", str(tmp_path / "out"), *extra])


def _frozen(manifest_sha256, root=None):
    return {"path": replay.FREEZE_MANIFEST_RELPATH, "sha256": manifest_sha256}, replay.resolve_config(
        {"family": "hgb", "params": {}, "n_iter": 5})


def test_locked_season_refuses_in_the_child_before_any_input_is_read(tmp_path, monkeypatch):
    seen = []

    def locked(targets, seasons, purpose, check_only=False):
        seen.append((tuple(seasons), check_only))
        raise replay.ReplayError("child interpreter refused or failed: OutcomeLocked")

    for name in replay.FORBIDDEN_MODULES:       # other tests import them into this process
        monkeypatch.delitem(sys.modules, f"whistle_research.{name}", raising=False)
    monkeypatch.setattr(replay, "frozen_config", _frozen)
    monkeypatch.setattr(replay, "locked_targets", locked)
    monkeypatch.setattr(replay, "repo_root", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)  # relative inputs resolve inside the checkout (LL-2)
    monkeypatch.setattr(replay, "verify_cohort", lambda *a: pytest.fail("cohort read before the lock check"))
    with pytest.raises(replay.ReplayError, match="OutcomeLocked"):
        replay.run(_final_args(tmp_path))
    assert seen == [(replay.FINAL_SPLIT.target_seasons(False), True)] and not (tmp_path / "out").exists()
    seen.clear()
    with pytest.raises(replay.ReplayError, match="OutcomeLocked"):  # one test season per run
        replay.run(_final_args(tmp_path, "--season", "2024-25"))
    assert seen == [(("2020-21", "2021-22", "2022-23", "2023-24", "2024-25"), True)]


def test_final_replay_never_evaluates_the_lock_in_process(tmp_path, monkeypatch):
    """L2: on a non-development split every lock evaluation goes to the child interpreter; the replay process
    never imports foul_spec, foul_freeze, foul_runner or the feature modules."""
    for name in replay.FORBIDDEN_MODULES:
        monkeypatch.delitem(sys.modules, f"whistle_research.{name}", raising=False)
    for name in ("summarize_guard", "load_targets", "lock_state", "load_locked_frame"):
        monkeypatch.setattr(replay.foul_lock, name, lambda *a, **k: pytest.fail("lock evaluated in-process"))
    calls = []
    monkeypatch.setattr(replay, "repo_root", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)  # relative inputs resolve inside the checkout (LL-2)
    monkeypatch.setattr(replay, "final_verification", lambda seasons, target_seasons, targets, root=None: (
        calls.append("verification") or {"manifest_sha256": "0" * 64, "script_sha256": "1" * 64, "tag_commit": "c",
                                         "runner_receipts": [], "lock_check": {"access_log": []}}))
    monkeypatch.setattr(replay, "frozen_config", _frozen)
    monkeypatch.setattr(replay, "create_markers", lambda seasons, verification, root=None: calls.append("markers")
                        or [])

    def child(targets, seasons, purpose, check_only=False):
        calls.append(("child", check_only))
        if check_only:
            return {"access_log": []}
        raise replay.ReplayError("stop after the child (no archives in this test)")

    monkeypatch.setattr(replay, "locked_targets", child)
    monkeypatch.setattr(replay, "verify_cohort", lambda *a: {})
    monkeypatch.setattr(replay, "read_metadata", lambda path: {})
    monkeypatch.setattr(replay, "included_games", lambda path: set())
    monkeypatch.setattr(replay, "replay_archives", lambda *a: {"selfcheck": pd.DataFrame(
        {"game_id": pd.Series([], dtype=object), "possession_number": pd.Series([], dtype=int),
         "n_counted": pd.Series([], dtype=int), "n_counted_parser": pd.Series([], dtype=int)})})
    monkeypatch.setattr(replay, "build_feature_table", lambda *a: pd.DataFrame(
        {"season": pd.Series([], dtype=object), "game_id": pd.Series([], dtype=object),
         "possession_number": pd.Series([], dtype=int)}))
    monkeypatch.setattr(replay, "feature_digest", lambda table: "0" * 64)
    with pytest.raises(replay.ReplayError, match="stop after the child"):
        replay.run(_final_args(tmp_path))
    assert calls == ["verification", "markers", ("child", False)]
    assert replay.loaded_forbidden_modules() == []


def test_lock_child_runs_isolated_on_this_source_tree(monkeypatch):
    captured = {}

    class Done:
        returncode, stdout, stderr = 0, b"ok", b""

    def run(cmd, **kwargs):
        captured.update(cmd=cmd, env=kwargs["env"])
        return Done()

    import subprocess
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("PYTHONPATH", "/elsewhere")
    assert replay._child("print(1)", "x") == "ok"
    cmd = captured["cmd"]
    assert cmd[:3] == [sys.executable, "-I", "-c"] and cmd[4] == str(replay.SRC_ROOT) and cmd[5] == "x"
    assert not any(k.startswith("PYTHON") for k in captured["env"])
    assert replay.LOCK_CHILD.index("foul_guard.install()") < replay.LOCK_CHILD.index("from whistle_research import foul_lock")


def _ledger(root, entries):
    path = root / replay.RESULTS_LEDGER_RELPATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"entries": entries}))


def _lock_check(phase=None, lifted=True, verify=True, tag="c" * 40):
    return {"access_log": [], "lock_state": {"lock_evaluated": True, "phase_in_force": phase,
                                             "phase2": {"lifted": lifted, "tag_commit": tag, "verify": verify}}}


def test_final_verification_requires_the_lifted_lock_frozen_bytes_and_runner_receipt(tmp_path, monkeypatch):
    """R5: the final replay's freeze check is the outcome lock (phase 2 lifts only through foul_freeze.verify(),
    evaluated by foul_lock in the child); no marker is created here (R1)."""
    manifest = tmp_path / replay.FREEZE_MANIFEST_RELPATH
    manifest.parent.mkdir(parents=True)
    own = replay._sha256_file(SCRIPT)
    data = json.dumps({"files": {replay.SCRIPT_RELPATH: {"sha256": own}}}).encode()
    manifest.write_bytes(data)
    import hashlib
    sha = hashlib.sha256(data).hexdigest()
    check = _lock_check()
    monkeypatch.setattr(replay, "locked_targets", lambda *a, **k: check)
    seasons, targets = ("2024-25",), replay.FINAL_SPLIT.target_seasons(False)

    def verify():
        return replay.final_verification(seasons, targets, "t", tmp_path)
    with pytest.raises(replay.ReplayError, match="ledger does not exist"):
        verify()
    _ledger(tmp_path, [{"season": "2024-25", "event": "scoring_started"}])
    with pytest.raises(replay.ReplayError, match="no completed runner scoring"):
        verify()
    done = {"season": "2024-25", "event": "scoring_completed", "status": "completed", "attempt_id": "x",
            "receipt_sha256": "r" * 64, "manifest_sha256": sha, "tag_commit": "c" * 40}
    _ledger(tmp_path, [{**done, "manifest_sha256": "0" * 64}])
    with pytest.raises(replay.ReplayError, match="another freeze"):
        verify()
    _ledger(tmp_path, [done])
    record = verify()
    assert record["script_sha256"] == own and record["manifest_sha256"] == sha and record["tag_commit"] == "c" * 40
    assert record["runner_receipts"][0]["attempt_id"] == "x" and "markers" not in record
    assert not (tmp_path / replay.REPLAY_ATTEMPTS_RELDIR).exists()  # nothing written by the verification
    markers = replay.create_markers(seasons, record, tmp_path)
    assert markers == [f"{replay.REPLAY_ATTEMPTS_RELDIR}/replay-2024-25.json"] and (tmp_path / markers[0]).is_file()
    with pytest.raises(replay.ReplayError, match="already replayed"):
        verify()
    with pytest.raises(replay.ReplayError, match="already replayed"):
        replay.create_markers(seasons, record, tmp_path)
    with pytest.raises(replay.ReplayError, match="2025-26 has no completed runner scoring"):
        replay.final_verification(("2025-26",), targets, "t", tmp_path)
    (tmp_path / markers[0]).unlink()
    for bad in (_lock_check(phase=2, lifted=False, verify=None), _lock_check(verify=False), _lock_check(phase=1)):
        monkeypatch.setattr(replay, "locked_targets", lambda *a, _bad=bad, **k: _bad)
        with pytest.raises(replay.ReplayError, match="has not lifted phase 2"):
            verify()
    monkeypatch.setattr(replay, "locked_targets", lambda *a, **k: _lock_check(tag="d" * 40))
    with pytest.raises(replay.ReplayError, match="another freeze"):
        verify()
    monkeypatch.setattr(replay, "locked_targets", lambda *a, **k: check)
    manifest.write_bytes(json.dumps({"files": {replay.SCRIPT_RELPATH: {"sha256": "0" * 64}}}).encode())
    with pytest.raises(replay.ReplayError, match="not the frozen one"):
        verify()


def test_markers_come_after_every_input_check(tmp_path, monkeypatch):
    """R1: a bad --cohort (or any other refused check) leaves no marker, so the season's single replay is not used
    up; the marker is created right before the first target derivation."""
    for name in replay.FORBIDDEN_MODULES:
        monkeypatch.delitem(sys.modules, f"whistle_research.{name}", raising=False)
    monkeypatch.setattr(replay, "repo_root", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)  # relative inputs resolve inside the checkout (LL-2)
    verification = {"manifest_sha256": "0" * 64, "script_sha256": "1" * 64, "tag_commit": "c" * 40,
                    "runner_receipts": [], "lock_check": {"access_log": []}}
    monkeypatch.setattr(replay, "final_verification", lambda *a, **k: dict(verification))
    monkeypatch.setattr(replay, "frozen_config", _frozen)
    monkeypatch.setattr(replay, "verify_cohort", lambda *a: (_ for _ in ()).throw(replay.ReplayError("bad cohort")))
    with pytest.raises(replay.ReplayError, match="bad cohort"):
        replay.run(_final_args(tmp_path, "--season", "2024-25"))
    marker = tmp_path / replay._replay_marker("2024-25")
    assert not marker.exists() and not (tmp_path / "out").exists()
    monkeypatch.setattr(replay, "verify_cohort", lambda *a: {})
    monkeypatch.setattr(replay, "read_metadata", lambda path: {"0022400001": {"season": "2024-25",
                                                                              "archive": "missing.tar.xz"}})
    monkeypatch.setattr(replay, "included_games", lambda path: {"0022400001"})
    with pytest.raises(replay.ReplayError, match="undeclared archive"):  # archives are checked before the marker
        replay.run(_final_args(tmp_path, "--season", "2024-25"))
    assert not marker.exists()
    monkeypatch.setattr(replay, "check_archives", lambda universe, root: None)
    monkeypatch.setattr(replay, "replay_archives", lambda *a: (_ for _ in ()).throw(
        replay.ReplayError("first derivation reached")))
    with pytest.raises(replay.ReplayError, match="first derivation reached"):
        replay.run(_final_args(tmp_path, "--season", "2024-25"))
    assert json.loads(marker.read_text())["manifest_sha256"] == "0" * 64


def test_main_reexecutes_for_lightgbm_before_any_check_or_marker(tmp_path, monkeypatch):
    """R1: on macOS the LightGBM re-exec (os.execve) happens in main, before run() creates anything."""
    calls = []
    monkeypatch.setattr(replay, "frozen_family", lambda root=None: "lightgbm")
    monkeypatch.setattr(replay, "ensure_lightgbm_runtime", lambda: calls.append("reexec"))
    monkeypatch.setattr(replay, "run", lambda args: calls.append("run") or (_ for _ in ()).throw(
        replay.ReplayError("stop")))
    with pytest.raises(replay.ReplayError, match="stop"):
        replay.main(["--split", "final", "--cohort", "c", "--metadata", "m", "--targets", "t", "--output",
                     str(tmp_path / "o")])
    assert calls == ["reexec", "run"]
    calls.clear()
    monkeypatch.setattr(replay, "frozen_family", lambda root=None: "hgb")
    with pytest.raises(replay.ReplayError, match="stop"):
        replay.main(["--split", "final", "--cohort", "c", "--metadata", "m", "--targets", "t", "--output",
                     str(tmp_path / "o")])
    assert calls == ["run"]
    manifest = tmp_path / replay.FREEZE_MANIFEST_RELPATH
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"main_model": {"family": "lightgbm"}}))
    monkeypatch.undo()
    assert replay.frozen_family(tmp_path) == "lightgbm" and replay.frozen_family(tmp_path / "none") is None


def test_counted_defensive_fouls_follow_the_declared_target():
    def event(n, kind, team, subtype="", classification="control", descriptor=None):
        return (types.SimpleNamespace(kind=kind, team_id=team, subtype=subtype, classification=classification),
                {"actionNumber": n, "descriptor": descriptor})
    events = {1: event(1, "foul", 2, "personal"), 2: event(2, "foul", 2, "shooting"),
              3: event(3, "foul", 2, "technical", classification="administrative"),
              4: event(4, "foul", 1, "shooting"), 5: event(5, "foul", 2, "offensive"),
              6: event(6, "foul", 2, "personal", descriptor="double"), 7: event(7, "foul", 2, "transition take"),
              8: event(8, "shot", 1)}
    possession = types.SimpleNamespace(event_action_numbers=tuple(events), defense_team_id=2)
    assert replay.counted_defensive_fouls(possession, events) == (1, 2, 7)
    team_fouls = pytest.importorskip("whistle_research.team_fouls")  # test-only comparison with the shared rules
    assert set(replay.COUNTED_FOUL_SUBTYPES) == set(team_fouls.TEAM_FOUL_SUBTYPES)  # spec section 2 list


def test_score_difference_comes_from_the_reconstructed_start_state():
    """The score is not read from the cohort rows (foul_guard refuses them): defense minus offense at the start."""
    state = types.SimpleNamespace(home_score=50, away_score=44)
    home_defends = types.SimpleNamespace(start_state=state, defense_team_id=1)
    away_defends = types.SimpleNamespace(start_state=state, defense_team_id=2)
    assert replay._score_difference(home_defends, home=1) == 6 and replay._score_difference(away_defends, home=1) == -6
    unknown = types.SimpleNamespace(start_state=types.SimpleNamespace(home_score=None, away_score=0), defense_team_id=1)
    assert replay._score_difference(unknown, home=1) is None
    assert set(replay.COHORT_ROW_FIELDS) <= set(replay.foul_lock.COHORT_IDENTITY_FIELDS)
