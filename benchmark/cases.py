from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints, TypeAdapter, model_validator

from code_review.schemas import Category, ReviewRequest


class ReferenceFinding(BaseModel):
    file: str = Field(min_length=1)
    category: Category
    description: str = Field(min_length=1)
    match_terms: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] = Field(
        default_factory=list
    )
    line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_line_range(self) -> Self:
        if self.end_line is not None and (self.line is None or self.end_line < self.line):
            raise ValueError("end_line requires a line and must be at or after it")
        return self


class CaseVersion(BaseModel):
    request: ReviewRequest
    expected_findings: list[ReferenceFinding]

    @model_validator(mode="after")
    def validate_reference_locations(self) -> Self:
        files = {}
        for file in self.request.files:
            if file.path in files:
                raise ValueError(f"Duplicate source file path: {file.path!r}")
            files[file.path] = file.content
        for finding in self.expected_findings:
            if finding.file not in files:
                raise ValueError(f"Unknown reference file: {finding.file!r}")
            last_line = finding.end_line or finding.line
            if last_line is not None and last_line > len(files[finding.file].splitlines()):
                raise ValueError(f"Reference line {last_line} exceeds the length of {finding.file!r}")
        return self


class CasePair(BaseModel):
    id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    faulty: CaseVersion
    corrected: CaseVersion

    @model_validator(mode="after")
    def validate_pair(self) -> Self:
        if not self.faulty.expected_findings:
            raise ValueError("The faulty version must have a reference finding")
        faulty_files = {file.path: file.content for file in self.faulty.request.files}
        corrected_files = {file.path: file.content for file in self.corrected.request.files}
        if faulty_files == corrected_files:
            raise ValueError("The faulty and corrected source files must differ")
        return self


_CASE_PAIRS = TypeAdapter(list[CasePair])


def load_case_pairs(path: str | Path) -> list[CasePair]:
    pairs = _CASE_PAIRS.validate_json(Path(path).read_bytes())
    pair_ids = set()
    for pair in pairs:
        if pair.id in pair_ids:
            raise ValueError(f"Duplicate pair ID: {pair.id!r}")
        pair_ids.add(pair.id)
    return pairs
