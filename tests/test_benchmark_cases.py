import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from benchmark.cases import load_case_pairs
from benchmark.humanevalfix import draw_humanevalfix_ids
from code_review.schemas import ReviewRequest

DEVELOPMENT_PAIRS = Path(__file__).resolve().parents[1] / "benchmark" / "data" / "humanevalfix-python-dev.json"


@pytest.fixture
def manifest_copy(tmp_path):
    return json.loads(DEVELOPMENT_PAIRS.read_text(encoding="utf-8")), tmp_path / "pairs.json"


def test_loads_selected_humanevalfix_pairs():
    pairs = load_case_pairs(DEVELOPMENT_PAIRS)

    assert [pair.task_id for pair in pairs] == ["Python/99", "Python/123", "Python/103"]
    for pair in pairs:
        assert pair.source == "HumanEvalFix"
        assert pair.revision == "e17a8f6470264286bc6a52eb8263582083bf3bf6"
        assert isinstance(pair.faulty.request, ReviewRequest)
        assert isinstance(pair.corrected.request, ReviewRequest)
        assert pair.faulty.expected_findings
        assert pair.corrected.expected_findings == []
        assert pair.faulty.request.files != pair.corrected.request.files


@pytest.mark.parametrize("variant", ["faulty", "corrected"])
def test_rejects_missing_variant(manifest_copy, variant):
    pairs, path = manifest_copy
    del pairs[0][variant]
    path.write_text(json.dumps(pairs), encoding="utf-8")

    with pytest.raises(ValidationError, match=variant):
        load_case_pairs(path)


@pytest.mark.parametrize("variant", ["faulty", "corrected"])
def test_rejects_duplicate_file_path(manifest_copy, variant):
    pairs, path = manifest_copy
    files = pairs[0][variant]["request"]["files"]
    files.append({**files[0], "content": files[0]["content"] + "\n"})
    path.write_text(json.dumps(pairs), encoding="utf-8")

    with pytest.raises(ValidationError, match="Duplicate source file path"):
        load_case_pairs(path)


def test_rejects_duplicate_pair_id(manifest_copy):
    pairs, path = manifest_copy
    pairs[1]["id"] = pairs[0]["id"]
    path.write_text(json.dumps(pairs), encoding="utf-8")

    with pytest.raises(ValueError, match="Duplicate pair ID"):
        load_case_pairs(path)


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"file": "missing.py"}, "reference file"),
        ({"line": 0}, "greater than or equal to 1"),
        ({"line": 2, "end_line": 1}, "end_line"),
        ({"line": None, "end_line": 1}, "end_line"),
        ({"line": 999, "end_line": None}, "exceeds the length"),
    ],
)
def test_rejects_invalid_finding_location(manifest_copy, updates, message):
    pairs, path = manifest_copy
    pairs[0]["faulty"]["expected_findings"][0].update(updates)
    path.write_text(json.dumps(pairs), encoding="utf-8")

    with pytest.raises(ValidationError, match=message):
        load_case_pairs(path)


def test_accepts_reference_without_line(manifest_copy):
    pairs, path = manifest_copy
    reference = pairs[0]["faulty"]["expected_findings"][0]
    reference.pop("line", None)
    reference.pop("end_line", None)
    path.write_text(json.dumps(pairs), encoding="utf-8")

    assert load_case_pairs(path)[0].faulty.expected_findings[0].line is None


def test_rejects_identical_variants(manifest_copy):
    pairs, path = manifest_copy
    pairs[0]["corrected"]["request"]["files"] = pairs[0]["faulty"]["request"]["files"]
    path.write_text(json.dumps(pairs), encoding="utf-8")

    with pytest.raises(ValidationError, match="must differ"):
        load_case_pairs(path)


def source_row(task_id: str, **updates):
    return {
        "task_id": task_id,
        "declaration": "def identity(value):",
        "docstring": "Return the input value.",
        "entry_point": "identity",
        "test": "assert identity(1) == 1",
        "buggy_solution": "    return value - 1",
        "canonical_solution": "    return value",
        **updates,
    }


def test_draws_eligible_python_ids_independent_of_input_order():
    rows = [
        source_row("Python/2"),
        source_row("python/3"),
        source_row("Java/0"),
        source_row("Python/0", test=" "),
        source_row("Python/1", buggy_solution="return value"),
        source_row("Python/10"),
    ]

    assert draw_humanevalfix_ids(rows, seed=42, count=2) == ["python/3", "Python/10"]
    assert draw_humanevalfix_ids(reversed(rows), seed=42, count=2) == ["python/3", "Python/10"]


def test_rejects_duplicate_task_id_when_drawing():
    rows = [source_row("Python/1"), source_row("Python/1")]

    with pytest.raises(ValueError, match="Duplicate eligible task ID"):
        draw_humanevalfix_ids(rows, seed=42, count=1)
