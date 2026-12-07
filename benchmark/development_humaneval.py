from pathlib import Path

from .cases import CasePair, load_case_pairs

_DATA = Path(__file__).with_name("data")


def load_humaneval_pairs() -> list[CasePair]:
    return load_case_pairs(_DATA / "humanevalfix-python-dev.json") + load_case_pairs(
        _DATA / "humanevalfix-python-dev-additional.json"
    )


_COLLATZ_CHECK = """\
import sys

from get_odd_collatz import get_odd_collatz


class StepLimitReached(Exception):
    pass


steps_left = 100


def trace_step(frame, event, arg):
    global steps_left
    if frame.f_code is get_odd_collatz.__code__ and event == "line":
        steps_left -= 1
        if steps_left == 0:
            raise StepLimitReached
    return trace_step


try:
    sys.settrace(trace_step)
    passed = get_odd_collatz(5) == [1, 5]
except StepLimitReached:
    passed = False
finally:
    sys.settrace(None)
print("passed" if passed else "failed")
"""


HUMANEVAL_CHECKS: dict[str, tuple[str, str, str]] = {
    "humanevalfix-python-123": (
        "collatz-odd-step",
        "Return the sorted odd values in the Collatz sequence for 5 within 100 function line events",
        _COLLATZ_CHECK,
    ),
    "humanevalfix-python-103": (
        "inclusive-average",
        "Compute the rounded average of all integers from 1 through 5, including both endpoints",
        '''\
from rounded_avg import rounded_avg

print("passed" if rounded_avg(1, 5) == "0b11" else "failed")
''',
    ),
    "humanevalfix-python-125": (
        "comma-separated-words",
        "Split two comma-separated words when there is no whitespace",
        '''\
from split_words import split_words

print("passed" if split_words("Hello,world!") == ["Hello", "world!"] else "failed")
''',
    ),
    "humanevalfix-python-104": (
        "odd-digit-values",
        "Return only the sorted input elements whose digits are all odd",
        '''\
from unique_digits import unique_digits

print("passed" if unique_digits([15, 33, 1422, 1]) == [1, 15, 33] else "failed")
''',
    ),
    "humanevalfix-python-163": (
        "inclusive-even-digits",
        "Include an even upper endpoint when listing even digits from 2 through 8",
        '''\
from generate_integers import generate_integers

print("passed" if generate_integers(2, 8) == [2, 4, 6, 8] else "failed")
''',
    ),
}
