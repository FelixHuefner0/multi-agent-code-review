"""Load static-only function excerpts from the pinned CWEval holdout split.

Each pair contains the selected upstream functions with their needed imports.
Variant-specific function names and upstream solution labels are removed.
The upstream Apache license is bundled in data/cweval-LICENSE.txt.
"""

from pathlib import Path

from .cases import CasePair, load_case_pairs

_DATA = Path(__file__).with_name("data")


def load_cweval_holdout() -> list[CasePair]:
    return load_case_pairs(_DATA / "public-cweval-holdout.json")
