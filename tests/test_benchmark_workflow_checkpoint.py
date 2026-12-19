import json
from types import SimpleNamespace

import pytest

from benchmark import run_final_workflow_holdout as holdout
from benchmark.comparison import _ReviewOutcome


@pytest.mark.asyncio
async def test_longer_timeout_retains_successes_and_retries_each_failure_once(tmp_path, monkeypatch):
    pairs = [
        SimpleNamespace(id=f"pair-{i}", task_id=f"task-{i}", source="HumanEvalFix",
                        faulty=f"faulty-{i}", corrected=f"corrected-{i}")
        for i in range(2)
    ]
    old_results = tmp_path / "old.json"
    new_results = tmp_path / "new.json"
    calls = []

    async def record_review(case, *args, **kwargs):
        calls.append(case)
        attempts = {
            "corrected-0": ["timeout", "success"],
            "faulty-1": [None, "success"],
            "corrected-1": ["runtime_error", "invalid_output"],
        }.get(case, ["success"])
        status = attempts[calls.count(case) - 1]
        if status is None:
            raise RuntimeError("Stopped before this review checkpointed")
        return _ReviewOutcome(status, 0.1)

    monkeypatch.setattr(holdout, "load_holdout_pairs", lambda: pairs)
    monkeypatch.setattr(holdout, "build_functional_checks", lambda _: {})
    monkeypatch.setattr(holdout, "_run_review", record_review)
    with pytest.raises(RuntimeError, match="Stopped before"):
        await holdout.run_shard("sol", 0, 1, old_results, git_head="first", resume=False)
    old_report = old_results.read_bytes()

    options = {"git_head": "second", "timeout_seconds": 900, "continue_from": old_results, "retry_failed_once": True}
    await holdout.run_shard("sol", 0, 1, new_results, resume=False, **options)
    await holdout.run_shard("sol", 0, 1, new_results, resume=True, **options)

    assert old_results.read_bytes() == old_report
    assert calls == ["faulty-0", "corrected-0", "faulty-1", "faulty-1", "corrected-1", "corrected-0", "corrected-1"]
    report = json.loads(new_results.read_text(encoding="utf-8"))
    assert report["settings"]["model_call_timeout_seconds"] == 900
    assert [(row["status"], row["timeout_seconds"]) for row in report["runs"]] == [
        ("success", 180), ("success", 900), ("success", 900), ("invalid_output", 900),
    ]
    assert [(row["status"], row["timeout_seconds"]) for row in report["previous_attempts"]] == [
        ("timeout", 180), ("runtime_error", 900),
    ]
