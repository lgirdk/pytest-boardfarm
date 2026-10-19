"""The ``pytest`` session mode: run tests from the suite baked into the image."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from boardfarm3.api.modes import Command, ModeRequestError, SubprocessRun
from boardfarm3.api.redact import is_secret_key

if TYPE_CHECKING:
    import argparse

ROOT_ENV = "BOARDFARM_PYTEST_ROOT"
RUN_FIELDS = frozenset({"test_names", "test_files", "args", "env"})
# --test-names is the runner's: in a test_files run it would deselect inside
# the files, and run.test_names already says which names to run.
RUNNER_FLAGS = frozenset(
    {
        "--rootdir",
        "--junitxml",
        "--junit-xml",
        "--html",
        "--self-contained-html",
        "--board-name",
        "--env-config",
        "--inventory-config",
        "--save-console-logs",
        "--test-names",
    }
)
# --pyargs selects tests by package, --basetemp makes pytest delete its target, --log-file overwrites what it names, the run's own logs included.
REFUSED_FLAGS = frozenset({"--pyargs", "--basetemp", "--log-file"})
# board_type and board_labels would make lockable resources lock some other
# board than the one control leased.
RUNNER_OPTIONS = frozenset(
    {
        "board_name",
        "env_config",
        "inventory_config",
        "save_console_logs",
        "board_type",
        "board_labels",
    }
)
RESERVED_ENV = frozenset(
    {
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "BOARDFARM_SESSION_ID",
        "BOARDFARM_BOARD_NAME",
        "BOARDFARM_AGENT_PORT",
    }
)
# Agent-side options that are not boardfarm flags.
AGENT_OPTIONS = frozenset({"quiet_after"})
_GLOB = frozenset("*?[")


def suite_root() -> Path:
    """Return the root of the test suite this agent carries.

    :return: the resolved ``BOARDFARM_PYTEST_ROOT``
    :rtype: Path
    :raises ModeRequestError: when it is unset or not a directory
    """
    raw = os.environ.get(ROOT_ENV, "").strip()
    if not raw:
        msg = f"{ROOT_ENV} is not set: this agent has no test suite"
        raise ModeRequestError(msg)
    root = Path(raw).resolve()
    if not root.is_dir():
        msg = f"{ROOT_ENV}={raw} is not a directory"
        raise ModeRequestError(msg)
    return root


def resolve_test_file(entry: str, root: Path) -> Path:
    """Return the test file *entry* names, refusing anything but a plain file path.

    :param entry: a path relative to the suite root
    :type entry: str
    :param root: the suite root
    :type root: Path
    :return: the resolved path, inside *root*
    :rtype: Path
    :raises ModeRequestError: when *entry* is not one ``.py`` file in the suite
    """
    relative = Path(entry)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or "::" in entry
        or _GLOB & set(entry)
    ):
        msg = f"test file {entry!r} must be a plain path relative to the suite root"
        raise ModeRequestError(msg)
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        msg = f"test file {entry!r} resolves outside the suite"
        raise ModeRequestError(msg)
    if path.suffix != ".py" or not path.is_file():
        msg = f"test file {entry!r} is not a .py file in the suite"
        raise ModeRequestError(msg)
    return path


def option_flag(action: argparse.Action, value: object) -> list[str]:
    """Turn one option value into the flag that parses back to it.

    :param action: the boardfarm parser's action for the option
    :type action: argparse.Action
    :param value: the option's value
    :type value: object
    :return: the flag and its value, the bare flag, or nothing
    :rtype: list[str]
    """
    flag = next(
        (string for string in action.option_strings if string.startswith("--")),
        action.option_strings[0],
    )
    if action.nargs == 0:  # store_true / store_false
        return [flag] if bool(value) == bool(action.const) else []
    if value is None or value == "":
        return []
    return [flag, str(value)]


def _strings(value: object, field: str) -> list[str]:
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item for item in value)
    ):
        msg = f"run.{field} must be a non-empty list of strings"
        raise ModeRequestError(msg)
    return value


class PytestMode(SubprocessRun):
    """Run pytest with the session's boardfarm options and the requested tests."""

    stream_name = "pytest"

    def validate(self) -> None:
        """Refuse a run that is malformed or would escape the runner's control.

        :raises ModeRequestError: naming the first problem found
        """
        run = self.context.run
        unknown = sorted(set(run) - RUN_FIELDS)
        if unknown:
            msg = f"unknown run fields: {', '.join(unknown)}"
            raise ModeRequestError(msg)
        self._check_payload()
        root = suite_root()
        names = run.get("test_names")
        files = run.get("test_files")
        if (names is None) == (files is None):
            msg = "give exactly one of run.test_names and run.test_files"
            raise ModeRequestError(msg)
        if names is not None:
            for name in _strings(names, "test_names"):
                if any(char.isspace() for char in name):
                    msg = f"test name {name!r} contains whitespace"
                    raise ModeRequestError(msg)
        else:
            for entry in _strings(files, "test_files"):
                resolve_test_file(entry, root)
        self._check_args(run.get("args", []), root)
        self._check_env(run.get("env", {}))
        self.option_flags()

    def _check_payload(self) -> None:
        payload = self.context.payload
        inventory = payload.get("inventory")
        if not isinstance(inventory, dict) or not isinstance(payload.get("env"), dict):
            msg = "pytest runs need payload.inventory and payload.env objects"
            raise ModeRequestError(msg)
        if self.context.board_name not in inventory:
            msg = f"payload.inventory has no entry for {self.context.board_name}"
            raise ModeRequestError(msg)

    @staticmethod
    def _check_args(args: object, root: Path) -> None:
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            msg = "run.args must be a list of strings"
            raise ModeRequestError(msg)
        for arg in args:
            flag = arg.split("=", 1)[0]
            if flag in RUNNER_FLAGS:
                msg = f"{flag} is set by the runner"
                raise ModeRequestError(msg)
            if flag in REFUSED_FLAGS:
                msg = f"{flag} is not allowed in run.args"
                raise ModeRequestError(msg)
            if arg.startswith("-") and is_secret_key(flag):
                msg = (
                    f"{flag} carries a credential: pass it in options.plugin_args,"
                    " which never reaches argv"
                )
                raise ModeRequestError(msg)
            if not arg.startswith("-") and (
                "::" in arg
                or any((base / arg).exists() for base in (root, root.parent))
            ):
                # The suite has directories named like markers (voice, wifi),
                # so "-m voice" is refused too; "-m=voice" works. A node id
                # adds tests just as a path does.
                msg = (
                    f"run.args may not add test paths or node ids ({arg!r}):"
                    " select tests with run.test_names or run.test_files, and"
                    " join an option to its value with '=', e.g. -m=voice"
                )
                raise ModeRequestError(msg)

    @staticmethod
    def _check_env(env: object) -> None:
        if not isinstance(env, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in env.items()
        ):
            msg = "run.env must map names to strings"
            raise ModeRequestError(msg)
        reserved = sorted(RESERVED_ENV & env.keys())
        if reserved:
            msg = f"run.env may not set {', '.join(reserved)}"
            raise ModeRequestError(msg)

    def option_flags(self) -> tuple[list[str], list[str]]:
        """Return the session's options as boardfarm flags.

        :return: ``(public, secret)``; secret flags must never reach argv
        :rtype: tuple[list[str], list[str]]
        :raises ModeRequestError: for a runner-owned or unknown option
        """
        actions = {
            action.dest: action
            # argparse has no public way to list a parser's actions.
            for action in self.context.boardfarm_parser._actions  # noqa: SLF001
            if action.option_strings
        }
        options = dict(self.context.options)
        merged: dict[str, Any] = {
            **{key: value for key, value in options.items() if key != "plugin_args"},
            **(options.get("plugin_args") or {}),
        }
        public: list[str] = []
        secret: list[str] = []
        for dest, value in merged.items():
            if dest in AGENT_OPTIONS:
                continue
            if dest in RUNNER_OPTIONS:
                msg = f"option {dest} is set by the runner"
                raise ModeRequestError(msg)
            action = actions.get(dest)
            if action is None:
                msg = f"option {dest} is not a boardfarm flag"
                raise ModeRequestError(msg)
            if isinstance(value, (dict, list)):
                msg = f"option {dest} must be a string, number or boolean"
                raise ModeRequestError(msg)
            (secret if is_secret_key(dest) else public).extend(
                option_flag(action, value)
            )
        return public, secret

    def command(self) -> Command:
        """Replaced in Task 12.

        :raises NotImplementedError: always, until Task 12
        """  # noqa: D401  # placeholder, replaced in Task 12
        raise NotImplementedError

    def summary(self, exit_code: int | None, *, cancelled: bool) -> dict[str, Any]:
        """Replaced in Task 13.

        :param exit_code: unused until Task 13
        :type exit_code: int | None
        :param cancelled: unused until Task 13
        :type cancelled: bool
        :raises NotImplementedError: always, until Task 13
        """  # noqa: D401  # placeholder, replaced in Task 13
        raise NotImplementedError
