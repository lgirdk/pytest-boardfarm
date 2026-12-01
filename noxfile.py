"""Lint and test pytest-boardfarm on multiple Python versions."""

import os
import re
from pathlib import Path

import nox

PYTHON_VERSIONS = ["3.11", "3.12", "3.13", "3.14"]

nox.options.default_venv_backend = "uv"
nox.options.error_on_external_run = True


def _pre_commit_rev(repo: str) -> str:
    """Return the version .pre-commit-config.yaml pins for a hook repo.

    :param repo: the hook repo's URL, as written in the config
    :type repo: str
    :return: the pinned rev without its leading ``v``
    :rtype: str
    :raises RuntimeError: when the config does not pin that repo
    """
    config = Path(__file__).with_name(".pre-commit-config.yaml")
    match = re.search(
        rf"- repo: {re.escape(repo)}\s*\n\s*rev: v?(\S+)",
        config.read_text(encoding="utf-8"),
    )
    if match is None:
        msg = f"{config.name} pins no rev for {repo}"
        raise RuntimeError(msg)
    return match.group(1)


@nox.session(python=PYTHON_VERSIONS)
def lint(session: nox.Session) -> None:
    """Lint with ruff (format + check) and mypy.

    Ruff is the version the pre-commit hook pins, so both lint alike.
    """
    ruff = _pre_commit_rev("https://github.com/astral-sh/ruff-pre-commit")
    session.install("-e", ".[dev]", f"ruff=={ruff}")
    session.run("ruff", "format", "--check", ".")
    session.run("ruff", "check", ".")
    session.run("mypy", "pytest_boardfarm3")


@nox.session(python=PYTHON_VERSIONS)
def test(session: nox.Session) -> None:
    """Run the unit-test suite.

    The API mode tests need ``boardfarm3.api``, which the boardfarm3 on PyPI
    lacks, so they skip there. Point ``BOARDFARM3_SRC`` at a boardfarm checkout
    to test against it instead.
    """
    packages = ["-e", ".[test]"]
    if src := os.environ.get("BOARDFARM3_SRC"):
        packages.append(f"{Path(src).resolve()}[api]")
    session.install(*packages)
    session.run("pytest")
