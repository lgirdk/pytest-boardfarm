"""The plugin's logging config must not print records pytest already prints."""

import copy

import pytest

from pytest_boardfarm3.boardfarm_plugin import _live_logging_enabled, _logging_config
from pytest_boardfarm3.configs import LOGGING_CONFIG


def test_live_logging_drops_the_root_handler() -> None:
    config = _logging_config(live_logging=True)
    assert config["root"]["handlers"] == []
    assert config["root"]["level"] == "DEBUG"


@pytest.mark.parametrize("name", ["pexpect", "httpcore"])
def test_live_logging_drops_non_propagating_handlers(name: str) -> None:
    # pytest attaches its handler to non-propagating loggers too, so a handler
    # of ours there would print every record a second time.
    logger = _logging_config(live_logging=True)["loggers"][name]
    assert logger["handlers"] == []
    assert logger["propagate"] is False
    assert logger["level"] == LOGGING_CONFIG["loggers"][name]["level"]


def test_live_logging_reaches_non_propagating_loggers_once(
    pytester: pytest.Pytester,
) -> None:
    """One pexpect record is printed once under live logging, not twice."""
    pytester.makeconftest(
        "import logging.config\n"
        "from pytest_boardfarm3.boardfarm_plugin import (\n"
        "    _live_logging_enabled, _logging_config)\n"
        "def pytest_configure(config):\n"
        "    logging.config.dictConfig(\n"
        "        _logging_config(_live_logging_enabled(config)))\n"
    )
    pytester.makepyfile(
        "import logging\n"
        "def test_log():\n"
        "    logging.getLogger('pexpect.lan.console').debug('PEXPECT-MARK')\n"
        "    logging.getLogger('boardfarm3.demo').debug('ROOT-MARK')\n"
    )
    result = pytester.runpytest_subprocess(
        "-p",
        "no:randomly",
        "-p",
        "no:cacheprovider",
        "-o",
        "log_cli=true",
        "-o",
        "log_cli_level=DEBUG",
        "--capture=tee-sys",
    )
    output = result.stdout.str() + result.stderr.str()
    assert output.count("PEXPECT-MARK") == 1
    assert output.count("ROOT-MARK") == 1


def test_without_live_logging_the_config_is_unchanged() -> None:
    assert _logging_config(live_logging=False) == LOGGING_CONFIG


def test_the_shared_config_is_never_modified() -> None:
    before = copy.deepcopy(LOGGING_CONFIG)
    _logging_config(live_logging=True)
    _logging_config(live_logging=False)
    assert before == LOGGING_CONFIG


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], False),
        (["-o", "log_cli=true"], True),
        (["-o", "log_cli=false"], False),
        (["--log-cli-level=INFO"], True),
    ],
)
def test_live_logging_follows_pytest(
    pytester: pytest.Pytester, args: list[str], expected: bool
) -> None:
    assert _live_logging_enabled(pytester.parseconfig(*args)) is expected
