"""Regression: a test that leaves ``foul_guard`` installed must not change the next test (``conftest.py``).

At f20b9ce, ``test_foul_replay``'s call of ``independent_replay.main()`` left the guard installed. Locally a torch test's
fixture removed it before ``test_foul_sequences`` ran; on GitHub CI (no torch) it did not, and two sequence tests were
refused by the guard. The two tests below run in file order: the first leaves the guard installed, as that test did,
and the second must start without it.
"""
from whistle_research import foul_guard


def test_a_test_leaves_the_guard_installed():
    foul_guard.install()
    assert foul_guard.is_installed()


def test_the_next_test_starts_without_the_guard():
    assert not foul_guard.is_installed()
