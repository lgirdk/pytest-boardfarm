"""pytest-boardfarm offers the pytest mode to boardfarm API agents."""

import pytest

pytest.importorskip("boardfarm3.api.modes")

from boardfarm3.api.modes import load_plugin_modes

from pytest_boardfarm3.api.mode import PytestMode


def test_the_pytest_mode_is_offered_through_its_entry_point() -> None:
    assert load_plugin_modes().get("pytest") is PytestMode
