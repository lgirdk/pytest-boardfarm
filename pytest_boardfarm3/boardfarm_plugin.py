"""pytest boardfarm plugin module."""

from __future__ import annotations

import asyncio
import copy
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from boardfarm3.lib.boardfarm_config import (
    BoardfarmConfig,
    get_json,
)
from boardfarm3.lib.device_manager import DeviceManager, get_device_manager
from boardfarm3.main import get_plugin_manager
from pytest import Config, Item, Parser, Session, TestReport  # noqa: PT013

from pytest_boardfarm3.configs import LOGGING_CONFIG
from pytest_boardfarm3.lib.argument_parser import ArgumentParser
from pytest_boardfarm3.lib.html_report import get_boardfarm_html_table_report
from pytest_boardfarm3.lib.utils import capture_boardfarm_logs, is_env_matching

if TYPE_CHECKING:
    from collections.abc import Generator

    from _pytest.logging import LoggingPlugin


BOARDFARM_PLUGIN_NAME = "_boardfarm"

THIS_TZ = datetime.now(UTC).astimezone().tzinfo


def _live_logging_enabled(config: Config) -> bool:
    """Tell whether pytest prints log records live, as its logging plugin does.

    :param config: pytest config
    :type config: Config
    :return: True when ``log_cli`` or ``--log-cli-level`` is set
    :rtype: bool
    """
    return config.getoption("log_cli_level", None) is not None or bool(
        config.getini("log_cli")
    )


def _logging_config(live_logging: bool) -> dict:
    """Return the logging config to install for this pytest session.

    With live logging on, pytest attaches its own handler to the root logger
    and to every non-propagating logger (pexpect, httpcore), so it already
    prints every record. A handler of ours on any of them would print each
    record a second time, so none of them gets one: the config then only
    sets levels and propagation.

    :param live_logging: whether pytest's live logging is enabled
    :type live_logging: bool
    :return: a copy of LOGGING_CONFIG, adjusted for live logging
    :rtype: dict
    """
    logging_config = copy.deepcopy(LOGGING_CONFIG)
    if live_logging:
        logging_config["root"]["handlers"] = []
        for logger in logging_config.get("loggers", {}).values():
            logger["handlers"] = []
    return logging_config


class BoardfarmPlugin:
    """Pytest boardfarm plugin."""

    # pylint: disable=no-member  # hook calls are not a member

    def __init__(self) -> None:
        """Initialize boardfarm plugin."""
        self._session_config: Config = None
        self._test_start_time: datetime = None
        self._deployment_setup_data: dict = {}
        self._deployment_teardown_data: dict = {}
        self._plugin_manager = get_plugin_manager()
        self.device_manager: DeviceManager = None
        self.boardfarm_config: BoardfarmConfig = None

    def pytest_addoption(self, parser: Parser) -> None:
        """Add command line arguments to pytest.

        :param parser: argument parser
        :type parser: Parser
        """
        self._plugin_manager.hook.boardfarm_add_cmdline_args(
            argparser=ArgumentParser(parser),
        )

    def deploy_boardfarm_devices(self) -> None:
        """Deploy boardfarm devices to the environment."""
        self.device_manager = self._plugin_manager.hook.boardfarm_register_devices(
            config=self.boardfarm_config,
            cmdline_args=self._session_config.option,
            plugin_manager=self._plugin_manager,
        )
        asyncio.run(
            self._plugin_manager.hook.boardfarm_setup_env(
                config=self.boardfarm_config,
                cmdline_args=self._session_config.option,
                plugin_manager=self._plugin_manager,
                device_manager=self.device_manager,
            ),
        )

    def release_boardfarm_devices(self) -> None:
        """Release boardfarm devices after the test execution."""
        deployment_status = (
            {"status": "success"}
            if "exception" not in self._deployment_setup_data
            else {
                "status": "failed",
                "exception": self._deployment_setup_data.get("exception")[1],
            }
        )
        self._plugin_manager.hook.boardfarm_release_devices(
            config=self.boardfarm_config,
            cmdline_args=self._session_config.option,
            plugin_manager=self._plugin_manager,
            deployment_status=deployment_status,
            device_manager=self.device_manager,
        )

    @pytest.hookimpl(hookwrapper=True)
    def pytest_sessionstart(self, session: Session) -> Generator[None]:
        """Deploy devices to environment and them release after use.

        :param session: pytest session instance
        :type session: Session
        """
        yield
        self._session_config = session.config
        self._plugin_manager.hook.boardfarm_configure(
            cmdline_args=self._session_config.option,
            plugin_manager=self._plugin_manager,
        )
        inventory_config = self._plugin_manager.hook.boardfarm_reserve_devices(
            cmdline_args=self._session_config.option,
            plugin_manager=self._plugin_manager,
        )

        self.boardfarm_config = self._plugin_manager.hook.boardfarm_parse_config(
            cmdline_args=self._session_config.option,
            inventory_config=inventory_config,
            env_config=get_json(self._session_config.option.env_config),
        )

    @staticmethod
    def _get_device_manager() -> DeviceManager | None:
        try:
            return get_device_manager()
        except ValueError:
            return None

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtestloop(self, session: Session) -> Generator[None]:
        """Deploy devices to environment and them release after use.

        :param session: pytest session instance
        :type session: Session
        """
        logging_plugin: LoggingPlugin = session.config.pluginmanager.get_plugin(
            "logging-plugin",
        )
        device_manager = self._get_device_manager()
        try:
            if device_manager is None:
                logging_plugin.log_cli_handler.set_when("boardfarm setup")
                capture_boardfarm_logs(
                    logging_plugin,
                    self.deploy_boardfarm_devices,
                    capture_to=self._deployment_setup_data,
                )
            else:
                self.device_manager = device_manager
            yield
        finally:
            if device_manager is None:
                logging_plugin.log_cli_handler.set_when("boardfarm teardown")
                capture_boardfarm_logs(
                    logging_plugin,
                    self.release_boardfarm_devices,
                    capture_to=self._deployment_teardown_data,
                )

    @staticmethod
    def pytest_configure(config: Config) -> None:
        """Initialize env_req marker.

        :param config: pytest config
        :type config: Config
        """
        logging.config.dictConfig(_logging_config(_live_logging_enabled(config)))
        config.addinivalue_line(
            "markers",
            "env_req(env_req: Dict): mark test with environment request. Skip"
            " test if environment check fails.\n"
            'Example: @pytest.mark.env_req({"environment_def":{"board":'
            '{"eRouter_Provisioning_mode":["dual"]}}})',
        )

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_setup(self, item: Item) -> Generator[None]:
        """Pytest run test setup hook wrapper to validate env_req marker.

        :param item: test item
        :type item: Item
        """
        env_req_marker = item.get_closest_marker("env_req")
        if (
            env_req_marker
            and env_req_marker.args
            and not is_env_matching(
                env_req_marker.args[0],
                self.boardfarm_config.env_config,
            )
        ):
            pytest.skip("Environment mismatch. Skipping")
        elif env_req_marker and env_req_marker.args:
            self._plugin_manager.hook.contingency_check(
                env_req=env_req_marker.args[0],
                device_manager=self.device_manager,
            )

        yield

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self) -> Generator[None]:
        """Capture test start and end time for the html report."""
        self._test_start_time = datetime.now(tz=THIS_TZ)
        yield
        self._test_start_time = None

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: Item) -> Generator[None]:
        """Save test start time to put in html execution report."""
        outcome = yield
        report: TestReport = outcome.get_result()  # type: ignore[attr-defined]
        report.test_start_time = self._test_start_time  # type: ignore[attr-defined]
        if report.when != "call":
            return
        pytest_html = item.config.pluginmanager.getplugin("html")
        if pytest_html is None:
            return
        report.extra = [  # type: ignore[attr-defined]
            pytest_html.extras.image(image[1], image[0])
            for image in report.user_properties
            if ".png" in list(image)[1]  # type: ignore[operator]
        ]

    @staticmethod
    @pytest.hookimpl(optionalhook=True)
    def pytest_html_results_table_header(cells: list[str]) -> None:
        """Add test start time custom header in html report.

        :param cells: html table header list
        :type cells: list[str]
        """
        cells.insert(0, '<th class="sortable" data-column-type="time">Start Time</th>')
        cells.insert(
            1,
            '<th class="sortable" data-column-type="time" style="display: none;">'
            "Hidden Time</th>",
        )

    @staticmethod
    @pytest.hookimpl(optionalhook=True)
    def pytest_html_results_table_row(report: TestReport, cells: list[str]) -> None:
        """Add test test start time in the html report.

        :param report: test execution report
        :type report: TestReport
        :param cells: html table row list
        :type cells: list[str]
        """
        test_start_time = (
            report.test_start_time
            if hasattr(report, "test_start_time")
            else datetime.now(tz=THIS_TZ)
        )
        epoch_time = test_start_time.strftime("%s %f")
        start_time_test = test_start_time.strftime("%d-%m-%Y %H:%M:%S:%f")
        cells.insert(
            0,
            f'<td class="col-time" style="display: none;">{epoch_time}</td>',
        )
        cells.insert(1, f'<td class="col-time">{start_time_test}</td>')

    @pytest.hookimpl(optionalhook=True)
    def pytest_html_results_summary(self, postfix: list[str]) -> None:
        """Update the html report with boardfarm deployment and environment details.

        :param postfix: html report postfix content list
        :type postfix: list[str]
        """
        postfix.extend(
            [
                "<h3>Boardfarm</h3>",
                get_boardfarm_html_table_report(
                    self._session_config,
                    self.device_manager,
                    self.boardfarm_config,
                    self._deployment_setup_data,
                    self._deployment_teardown_data,
                ),
                "<br>",
            ],
        )
