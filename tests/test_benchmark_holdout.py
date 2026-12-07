import json
from collections import Counter

import pytest

from benchmark import run_holdout, run_holdout_high
from benchmark.score_holdout import SOURCES, blind_reviews, score


def test_holdout_loads_all_fixed_pairs_and_uses_one_reasoning_setting():
    pairs = run_holdout.load_holdout_pairs()
    assert Counter(pair.source for pair in pairs) == {"HumanEvalFix": 19, "CWEval": 14, "SWR-Bench": 7}
    assert len({pair.id for pair in pairs}) == 40
    assert all(len(pair.faulty.expected_findings) == 1 for pair in pairs)
    assert run_holdout.REASONING == "low"
    assert run_holdout.PROFILES == ("gpt-5.6-luna", "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol")


@pytest.mark.asyncio
@pytest.mark.parametrize("effort", ("low", "high"))
async def test_holdout_resumes_and_retries_only_the_failed_request(tmp_path, monkeypatch, effort):
    pair = run_holdout.load_holdout_pairs()[0]
    frozen = run_holdout.FrozenInputs(pairs=[pair], test_evidence={pair.id: {"eligible": False}})
    settings = {"inputs_sha256": "test", "profiles": list(run_holdout.PROFILES), "reasoning_effort": effort}
    calls = []

    async def compare(pairs, evidence, model, *, concurrency, requested_runs=None):
        assert pairs == [pair]
        assert evidence is frozen.test_evidence
        assert model.reasoning_effort == effort
        calls.append((model.model, requested_runs))
        runs = []
        for arm in ("faulty", "corrected"):
            if requested_runs is not None and (pair.id, arm, "static") not in requested_runs:
                continue
            failed = requested_runs is None and model.model == run_holdout.PROFILES[0] and arm == "faulty"
            runs.append({
                "pair_id": pair.id, "source": pair.source, "arm": arm, "variant": "static",
                "status": "runtime_error" if failed else "success",
                "findings": None if failed else [{"id": "F1", "line": 1, "title": "Review", "explanation": "Finding"}],
            })
        return {"runs": runs}

    judgments = tmp_path / "adjudication"
    judgments.mkdir()

    def assess():
        for source, slug in SOURCES.items():
            key, blind = blind_reviews(tmp_path, frozen, settings, source)
            (judgments / f"{slug}.txt").write_text(blind, encoding="utf-8")
            decisions = {
                identifier: "F1" if record["arm"] == "faulty" else None
                for identifier, record in key.items() if record["finding_ids"]
            }
            (judgments / f"{slug}-judgments.json").write_text(json.dumps(decisions), encoding="utf-8")
        return score(tmp_path, frozen, settings, judgments)["by_dataset"]["Total"]

    monkeypatch.setattr(run_holdout, "compare_evidence", compare)
    assert not await run_holdout.run_holdout(frozen, settings, tmp_path, pair_concurrency=2)
    assert len(calls) == 4
    assert assess()["common_static_pairs"] == []
    assert not await run_holdout.run_holdout(frozen, settings, tmp_path, pair_concurrency=2)
    assert len(calls) == 4
    assert await run_holdout.run_holdout(frozen, settings, tmp_path, pair_concurrency=2, retry_errors=True)
    assert calls[-1] == (run_holdout.PROFILES[0], {(pair.id, "faulty", "static")})
    assert len(calls) == 5
    assert assess()["common_static_pairs"] == [pair.id]

    key, blind = blind_reviews(tmp_path, frozen, settings, pair.source)
    assert len(key) == 8
    assert all(profile not in blind for profile in run_holdout.PROFILES)
    assert '"variant"' not in blind and '"arm"' not in blind


def test_high_holdout_reuses_complete_low_inputs(monkeypatch, tmp_path):
    pairs = run_holdout.load_holdout_pairs()
    cweval_pairs = [pair for pair in pairs if pair.source == "CWEval"]
    base = tmp_path / "base"
    cweval = tmp_path / "cweval"
    output = tmp_path / "high"
    original = run_holdout.FrozenInputs(
        pairs=pairs,
        test_evidence={pair.id: {"eligible": pair.source != "CWEval", "origin": "base"} for pair in pairs},
    )
    supplement = run_holdout.FrozenInputs(
        pairs=cweval_pairs,
        test_evidence={pair.id: {"eligible": True, "origin": "supplement"} for pair in cweval_pairs},
    )
    low_settings = {"reasoning_effort": "low", "baseline_inputs_sha256": "base", "docker_image_id": "fixture"}

    monkeypatch.setattr(run_holdout_high, "load_frozen", lambda path: (
        original if path == base else supplement, low_settings,
    ))
    baseline_assessment = {"review_statuses": {"success": 528}}
    complete_assessment = {
        "baseline_assessment_sha256": "base-assessment", "review_statuses": {"success": 224},
        "holdout_by_dataset": {"Total": {"common_test_pairs": [pair.id for pair in pairs]}},
    }
    monkeypatch.setattr(run_holdout_high, "_verified_assessment", lambda path, _: (
        (baseline_assessment, "base-assessment") if path == base else (complete_assessment, "complete-assessment")
    ))

    frozen, settings = run_holdout_high.prepare_inputs(base, cweval, output)

    assert frozen.pairs == original.pairs
    assert frozen.test_evidence == {**original.test_evidence, **supplement.test_evidence}
    assert settings["reasoning_effort"] == "high"
    assert settings["complete_low_assessment_sha256"] == "complete-assessment"


@pytest.mark.asyncio
async def test_supplement_copies_static_reviews_and_runs_only_eligible_evidence(tmp_path, monkeypatch):
    eligible, static_only, already_tested, *_ = [
        pair for pair in run_holdout.load_holdout_pairs() if pair.source == "CWEval"
    ]
    inputs = run_holdout.FrozenInputs(
        pairs=[eligible, static_only, already_tested],
        test_evidence={
            eligible.id: {"eligible": True}, static_only.id: {"eligible": False}, already_tested.id: {"eligible": True},
        },
    )
    baseline = {
        (profile, pair.id): [
            {"pair_id": pair.id, "arm": arm, "variant": "static", "status": "success", "original": arm}
            for arm in ("faulty", "corrected")
        ]
        for profile in run_holdout.PROFILES for pair in inputs.pairs
    }
    calls = []
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    previous_checkpoints = {}
    for profile in run_holdout.PROFILES:
        path = checkpoints / f"{profile}--{already_tested.id}.json"
        runs = [
            *baseline[profile, already_tested.id],
            *[
                {"pair_id": already_tested.id, "arm": arm, "variant": "with_test_result", "status": "success"}
                for arm in ("faulty", "corrected")
            ],
        ]
        path.write_text(json.dumps({"inputs_sha256": "test", "runs": runs}), encoding="utf-8")
        previous_checkpoints[path] = path.read_bytes()

    async def compare(pairs, evidence, model, *, concurrency, requested_runs):
        assert pairs == [eligible]
        assert model.reasoning_effort == "low"
        assert requested_runs == {(eligible.id, arm, "with_test_result") for arm in ("faulty", "corrected")}
        calls.append(model.model)
        return {"runs": [
            {"pair_id": pair_id, "arm": arm, "variant": variant, "status": "success"}
            for pair_id, arm, variant in sorted(requested_runs)
        ]}

    monkeypatch.setattr(run_holdout, "compare_evidence", compare)
    assert await run_holdout.run_holdout(inputs, {"inputs_sha256": "test"}, tmp_path, 2, static_baseline=baseline)
    assert sorted(calls) == sorted(run_holdout.PROFILES)
    assert {path: path.read_bytes() for path in previous_checkpoints} == previous_checkpoints
    for (profile, pair_id), original in baseline.items():
        checkpoint = tmp_path / "checkpoints" / f"{profile}--{pair_id}.json"
        runs = json.loads(checkpoint.read_bytes())["runs"]
        assert [run for run in runs if run["variant"] == "static"] == original

    checkpoint = tmp_path / "checkpoints" / f"{run_holdout.PROFILES[0]}--{eligible.id}.json"
    changed = json.loads(checkpoint.read_bytes())
    changed["runs"][0]["status"] = "runtime_error"
    checkpoint.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="static reviews differ"):
        await run_holdout.run_holdout(
            inputs, {"inputs_sha256": "test"}, tmp_path, 2, retry_errors=True, static_baseline=baseline,
        )
    assert sorted(calls) == sorted(run_holdout.PROFILES)
