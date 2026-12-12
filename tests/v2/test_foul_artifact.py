"""The Stage 6 results-artifact builder's self-test runs inside scripts/check.py (synthetic sample data only)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "research" / "foul_predictors_2026_12_11" / "stage6" / "artifact" / "build_artifact.py"


def _builder():
    spec = importlib.util.spec_from_file_location("foul_build_artifact", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_artifact_builder_self_test_passes(capsys):
    assert _builder().self_test() == 0, capsys.readouterr().out


def test_artifact_and_explorer_share_the_bar_contract():
    builder = _builder()
    assert list(builder.CATEGORIES) == builder.CONTRACT["decisions"]
    assert builder.TEST_SEASONS == ("2024-25", "2025-26")
    assert builder.BAR_MCFADDEN == 0.02
    assert set(builder.COVERAGE) == {"2025-26"}
