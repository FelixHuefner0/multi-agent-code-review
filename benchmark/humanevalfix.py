import random
from collections.abc import Iterable, Mapping

_REFERENCE_FIELDS = ("declaration", "docstring", "entry_point", "test")


def draw_humanevalfix_ids(
    rows: Iterable[Mapping[str, object]], *, seed: int, count: int
) -> list[str]:
    eligible_ids = set()
    for row in rows:
        task_id = row.get("task_id")
        if not isinstance(task_id, str):
            continue
        language, _, identifier = task_id.partition("/")
        if language.casefold() != "python" or not identifier:
            continue

        evidence = (row.get(field) for field in _REFERENCE_FIELDS)
        if any(not isinstance(value, str) or not value.strip() for value in evidence):
            continue
        faulty = row.get("buggy_solution")
        corrected = row.get("canonical_solution")
        if not isinstance(faulty, str) or not isinstance(corrected, str):
            continue
        if not faulty.strip() or not corrected.strip() or faulty.strip() == corrected.strip():
            continue

        if task_id in eligible_ids:
            raise ValueError(f"Duplicate eligible task ID: {task_id!r}")
        eligible_ids.add(task_id)

    return random.Random(seed).sample(sorted(eligible_ids), count)
