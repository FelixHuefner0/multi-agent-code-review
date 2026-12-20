"""Fit the prepared functional probes to individual workflow findings."""

import re

from .cases import CasePair
from .holdout_humaneval import HUMANEVAL_HOLDOUT_CHECKS
from .holdout_swr import SWR_HOLDOUT_CHECKS
from .run_comparison import _as_validator_test
from .run_workflow_benchmark import _CheckScope

# These are check scopes, separate from the reference findings used for scoring.
_HUMANEVAL_SCOPES = {
    156: ("int_to_mini_roman.py", range(8, 15), r"loop.{0,70}(?:div|terminat|infinite)|(?:div|infinite).{0,70}loop"),
    151: ("double_the_difference.py", range(2, 3), r"even (?:number|integer|element)|does not (?:check|filter).{0,60}odd"),
    131: ("digits.py", range(5, 9), r"product.{0,40}product|squar\w*.{0,30}(?:product|accumulat)"),
    122: ("add_elements.py", range(2, 3), r"whole array|entire (?:array|list)|ignores? (?:the parameter )?k|first k|arr\[:k\]"),
    79: ("decimal_to_binary.py", range(2, 3), r"suffix|end(?:ing|s) with|trailing.{0,20}(?:d|db)\b"),
    119: ("match_parens.py", range(14, 16), r"capitaliz|lowercase|yes.{0,15}no"),
    9: ("rolling_max.py", range(8, 14), r"max\s*\(\s*numbers\s*\)|(?:global|whole|entire).{0,25}max|future (?:values|elements)"),
    50: ("decode_shift.py", range(8, 10), r"ord\s*\(\s*ch\s*\).{0,60}ord\s*\(\s*ch\s*\)|offset|base character"),
    106: ("f.py", range(5, 8), r"x\s*\*=\s*i\b|(?:i|same (?:number|value)).{0,25}instead of.{0,15}j\b|power.{0,40}factorial"),
    105: ("by_length.py", range(12, 16), r"ascending|smallest to largest|lowest to highest|missing.{0,25}revers"),
    12: ("longest.py", range(8, 12), r"len\s*\(\s*s\s*\)\s*>\s*maxlen|(?:greater|longer) than.{0,35}(?:maximum|maxlen)"),
    15: ("string_sequence.py", range(2, 3), r"range\s*\(\s*n\s*\).{0,90}(?:exclud|omit|n\s*-\s*1)|off.by.one|includes? n\b"),
    153: ("Strongest_Extension.py", range(9, 12), r"separator|missing.{0,30}(?:dot|period)|(?:dot|period).{0,30}between"),
    7: ("filter_by_substring.py", range(4, 6), r"x in substring|(?:revers|swapp).{0,25}(?:contain|membership|operands)"),
    97: ("multiply.py", range(2, 3), r"\*\s*a\s*\*\s*b|(?:full|original|entire|whole) (?:values?|integers?|operands?)"),
    145: ("order_by_points.py", range(3, 7), r"-1\s*\+\s*n|negative.{0,35}(?:subtract|sign|multipl)|neg.{0,20}(?:sign|wrong)"),
    91: ("is_bored.py", range(3, 5), r"leading space|starts? with.{0,12}i\b|sentence\[0:2\]"),
    5: ("intersperse.py", range(4, 15), r"(?:last|final).{0,18}(?:element|item|value)|(?:drops|omits|skips).{0,18}(?:element|item|value)"),
    150: ("x_or_y.py", range(4, 7), r"n\s*%\s*i\s*-\s*1|n\s*%\s*i\s*==\s*1|remainder (?:of |is |equals )?(?:1|one)\b"),
}
_SWR_SCOPES = {
    "swr-pydata__xarray-177": (
        "xray/data_array.py", range(13, 17), r"concat_over|(?:option|set).{0,35}(?:variable|name)",
    ),
    "swr-sympy__sympy-7614": (
        "sympy/geometry/ellipse.py", range(4, 9), r"translat|(?:ellipse|coordinate).{0,30}cent(?:er|re)",
    ),
    "swr-matplotlib__matplotlib-18395": (
        "lib/matplotlib/backends/_backend_tk.py", range(6, 12), r"deselect|toolbar.{0,35}(?:mode|active)|active.{0,25}button",
    ),
    "swr-scikit-learn__scikit-learn-12155": (
        "sklearn/model_selection/_split.py", range(3, 7), r"\bis\b.{0,18}warn|identity.{0,30}(?:value|compar)|sentinel",
    ),
    "swr-matplotlib__matplotlib-1294": (
        "lib/mpl_toolkits/mplot3d/axes3d.py", range(7, 12), r"scalar|repeat|broadcast|zs\[0\].{0,25}xs.size",
    ),
    "swr-pydata__xarray-8535": (
        "xarray/plot/dataarray_plot.py", range(11, 16), r"drop\s*=\s*True|drop.{0,25}(?:nan|points|gap)|gap|scatter",
    ),
    "swr-sympy__sympy-1688": (
        "sympy/assumptions/ask.py", range(4, 7), r"triangular|implies|implication",
    ),
}


def build_functional_checks(pairs: list[CasePair]) -> dict[str, tuple[str, str, _CheckScope]]:
    probes = HUMANEVAL_HOLDOUT_CHECKS | SWR_HOLDOUT_CHECKS
    by_id = {f"humanevalfix-python-{task}": scope for task, scope in _HUMANEVAL_SCOPES.items()} | _SWR_SCOPES
    if probes.keys() != by_id.keys():
        raise ValueError("Functional probes and scopes cover different holdout pairs.")
    checks = {}
    for pair in pairs:
        if pair.id not in probes:
            continue
        _, description, probe = probes[pair.id]
        file, lines, claim = by_id[pair.id]
        scope = _CheckScope(file, lines, re.compile(claim))
        check = description, _as_validator_test(probe), scope
        for case in (pair.faulty, pair.corrected):
            target = next(item for item in case.request.files if item.path == file)
            if len(target.content.splitlines()) < lines.start:
                raise ValueError(f"Check scope outside {file} for {pair.id}.")
            checks[case.request.model_dump_json()] = check
    return checks
