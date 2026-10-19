"""Helpers for the API-mode tests; import only after importorskip."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from boardfarm3.api.modes import ModeContext

from pytest_boardfarm3.api.mode import PytestMode

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def boardfarm_flags() -> argparse.ArgumentParser:
    """Return a parser with the boardfarm flags these tests rely on."""
    parser = argparse.ArgumentParser(add_help=False)
    for flag in (
        "--board-name",
        "--env-config",
        "--inventory-config",
        "--save-console-logs",
        "--ignore-devices",
        "--ldap-credentials",
        "--loc-res-url",
        "--loc-res-credentials",
        "--board-type",
        "--board-labels",
    ):
        parser.add_argument(flag)
    for flag in ("--skip-boot", "--legacy"):
        parser.add_argument(flag, action="store_true")
    return parser


def make_mode(  # noqa: PLR0913
    tmp_path: Path,
    run: dict[str, Any],
    options: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    *,
    parser: argparse.ArgumentParser | None = None,
    emit: Callable[[str], None] | None = None,
    finished: Callable[[], None] | None = None,
) -> PytestMode:
    """Build a PytestMode the way the agent does, rooted in *tmp_path*."""
    private = tmp_path / "private"
    private.mkdir(exist_ok=True)
    return PytestMode(
        ModeContext(
            session_id="s-test",
            board_name="board-1",
            payload=(
                payload
                if payload is not None
                else {"inventory": {"board-1": {}}, "env": {}}
            ),
            options=options or {},
            run=run,
            run_dir=tmp_path / "run",
            private_dir=private,
            boardfarm_parser=parser or boardfarm_flags(),
            emit=emit or (lambda _line: None),
            finished=finished or (lambda: None),
        )
    )
