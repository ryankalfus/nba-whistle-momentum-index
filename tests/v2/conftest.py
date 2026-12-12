"""Test isolation shared by every ``tests/v2`` module.

``foul_guard.install()`` patches process-wide functions (``open``, ``os.scandir``, ...). A test that installs it, directly
or through a script's ``main()`` (``independent_replay.main`` installs it first), and does not remove it changes every
later test in the same pytest process. Whether a later test then fails depends on which tests run in between: GitHub CI
has no torch, so the torch tests (whose fixture removed it) are skipped there and ``test_foul_sequences`` failed after
``test_foul_replay`` (CI runs 48988961633 and 48988980213 at f20b9ce). Each test therefore ends in the guard state it
started in. Tests that need the guard install it themselves.
"""
import pytest

from whistle_research import foul_guard


@pytest.fixture(autouse=True)
def _restore_foul_guard():
    installed = foul_guard.is_installed()
    yield
    if not installed and foul_guard.is_installed():
        foul_guard.uninstall()
