def last_n(items: list, n: int) -> list:
    """Returns the last n items.

    >>> last_n([1, 2, 3], 1)
    [2, 3]
    """
    return items[len(items) - n - 1:]
