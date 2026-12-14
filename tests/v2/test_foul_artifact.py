"""The Stage 6 results-artifact builder's self-test runs inside scripts/check.py (synthetic sample data only).

The bar contract (shared by the artifact and the explorer) and the builder's declared names for analyses A-P must
mirror the pre-registration in ``whistle_research.foul_spec``. Only module constants are imported here; nothing calls
``foul_spec.specification()``, which hashes bound data that may be absent.
"""

import importlib.util
import json
from pathlib import Path

from whistle_research import foul_spec

ROOT = Path(__file__).resolve().parents[2]
STAGE6 = ROOT / "research" / "foul_predictors_2026_12_11" / "stage6"
BUILDER = STAGE6 / "artifact" / "build_artifact.py"
CONTRACT = json.loads((STAGE6 / "bar_contract.json").read_text(encoding="utf-8"))


def _builder():
    spec = importlib.util.spec_from_file_location("foul_build_artifact", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_artifact_builder_self_test_passes(capsys):
    assert _builder().self_test() == 0, capsys.readouterr().out


def test_bar_contract_mirrors_foul_spec():
    assert CONTRACT["decisions"] == list(foul_spec.DECISION_CATEGORIES)
    assert CONTRACT["withheld_state"] == foul_spec.WITHHELD
    assert foul_spec.WITHHELD not in CONTRACT["decisions"]
    assert CONTRACT["prospective_states"] == list(foul_spec.PROSPECTIVE_STATES)
    assert CONTRACT["test_seasons"] == list(foul_spec.TEST_SEASONS)
    assert CONTRACT["prospective_season"] == foul_spec.PROSPECTIVE_SEASON
    assert CONTRACT["threshold_mcfadden"] == foul_spec.SKILL_THRESHOLD
    assert CONTRACT["interval_level"] == foul_spec.CONFIDENCE
    assert CONTRACT["bootstrap_resamples"] == foul_spec.RESAMPLES
    assert CONTRACT["subsets"] == list(foul_spec.SUBSETS)
    assert CONTRACT["main_groups"] == list(foul_spec.MAIN_GROUPS)
    assert CONTRACT["context_groups"] == list(foul_spec.CONTEXT_GROUPS)
    assert "withheld" in CONTRACT["bar_row_fields"]
    assert set(CONTRACT["withheld_row_excludes"]) <= set(CONTRACT["bar_row_fields"])
    assert set(CONTRACT["coverage_notes"]) == {foul_spec.TEST_SEASONS[-1]}


def test_contract_decision_rule_matches_foul_spec():
    """The builder's rule gives foul_spec.decision_category's answer on every combination, withheld included."""
    builder = _builder()
    combos = [(st, pr) for st in (False, True) for pr in (False, True)]
    for a in combos:
        for b in combos:
            spec_in = {s: {"statistical": c[0], "practical": c[1]} for s, c in zip(foul_spec.TEST_SEASONS, (a, b))}
            ours = [{"stat": c[0], "prac": c[1]} for c in (a, b)]
            assert builder.bar_decision(ours) == foul_spec.decision_category(spec_in)
    held = {foul_spec.TEST_SEASONS[0]: {"withheld": "row-set difference"},
            foul_spec.TEST_SEASONS[1]: {"statistical": True, "practical": True}}
    assert builder.bar_decision([{"withheld": "row-set difference"}, {"stat": True, "prac": True}]) \
        == foul_spec.decision_category(held) == foul_spec.WITHHELD
    assert foul_spec.prospective_state({"withheld": "reference nonconvergence"}) in CONTRACT["prospective_states"]


def test_builder_declared_names_mirror_foul_spec():
    builder = _builder()
    assert list(builder.CATEGORIES) == CONTRACT["decisions"] == list(foul_spec.DECISION_CATEGORIES)
    assert builder.WITHHELD == foul_spec.WITHHELD
    assert builder.TEST_SEASONS == foul_spec.TEST_SEASONS
    assert builder.BAR_MCFADDEN == foul_spec.SKILL_THRESHOLD
    assert set(builder.COVERAGE) == {"2025-26"}
    assert builder.SUBSETS == foul_spec.SUBSETS
    assert builder.WHERE_SUBSETS == ("overall", *foul_spec.SUBSETS)
    assert builder.MAIN_GROUPS == foul_spec.MAIN_GROUPS
    assert builder.CONTEXT_GROUPS == foul_spec.CONTEXT_GROUPS
    assert builder.ADDED_GROUPS == tuple(g for g in foul_spec.MAIN_GROUPS if g not in foul_spec.CONTEXT_GROUPS)
    assert len(builder.ADDED_GROUPS) == 9
    # D: the four declared pairs plus I(ii)'s pair; top 5 other pairs.
    assert builder.SHAP_PAIRS == foul_spec.SHAP_INTERACTION_PAIRS
    assert builder.PLAYER_PAIR == ("off_lineup_ft_pct_min", "endgame_window")
    assert builder.SHAP_TOP_PAIRS == foul_spec.SHAP_TOP_PAIRS
    assert builder.PD_TOP_FEATURES == foul_spec.PD_TOP_FEATURES
    assert builder.TYPE_TOP_FEATURES == foul_spec.TYPE_TOP_FEATURES
    assert builder.PERMUTATION_REPEATS == foul_spec.PERMUTATION_REPEATS
    # F: logistic, best HGB, best LightGBM and the five final networks, plus the reference and the main model.
    assert builder.FINAL_NETWORKS == foul_spec.FINAL_NETWORKS
    assert [m for m, (kind, _) in builder.MODELS.items() if kind == "network"] == list(foul_spec.FINAL_NETWORKS)
    assert set(builder.MODELS) == {"reference", "main", "logistic_all_features", "best_hgb", "best_lightgbm",
                                   *foul_spec.FINAL_NETWORKS}
    # H, I, K, L, M from the module constants and secondary_analyses() (declarations, no bound files).
    analyses = foul_spec.secondary_analyses()
    assert sorted(analyses) == list("ABCDEFGHIJKLMNOP")
    assert builder.SECONDARY_TARGETS == foul_spec.SECONDARY_TARGETS
    assert [list(p) for p in builder.DECLARED_PAIRS] == analyses["D"]["constants"]["interaction_pairs"] + \
        [list(builder.PLAYER_PAIR)]
    assert len(analyses["F"]["constants"]["paired_tests"]) == len(builder.PAIRED) + 1   # + "each ... - reference"
    reads = {f for features, _, _ in builder.PLAYER_READS.values() for f in features}
    assert reads <= set(analyses["I"]["constants"]["feature_columns_used"])
    assert list(builder.L2M_TERMS) == analyses["K"]["constants"]["terms"]
    assert not any("empty" in t for t in builder.L2M_TERMS)
    assert {m: list(t) for m, t in builder.HISTORY_MODELS.items()} == analyses["L"]["constants"]["models"]
    assert list(builder.LC_MULTIPLES) == list(foul_spec.LC_EXTRAPOLATE)
    assert list(builder.CLASSIFICATION_SUBSETS) == analyses["N"]["constants"]["subsets"]
    # P and the freeze.
    assert builder.REPLAY_MCFADDEN_TOL == foul_spec.REPLAY_SKILL_TOLERANCE
    assert builder.REPLAY_ENDPOINT_TOL == foul_spec.REPLAY_INTERVAL_TOLERANCE
    assert builder.REPLAY_FLOAT_SLACK == foul_spec.REPLAY_FLOAT_SLACK
    assert builder.REPLAY_SCRIPT == foul_spec.REPLAY_SCRIPT
    assert builder.FREEZE_TAG == foul_spec.FREEZE_TAG


def test_sample_is_synthetic_and_follows_the_declared_names():
    builder = _builder()
    _, sample = builder.load(builder.SAMPLE)
    assert sample["meta"]["sample"] is True
    assert not any(builder.REAL_SEASON.search(s) for _, s in builder.walk_strings(sample))
    facts = builder.validate(sample)
    assert facts["decision"] in builder.CATEGORIES
