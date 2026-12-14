"""The foul-predictor results stay out of the GitHub Pages build until the owner releases them.

GitHub Pages serves the public site from main's root with a legacy Jekyll build, so every committed Markdown file
becomes a page and every JSON file is served. ``_config.yml`` excludes the results files from that build
(docs/DECISIONS.md, 2026-12-14 UTC). This test fails if the file or any exclusion is missing.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = {
    "research/foul_predictors_2026_12_11/stage5/RESULTS.md",
    "research/foul_predictors_2026_12_11/stage5/records.json",
    "research/foul_predictors_2026_12_11/stage5/posthoc_O.json",
    "research/foul_predictors_2026_12_11/stage5/posthoc_O.py",
    "research/foul_predictors_2026_12_11/stage5/operator",
    "research/foul_predictors_2026_12_11/stage6",
    "docs/paper",
    "predictor",
}


def _excluded() -> set[str]:
    """The ``exclude:`` list of a flat ``_config.yml`` (no YAML library is a dependency)."""
    lines = (ROOT / "_config.yml").read_text(encoding="utf-8").splitlines()
    keys = [i for i, line in enumerate(lines) if line and not line.startswith((" ", "#"))]
    assert [lines[i] for i in keys] == ["exclude:"], "only an exclude list is expected in _config.yml"
    items = [line.strip() for line in lines[keys[0] + 1:] if line.strip() and not line.strip().startswith("#")]
    assert all(item.startswith("- ") for item in items)
    return {item[2:].strip().strip("'\"") for item in items}


def test_results_are_excluded_from_the_pages_build():
    assert REQUIRED <= _excluded()


def test_no_nojekyll_bypass():
    # A .nojekyll file would turn the Jekyll build off and with it every exclusion.
    assert not (ROOT / ".nojekyll").exists()


def test_excluded_paths_are_relative_and_inside_the_repository():
    for entry in _excluded():
        assert not entry.startswith("/") and ".." not in Path(entry).parts
