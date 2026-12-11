import json
from collections import Counter

import pytest

from benchmark import run_development_comparison as development
from benchmark.cases import load_case_pairs
from benchmark.pilot import PILOT_MANIFEST


def test_development_inputs_cover_the_fixed_split_without_changing_pilot_cases():
    pairs = development.load_development_pairs()
    split = json.loads(development.SPLIT.read_bytes())["development"]
    assert [pair.id for pair in pairs] == [entry["id"] for entry in split]
    assert Counter(pair.source for pair in pairs) == {"HumanEvalFix": 6, "CWEval": 6, "SWR-Bench": 3}
    assert all(pair.faulty.request.description == pair.corrected.request.description for pair in pairs)
    by_id = {pair.id: pair for pair in pairs}
    assert all(by_id[pair.id] == pair for pair in load_case_pairs(PILOT_MANIFEST))


@pytest.mark.asyncio
async def test_all_profiles_share_exactly_the_same_cases_and_evidence(monkeypatch, tmp_path):
    pairs = development.load_development_pairs()
    evidence = {pair.id: {"eligible": False} for pair in pairs}
    profiles = set()

    async def compare(shared_pairs, shared_evidence, model, *, concurrency):
        assert shared_pairs is pairs
        assert shared_evidence is evidence
        assert concurrency == development.CONCURRENCY_PER_MODEL
        profiles.add((model.model, model.reasoning_effort))
        return {"runs": [{"status": "success"}]}

    monkeypatch.setattr(development, "compare_evidence", compare)

    assert await development.run_development(pairs, evidence, {}, tmp_path)
    assert profiles == {("gpt-6.1-terra", "medium"), ("gpt-5.6-luna", "low"), ("gpt-6-luna", "low")}
    assert len(list(tmp_path.glob("*.json"))) == 3
