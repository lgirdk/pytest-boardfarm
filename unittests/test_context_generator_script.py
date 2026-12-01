"""Tests for the boardfarm3 pytest-generator context script."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

from pytest_boardfarm3.scripts import test_context_generator as generator

if TYPE_CHECKING:
    import pytest

SCRIPT = Path(generator.__file__)


class _Template(ABC):
    @abstractmethod
    def ping(self) -> None:
        """Ping."""


def test_templates_without_public_members_are_an_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A run that finds templates but no public members fails with code 3."""
    monkeypatch.setattr(generator, "discover_templates", lambda _: [_Template])
    monkeypatch.setattr(generator, "get_members", lambda _: [])

    with caplog.at_level(logging.INFO, logger=generator.logger.name):
        assert generator.main(["--dry-run"]) == 3

    assert [r.levelno for r in caplog.records] == [logging.ERROR]
    assert "none had public members" in caplog.text


def test_a_dry_run_keeps_log_messages_out_of_the_document(tmp_path: Path) -> None:
    """Log messages go to stderr, so stdout carries only the .md."""
    pkg = tmp_path / "bf_ctx_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "broken.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    (pkg / "good.py").write_text(
        "from abc import ABC, abstractmethod\n\n\n"
        "class GoodTemplate(ABC):\n"
        "    @abstractmethod\n"
        "    def ping(self) -> None:\n"
        '        """Ping."""\n',
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}

    run = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "--dry-run", "--package", "bf_ctx_pkg"],
        capture_output=True,
        check=False,
        env=env,
        text=True,
    )

    assert run.returncode == 0, run.stderr
    assert "GoodTemplate" in run.stdout
    assert "failed to import bf_ctx_pkg.broken" not in run.stdout
    assert "failed to import bf_ctx_pkg.broken" in run.stderr
