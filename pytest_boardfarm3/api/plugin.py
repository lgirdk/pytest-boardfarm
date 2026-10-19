"""Registers the ``pytest`` session mode with the boardfarm API agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pluggy import HookimplMarker

if TYPE_CHECKING:
    from boardfarm3.api.modes import SessionMode

hookimpl_api = HookimplMarker("boardfarm_api")


@hookimpl_api
def boardfarm_add_api_modes() -> dict[str, type[SessionMode]]:
    """Offer the ``pytest`` mode.

    :return: the mode class by name
    :rtype: dict[str, type[SessionMode]]
    """
    # Imported here so this module loads even where boardfarm3.api is absent.
    from pytest_boardfarm3.api.mode import PytestMode  # noqa: PLC0415

    return {"pytest": PytestMode}
