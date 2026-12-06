import json
from collections import Counter
from pathlib import Path
from random import Random

import pytest
from pydantic import ValidationError

from benchmark.pair_splits import build_pair_splits, load_catalog, main

SOURCES = ("HumanEvalFix", "CWEval", "SWR-Bench")
RESERVED = ("humanevalfix-python-99", "humanevalfix-python-123", "humanevalfix-python-103")
REVISION = "ab" * 20


def _pair(source: str, pair_id: str) -> dict:
    same_revision = source == "HumanEvalFix"
    task_id = f"Python/{pair_id.rsplit('-', 1)[1]}" if same_revision else f"original/{pair_id}"
    locator_path = "cases/example.jsonl" if same_revision else f"cases/{pair_id}.py"
    return {
        "id": pair_id,
        "task_id": task_id,
        "repository": "upstream/project",
        "faulty": {
            "revision": REVISION,
            "path": locator_path,
            "selector": f"task:{task_id}:buggy_solution" if same_revision else None,
        },
        "corrected": {
            "revision": REVISION if same_revision else "cd" * 20,
            "path": locator_path,
            "selector": f"task:{task_id}:canonical_solution" if same_revision else None,
        },
        "evidence": "Both revisions identify the paired benchmark example.",
        "review_mode": "static_review" if source == "CWEval" else "code_review",
    }


def _catalog(source: str) -> dict:
    prefix, size = {
        "HumanEvalFix": ("humanevalfix-python", 31),
        "CWEval": ("cweval", 24),
        "SWR-Bench": ("swr-bench", 13),
    }[source]
    ids = [f"{prefix}-{index}" for index in range(size)]
    if source == "HumanEvalFix":
        ids.extend(RESERVED)
    return {
        "source": source,
        "repository": "fixture/metadata",
        "revision": REVISION,
        "license": "MIT",
        "url": f"https://github.com/fixture/metadata/tree/{REVISION}",
        "pairs": [_pair(source, pair_id) for pair_id in ids],
    }


def _write_catalog(tmp_path, payload, name=None):
    path = tmp_path / f"{name or payload['source']}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def catalogs(tmp_path):
    return [load_catalog(_write_catalog(tmp_path, _catalog(source))) for source in SOURCES]


def test_builds_paired_disjoint_development_and_test_splits(catalogs):
    manifest = build_pair_splits(catalogs)

    development, test = manifest["development"], manifest["test"]
    assert 2 * len(development) == 30
    assert 2 * len(test) == 80
    assert Counter(pair["source"] for pair in development) == {"HumanEvalFix": 6, "CWEval": 6, "SWR-Bench": 3}
    assert Counter(pair["source"] for pair in test) == {"HumanEvalFix": 19, "CWEval": 14, "SWR-Bench": 7}
    assert {pair["id"] for pair in development}.isdisjoint(pair["id"] for pair in test)
    assert {(pair["source"], pair["task_id"]) for pair in development}.isdisjoint(
        (pair["source"], pair["task_id"]) for pair in test
    )
    assert tuple(pair["id"] for pair in development[:3]) == RESERVED
    for pair in development + test:
        assert pair["review_mode"] == ("static_review" if pair["source"] == "CWEval" else "code_review")
        assert pair["faulty"] != pair["corrected"]
    assert manifest["seed"] == 42
    for catalog in catalogs:
        details = manifest["sources"][catalog.source]
        assert details["eligible_pair_ids"] == sorted(pair.id for pair in catalog.pairs)
        assert details["revision"] == catalog.revision
        assert details["license"] == catalog.license
        assert details["url"] == str(catalog.url)
    assert manifest["sources"]["HumanEvalFix"]["reserved_development_ids"] == list(RESERVED)


def test_same_seed_is_independent_of_catalog_and_candidate_order(catalogs):
    baseline = build_pair_splits(catalogs, seed=111)
    reordered = [
        catalog.model_copy(update={"pairs": list(reversed(catalog.pairs))})
        for catalog in reversed(catalogs)
    ]

    assert build_pair_splits(reordered, seed=111) == baseline
    other_seed = build_pair_splits(catalogs, seed=333)
    assert other_seed["test"] != baseline["test"]
    assert tuple(pair["id"] for pair in other_seed["development"][:3]) == RESERVED


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"source": "other"}, "source"),
        ({"repository": "upstream"}, "repository"),
        ({"revision": "main"}, "revision"),
        ({"license": "   "}, "license"),
        ({"url": "http://example.test/unpinned"}, "HTTPS"),
    ],
)
def test_rejects_invalid_source_metadata(tmp_path, updates, message):
    payload = _catalog("CWEval")
    payload.update(updates)

    with pytest.raises(ValidationError, match=message):
        load_catalog(_write_catalog(tmp_path, payload))


@pytest.mark.parametrize("field", ["id", "task_id"])
def test_rejects_duplicate_pair_or_task_ids(tmp_path, field):
    payload = _catalog("CWEval")
    payload["pairs"][1][field] = payload["pairs"][0][field]

    with pytest.raises(ValidationError, match="Duplicate"):
        load_catalog(_write_catalog(tmp_path, payload))


@pytest.mark.parametrize("reversed_alias", [False, True])
def test_rejects_duplicate_locator_pairs_despite_distinct_ids(tmp_path, reversed_alias):
    payload = _catalog("CWEval")
    first, alias, *_ = payload["pairs"]
    alias["repository"] = first["repository"].upper()
    if reversed_alias:
        alias["faulty"], alias["corrected"] = first["corrected"], first["faulty"]
    else:
        alias["faulty"], alias["corrected"] = first["faulty"], first["corrected"]

    with pytest.raises(ValidationError, match="Duplicate locator pair"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_rejects_code_review_for_cweval(tmp_path):
    payload = _catalog("CWEval")
    payload["pairs"][0]["review_mode"] = "code_review"

    with pytest.raises(ValidationError, match="static_review"):
        load_catalog(_write_catalog(tmp_path, payload))


@pytest.mark.parametrize("path", ["/absolute.py", "cases/../escaped.py", r"C:\absolute.py"])
def test_rejects_non_repo_relative_locators(tmp_path, path):
    payload = _catalog("SWR-Bench")
    payload["pairs"][0]["faulty"]["path"] = path

    with pytest.raises(ValidationError, match="relative path"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_rejects_identical_locators(tmp_path):
    payload = _catalog("SWR-Bench")
    payload["pairs"][0]["corrected"] = payload["pairs"][0]["faulty"]

    with pytest.raises(ValidationError, match="locators must differ"):
        load_catalog(_write_catalog(tmp_path, payload))


def test_reports_insufficient_eligibility_and_missing_reserved_ids(catalogs):
    human, cweval, swr = catalogs
    short_cweval = cweval.model_copy(update={"pairs": cweval.pairs[:19]})
    with pytest.raises(ValueError, match="CWEval.*19 eligible pairs.*20 required"):
        build_pair_splits([human, short_cweval, swr])

    no_reserved = human.model_copy(update={"pairs": [pair for pair in human.pairs if pair.id != RESERVED[0]]})
    with pytest.raises(ValueError, match="Missing reserved.*humanevalfix-python-99"):
        build_pair_splits([no_reserved, cweval, swr])


def test_rejects_repeated_catalogs_and_cross_source_pair_ids(catalogs):
    human, cweval, swr = catalogs
    with pytest.raises(ValueError, match="exactly one catalog"):
        build_pair_splits([human, cweval, cweval])

    overlapping_pair = cweval.pairs[0].model_copy(update={"id": human.pairs[0].id})
    overlapping_catalog = cweval.model_copy(update={"pairs": [overlapping_pair, *cweval.pairs[1:]]})
    with pytest.raises(ValueError, match="unique across catalogs"):
        build_pair_splits([human, overlapping_catalog, swr])


def test_cli_writes_local_plan_with_selected_seed(tmp_path, capsys):
    paths = [_write_catalog(tmp_path, _catalog(source)) for source in SOURCES]
    output = tmp_path / "splits.json"

    main([
        "--catalog", str(paths[2]), "--catalog", str(paths[0]), "--catalog", str(paths[1]),
        "--output", str(output), "--seed", "71",
    ])

    manifest = json.loads(output.read_text(encoding="utf-8"))
    assert manifest["seed"] == 71
    assert "30 development" in capsys.readouterr().out

def test_cli_refuses_to_overwrite_an_input_catalog(tmp_path):
    paths = [_write_catalog(tmp_path, _catalog(source)) for source in SOURCES]
    original = paths[0].read_bytes()

    with pytest.raises(SystemExit) as failure:
        main([
            "--catalog", str(paths[0]), "--catalog", str(paths[1]), "--catalog", str(paths[2]),
            "--output", str(paths[0]),
        ])

    assert failure.value.code == 2
    assert paths[0].read_bytes() == original


def test_checked_in_split_replays_the_draw_for_every_source():
    path = Path(__file__).resolve().parents[1] / "benchmark" / "data" / "public-pair-splits.json"
    manifest = json.loads(path.read_bytes())
    development, test = manifest["development"], manifest["test"]
    assert manifest["seed"] == 42
    assert len(development) == 15 and len(test) == 40
    assert len({(pair["source"], pair["task_id"]) for pair in development + test}) == 55

    for source, metadata in manifest["sources"].items():
        reserved = metadata["reserved_development_ids"]
        eligible = sorted(set(metadata["eligible_pair_ids"]) - set(reserved))
        development_slots = metadata["development_pairs"] - len(reserved)
        drawn = Random(42).sample(eligible, development_slots + metadata["test_pairs"])
        assert [pair["id"] for pair in development if pair["source"] == source] == (
            reserved + drawn[:development_slots]
        )
        assert [pair["id"] for pair in test if pair["source"] == source] == drawn[development_slots:]
