"""How a ``--test-names`` entry selects collected tests."""


def selects(item_name: str, test_name: str) -> bool:
    """Return whether *test_name* selects the collected item called *item_name*.

    ``MVX_TST-42920`` selects ``test_MVX_TST_42920``, any parametrisation of
    it, and any item whose name contains ``MVX_TST-42920-``.

    :param item_name: the collected item's name
    :type item_name: str
    :param test_name: one ``--test-names`` entry
    :type test_name: str
    :return: True when the entry selects the item
    :rtype: bool
    """
    function = f"test_{test_name.replace('-', '_')}"
    return (
        item_name == function
        or f"{function}[" in item_name
        or f"{test_name}-" in item_name
    )
