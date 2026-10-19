"""The --test-names selection rule."""

import pytest

from pytest_boardfarm3.lib.test_names import selects


@pytest.mark.parametrize(
    ("item", "name", "expected"),
    [
        ("test_MVX_TST_42920", "MVX_TST-42920", True),
        ("test_MVX_TST_42920[dual]", "MVX_TST-42920", True),
        ("test_ping[MVX_TST-42920-ipv4]", "MVX_TST-42920", True),
        ("test_MVX_TST_429201", "MVX_TST-42920", False),
        ("test_other", "MVX_TST-42920", False),
    ],
)
def test_a_test_name_selects_its_items(item: str, name: str, expected: bool) -> None:
    assert selects(item, name) is expected


def test_test_names_filter_collection(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        test_demo="def test_MVX_TST_1():\n    pass\n\n\ndef test_MVX_TST_2():\n    pass\n",
    )
    result = pytester.runpytest("--test-names", "MVX_TST-1", "-p", "no:randomly")
    result.assert_outcomes(passed=1, deselected=1)
