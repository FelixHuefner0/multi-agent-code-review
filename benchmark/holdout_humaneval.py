from pathlib import Path

from .cases import CasePair, load_case_pairs

_DATA = Path(__file__).with_name("data")


def load_humaneval_holdout() -> list[CasePair]:
    return load_case_pairs(_DATA / "humanevalfix-python-test.json")


def _function_check(test_id: str, property_checked: str, function: str, assertion: str) -> tuple[str, str, str]:
    return test_id, property_checked, (
        f"from {function} import {function}\n\n"
        f'print("passed" if {assertion} else "failed")\n'
    )


_ROMAN_NUMERAL_CHECK = """\
import sys

from int_to_mini_roman import int_to_mini_roman


class StepLimitReached(Exception):
    pass


steps_left = 100


def trace_step(frame, event, arg):
    global steps_left
    if frame.f_code is int_to_mini_roman.__code__ and event == "line":
        steps_left -= 1
        if steps_left == 0:
            raise StepLimitReached
    return trace_step


try:
    sys.settrace(trace_step)
    passed = int_to_mini_roman(19) == "xix"
except StepLimitReached:
    passed = False
finally:
    sys.settrace(None)
print("passed" if passed else "failed")
"""


HUMANEVAL_HOLDOUT_CHECKS: dict[str, tuple[str, str, str]] = {
    "humanevalfix-python-156": (
        "roman-numeral-loop",
        "Return lowercase Roman numeral xix for 19 within 100 function line events",
        _ROMAN_NUMERAL_CHECK,
    ),
    "humanevalfix-python-151": _function_check(
        "odd-square-sum", "Include the square of 5 and exclude the square of 4",
        "double_the_difference", "double_the_difference([5, 4]) == 25",
    ),
    "humanevalfix-python-131": _function_check(
        "odd-digit-product", "Multiply each qualifying digit in 235 once",
        "digits", "digits(235) == 15",
    ),
    "humanevalfix-python-122": _function_check(
        "prefix-sum", "Sum qualifying elements only within the given prefix",
        "add_elements", "add_elements([111, 21, 3, 4000, 5, 6], 4) == 24",
    ),
    "humanevalfix-python-79": _function_check(
        "binary-format", "Return the binary digits with db at both ends",
        "decimal_to_binary", "decimal_to_binary(15) == 'db1111db'",
    ),
    "humanevalfix-python-119": _function_check(
        "parentheses-result-format", "Return exactly Yes or No with the specified capitalization",
        "match_parens", "match_parens(['()(', ')']) == 'Yes' and match_parens([')', ')']) == 'No'",
    ),
    "humanevalfix-python-9": _function_check(
        "prefix-maximum", "At each position consider only the integers seen so far",
        "rolling_max", "rolling_max([3, 2, 100, 3]) == [3, 3, 100, 100]",
    ),
    "humanevalfix-python-50": _function_check(
        "alphabet-shift", "Reverse the five-letter shift across the end of the lowercase alphabet",
        "decode_shift", "decode_shift('fedy') == 'azyt'",
    ),
    "humanevalfix-python-106": _function_check(
        "even-factorials", "Return factorials at even indices and sums at odd indices",
        "f", "f(5) == [1, 2, 6, 24, 15]",
    ),
    "humanevalfix-python-105": _function_check(
        "descending-digit-names", "List valid digit names in descending numeric order",
        "by_length", "by_length([9, 4, 8]) == ['Nine', 'Eight', 'Four']",
    ),
    "humanevalfix-python-12": _function_check(
        "longest-first", "Return the first longest string when two lengths are tied",
        "longest", "longest(['a', 'bbb', 'ccc']) == 'bbb'",
    ),
    "humanevalfix-python-15": _function_check(
        "inclusive-sequence", "Include the final number in the space-delimited sequence",
        "string_sequence", "string_sequence(3) == '0 1 2 3'",
    ),
    "humanevalfix-python-153": _function_check(
        "extension-format", "Separate the class from the strongest extension with a dot",
        "Strongest_Extension", "Strongest_Extension('Example', ['AA', 'Be', 'CC']) == 'Example.AA'",
    ),
    "humanevalfix-python-7": _function_check(
        "substring-membership", "Retain each input string that contains the requested substring",
        "filter_by_substring", "filter_by_substring(['grunt', 'trumpet', 'prune'], 'run') == ['grunt', 'prune']",
    ),
    "humanevalfix-python-97": _function_check(
        "unit-digit-product", "Multiply the unit digits of 148 and 412 without multiplying the full numbers",
        "multiply", "multiply(148, 412) == 16",
    ),
    "humanevalfix-python-145": _function_check(
        "signed-digit-sort", "Sort negative inputs by their signed digit sums",
        "order_by_points", "order_by_points([-2, -19]) == [-2, -19]",
    ),
    "humanevalfix-python-91": _function_check(
        "sentence-initial-i", "Count sentences starting with the word I",
        "is_bored", "is_bored('I feel good today. I will be productive. This is fine.') == 2",
    ),
    "humanevalfix-python-5": _function_check(
        "delimiter-insertion", "Keep all input elements when inserting delimiters between neighbors",
        "intersperse", "intersperse([1, 2, 3], 4) == [1, 4, 2, 4, 3]",
    ),
    "humanevalfix-python-150": _function_check(
        "prime-selection", "Return the first candidate for a prime and the second for a composite",
        "x_or_y", "x_or_y(7, 34, 12) == 34 and x_or_y(15, 8, 5) == 5",
    ),
}
