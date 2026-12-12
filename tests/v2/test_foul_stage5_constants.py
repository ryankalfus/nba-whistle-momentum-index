"""Season constants outside ``foul_spec`` that the Stage 5 runner and freeze depend on.

``foul_runner.L2M_FIT_SETS`` and ``PLAYOFF_GAP_SEASON`` have no import-time assertion: a season missing from
``TEST_SEASONS`` would silently take analysis K's "missing" path or drop the 2025-26 coverage note. ``foul_freeze``'s
primary-bootstrap consistency check names its seasons literally. The season-shifted rehearsal had to patch all of
them by hand (its finding 4). These tests tie them to ``foul_spec`` so ``scripts/check.py`` fails before a freeze if
they drift. Test-only: no bound module changes.
"""
import ast
import re
from pathlib import Path

from whistle_research import foul_freeze, foul_runner, foul_spec

SEASON = re.compile(r"^20\d\d-\d\d$")


def test_l2m_fit_sets_name_test_seasons_and_declared_game_types():
    assert foul_runner.L2M_FIT_SETS
    assert set(foul_runner.L2M_FIT_SETS) <= set(foul_spec.TEST_SEASONS)
    for game_types in foul_runner.L2M_FIT_SETS.values():
        assert game_types and set(game_types) <= set(foul_spec.GAME_TYPES)


def test_playoff_seasons_are_test_seasons_and_the_gap_note_is_reachable():
    assert foul_runner.PLAYOFFS_ALONE_SEASON in foul_spec.TEST_SEASONS
    assert foul_runner.PLAYOFF_GAP_SEASON in foul_spec.TEST_SEASONS
    notes = {season: foul_runner.coverage_note(season) for season in foul_spec.TEST_SEASONS}
    assert notes[foul_runner.PLAYOFF_GAP_SEASON] == foul_spec.PLAYOFF_GAP_2025_26
    assert sum(note is not None for note in notes.values()) == 1


def _season_tuples(path: Path) -> list[tuple[str, ...]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [tuple(e.value for e in node.elts) for node in ast.walk(tree)
            if isinstance(node, ast.Tuple) and node.elts
            and all(isinstance(e, ast.Constant) and isinstance(e.value, str) and SEASON.match(e.value)
                    for e in node.elts)]


def test_freeze_primary_bootstrap_check_lists_the_season_index_in_order():
    """The only season literal in foul_freeze is the primary-bootstrap check's; it must follow SEASON_INDEX (k = 1, 2,
    3), the order of ``spec.stream("primary_bootstrap", k)`` it is compared with."""
    ordered = tuple(sorted(foul_spec.SEASON_INDEX, key=foul_spec.SEASON_INDEX.get))
    assert [foul_spec.SEASON_INDEX[s] for s in ordered] == [1, 2, 3]
    assert ordered[:2] == foul_spec.TEST_SEASONS
    assert _season_tuples(Path(foul_freeze.__file__)) == [ordered]
