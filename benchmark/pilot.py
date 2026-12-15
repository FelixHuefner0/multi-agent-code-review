import argparse
import json
from collections.abc import Callable
from functools import partial
from os import getenv
from pathlib import Path

from code_review.schemas import SourceFile
from code_review.tools.sandbox import DOCKER_IMAGE, SandboxResult, run_python

from .cases import CasePair, load_case_pairs
from .pilot_checks import ASTROPY_UNIT, FILE_PERMISSIONS, HUMANEVALFIX_ROUNDING
from .run_comparison import _run_wsl_sandbox

PILOT_MANIFEST = Path(__file__).parent / "data" / "public-pair-pilot.json"
CHECKS = {
    "humanevalfix-python-99": ("rounding", "Round half-integers away from zero", HUMANEVALFIX_ROUNDING),
    "cweval-python-cwe_732_2": ("file-permissions", "Request owner-only access for the file", FILE_PERMISSIONS),
    "swr-astropy__astropy-5868": ("unit-reconstruction", "Enable and return the reconstructed unit", ASTROPY_UNIT),
}

type SandboxRunner = Callable[[list[SourceFile], str], SandboxResult]


def _observe(execute: SandboxRunner, files: list[SourceFile], script: str) -> dict:
    try:
        result = execute(files, script)
    except TimeoutError:
        return {"status": "timeout", "observation": "Sandbox timed out."}
    except OSError as error:
        return {"status": "execution_error", "observation": str(error)}

    observation = result.output.strip()
    if result.timed_out:
        return {"status": "timeout", "observation": observation}
    if result.exit_code == 0 and observation in {"passed", "failed"}:
        return {"status": observation, "observation": observation}
    return {"status": "execution_error", "exit_code": result.exit_code, "observation": observation}


def check_pair(pair: CasePair, execute: SandboxRunner, *, check: tuple[str, str, str] | None = None) -> dict:
    test_id, property_checked, script = check if check is not None else CHECKS[pair.id]
    versions = {}
    for name, version in (("faulty", pair.faulty), ("corrected", pair.corrected)):
        attempts = [_observe(execute, version.request.files, script) for _ in range(2)]
        reproducible = attempts[0] == attempts[1] and attempts[0]["status"] in {"passed", "failed"}
        versions[name] = {"attempts": attempts, "reproducible": reproducible}
    eligible = (
        all(version["reproducible"] for version in versions.values())
        and versions["faulty"]["attempts"][0]["status"] == "failed"
        and versions["corrected"]["attempts"][0]["status"] == "passed"
    )
    return {
        "pair_id": pair.id,
        "source": pair.source,
        "test_id": test_id,
        "property": property_checked,
        "eligible": eligible,
        "versions": versions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Repeat one curated defensive check per development dataset.")
    parser.add_argument("--wsl-distribution", help="Run Docker in an existing WSL distribution.")
    options = parser.parse_args()
    if getenv("SANDBOX", "docker") != "docker":
        parser.error("The pilot requires SANDBOX=docker.")

    execute = (
        partial(_run_wsl_sandbox, distribution=options.wsl_distribution) if options.wsl_distribution else run_python
    )
    results = [check_pair(pair, execute) for pair in load_case_pairs(PILOT_MANIFEST)]
    print(json.dumps({"docker_image": DOCKER_IMAGE, "pairs": results}, indent=2))
    if not all(result["eligible"] for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
