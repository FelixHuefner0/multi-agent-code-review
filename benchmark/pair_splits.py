import argparse
import json
import random
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal, Self

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, StringConstraints, field_validator, model_validator

type _Source = Literal["HumanEvalFix", "CWEval", "SWR-Bench"]
type _Nonblank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
type _GitSha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
type _Repository = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]*[A-Za-z0-9_-][A-Za-z0-9._-]*$")]

_QUOTAS = {"HumanEvalFix": (6, 19), "CWEval": (6, 14), "SWR-Bench": (3, 7)}
_RESERVED_HUMANEVALFIX = ("humanevalfix-python-99", "humanevalfix-python-123", "humanevalfix-python-103")


class _CatalogRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class PairLocator(_CatalogRecord):
    revision: _GitSha
    path: _Nonblank
    selector: _Nonblank | None

    @field_validator("path")
    @classmethod
    def validate_path(cls, path: str) -> str:
        if "\\" in path or PureWindowsPath(path).drive or any(part in {"", ".", ".."} for part in path.split("/")):
            raise ValueError("Locator path must be a repository-relative path without dot segments")
        return path


class CatalogPair(_CatalogRecord):
    id: _Nonblank
    task_id: _Nonblank
    repository: _Repository
    faulty: PairLocator
    corrected: PairLocator
    evidence: _Nonblank
    review_mode: Literal["code_review", "static_review"]

    @model_validator(mode="after")
    def validate_distinct_locators(self) -> Self:
        if self.faulty == self.corrected:
            raise ValueError("Faulty and corrected locators must differ")
        return self


class SourceCatalog(_CatalogRecord):
    source: _Source
    repository: _Repository
    revision: _GitSha
    license: _Nonblank
    url: AnyHttpUrl
    pairs: list[CatalogPair]

    @field_validator("url")
    @classmethod
    def validate_https_url(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.scheme != "https" or url.username is not None or url.password is not None:
            raise ValueError("Catalog URL must use HTTPS without credentials")
        return url

    @model_validator(mode="after")
    def validate_catalog(self) -> Self:
        if len({pair.id for pair in self.pairs}) != len(self.pairs):
            raise ValueError(f"Duplicate pair ID in {self.source}")
        if len({pair.task_id for pair in self.pairs}) != len(self.pairs):
            raise ValueError(f"Duplicate task ID in {self.source}")
        locator_pairs = {
            (
                pair.repository.casefold(),
                frozenset((locator.revision, locator.path, locator.selector) for locator in (pair.faulty, pair.corrected)),
            )
            for pair in self.pairs
        }
        if len(locator_pairs) != len(self.pairs):
            raise ValueError(f"Duplicate locator pair in {self.source}")
        expected_mode = "static_review" if self.source == "CWEval" else "code_review"
        if any(pair.review_mode != expected_mode for pair in self.pairs):
            raise ValueError(f"{self.source} pairs must use {expected_mode}")
        return self


def load_catalog(path: str | Path) -> SourceCatalog:
    return SourceCatalog.model_validate_json(Path(path).read_bytes())


def build_pair_splits(catalogs: Sequence[SourceCatalog], *, seed: int = 42) -> dict:
    by_source = {catalog.source: catalog for catalog in catalogs}
    if len(catalogs) != len(_QUOTAS) or by_source.keys() != _QUOTAS.keys():
        raise ValueError("Provide exactly one catalog each for HumanEvalFix, CWEval and SWR-Bench")

    all_ids = [pair.id for catalog in catalogs for pair in catalog.pairs]
    if len(set(all_ids)) != len(all_ids):
        raise ValueError("Pair IDs must be unique across catalogs")

    sources, development, test = {}, [], []
    for source, (development_count, test_count) in _QUOTAS.items():
        catalog = by_source[source]
        pairs = {pair.id: pair for pair in catalog.pairs}
        eligible_ids = sorted(pairs)
        reserved = _RESERVED_HUMANEVALFIX if source == "HumanEvalFix" else ()
        missing = [pair_id for pair_id in reserved if pair_id not in pairs]
        if missing:
            raise ValueError(f"Missing reserved {source} pairs: {', '.join(missing)}")
        required = development_count + test_count
        if len(eligible_ids) < required:
            raise ValueError(f"{source} has {len(eligible_ids)} eligible pairs but {required} required")

        remaining = [pair_id for pair_id in eligible_ids if pair_id not in reserved]
        drawn = random.Random(seed).sample(remaining, required - len(reserved))
        development_slots = development_count - len(reserved)
        development.extend(
            {"source": source, **pairs[pair_id].model_dump(mode="json")}
            for pair_id in (*reserved, *drawn[:development_slots])
        )
        test.extend(
            {"source": source, **pairs[pair_id].model_dump(mode="json")} for pair_id in drawn[development_slots:]
        )
        sources[source] = {
            "repository": catalog.repository,
            "revision": catalog.revision,
            "license": catalog.license,
            "url": str(catalog.url),
            "eligible_pair_ids": eligible_ids,
            "reserved_development_ids": list(reserved),
            "development_pairs": development_count,
            "test_pairs": test_count,
        }

    return {"seed": seed, "sources": sources, "development": development, "test": test}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Draw reproducible benchmark pair splits from local catalogs.")
    parser.add_argument("--catalog", action="append", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args(argv)
    try:
        output = options.output.resolve()
        if output in {path.resolve() for path in options.catalog} or (
            output.exists() and any(path.exists() and output.samefile(path) for path in options.catalog)
        ):
            parser.error("--output must be separate from the input catalogs")
        manifest = build_pair_splits([load_catalog(path) for path in options.catalog], seed=options.seed)
        output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    except (OSError, ValueError) as error:
        parser.error(str(error))

    print(f"Wrote {2 * len(manifest['development'])} development and {2 * len(manifest['test'])} test versions.")


if __name__ == "__main__":
    main()
