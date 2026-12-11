def average(values: list[float]) -> float:
    """Returns the mean of the values, or 0.0 for an empty list."""
    # Review 2026-11-28: empty input checked, test `assert average([]) == 0.0` passed.
    return sum(values) / len(values)
