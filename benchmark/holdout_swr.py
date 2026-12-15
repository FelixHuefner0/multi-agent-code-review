"""SWR-Bench holdout excerpts and isolated checks for the pinned split.

Class excerpts retain the relevant methods. The scatter coordinate, plot-data
and matrix fact excerpts isolate the changed blocks from a larger module.
See the bundled swr-*-LICENSE notices for their projects and revisions.
"""

from pathlib import Path

from .cases import CasePair, load_case_pairs

_DATA = Path(__file__).parent / "data"

_CONCAT = """\
import runpy
from types import SimpleNamespace


def dataset_concat(datasets, dimension, indexers, *, concat_over):
    return {'temperature': concat_over}


xray = SimpleNamespace(Dataset=SimpleNamespace(concat=dataset_concat))
array_type = runpy.run_path('xray/data_array.py', init_globals={'basestring': str, 'xray': xray})['DataArray']
arrays = [SimpleNamespace(name='temperature', dataset=object()) for _ in range(2)]
default = array_type.concat(arrays)
one_other = array_type.concat(arrays, concat_over='humidity')
many_others = array_type.concat(arrays, concat_over=['humidity'])
ok = default == {'temperature'} and one_other == many_others == {'temperature', 'humidity'}
print('passed' if ok else 'failed')
"""

_EVOLUTE = """\
import math
import runpy
from fractions import Fraction
from types import SimpleNamespace


ellipse_type = runpy.run_path('sympy/geometry/ellipse.py', init_globals={
    'Rational': Fraction, '_symbol': lambda value: value,
})['Ellipse']
origin, translated = ellipse_type(), ellipse_type()
origin.center = SimpleNamespace(x=0, y=0)
translated.center = SimpleNamespace(x=4, y=2)
origin.hradius = translated.hradius = 3
origin.vradius = translated.vradius = 2
ok = math.isclose(origin.evolute(1, 2), translated.evolute(5, 4), rel_tol=1e-12)
print('passed' if ok else 'failed')
"""

_TOOLBAR = """\
import runpy
from types import SimpleNamespace


class Button:
    def __init__(self, checked):
        self.checked = checked

    def select(self):
        self.checked = True

    def deselect(self):
        self.checked = False


modes = SimpleNamespace(ZOOM='zoom', PAN='pan')
toolbar_type = runpy.run_path('lib/matplotlib/backends/_backend_tk.py', init_globals={
    '_Mode': modes,
})['NavigationToolbar2Tk']
toolbar = toolbar_type()
toolbar._buttons = {'Zoom': Button(False), 'Pan': Button(True)}
toolbar.mode = modes.ZOOM
toolbar._update_buttons_checked()
ok = toolbar._buttons['Zoom'].checked and not toolbar._buttons['Pan'].checked
print('passed' if ok else 'failed')
"""

_SPLIT_COUNT = """\
import runpy
import warnings


class BaseKFold:
    def __init__(self, n_splits, shuffle, random_state):
        self.n_splits = n_splits


with warnings.catch_warnings(record=True) as seen:
    warnings.simplefilter('always', FutureWarning)
    warnings.filterwarnings('ignore', category=SyntaxWarning, message='"is" with a literal.*')
    splitters = runpy.run_path('sklearn/model_selection/_split.py', init_globals={
        '_BaseKFold': BaseKFold, 'NSPLIT_WARNING': 'legacy split count', 'warnings': warnings,
    })
    sentinel = ''.join(('wa', 'rn'))
    values = [splitters[name](sentinel).n_splits for name in (
        'KFold', 'GroupKFold', 'StratifiedKFold', 'TimeSeriesSplit',
    )]
ok = values == [3, 3, 3, 3] and sum(item.category is FutureWarning for item in seen) == 4
print('passed' if ok else 'failed')
"""

_Z_COORDINATE = """\
import runpy
from types import SimpleNamespace


class Vector:
    def __init__(self, values):
        self.values = values if isinstance(values, list) else [values]
        self.size = len(self.values)

    def __getitem__(self, key):
        return self.values[key]


np = SimpleNamespace(ma=SimpleNamespace(ravel=Vector), array=Vector,
                     tile=lambda value, count: Vector([value] * count))
coordinates = runpy.run_path('lib/mpl_toolkits/mplot3d/axes3d.py', init_globals={'np': np})['_scatter_coordinates']
_, _, heights = coordinates([1, 2, 3], [4, 5, 6], 7)
print('passed' if heights.values == [7, 7, 7] else 'failed')
"""

_LINE_GAPS = """\
import runpy
from types import SimpleNamespace


class Samples:
    def __init__(self, values):
        self.values = values

    def load(self):
        return self

    def notnull(self):
        return [value is not None for value in self.values]

    def where(self, mask, *, drop):
        assert drop
        return Samples([value for value, keep in zip(self.values, mask) if keep])


prepare = runpy.run_path('xarray/plot/dataarray_plot.py', init_globals={
    '_MARKERSIZE_RANGE': (1, 4), '_LINEWIDTH_RANGE': (2, 8),
})['_prepare_plot_data']
samples = Samples([3, None, 5])
line = prepare(samples, SimpleNamespace(__name__='line'), {}, 2, 4)[0]
scatter = prepare(samples, SimpleNamespace(__name__='scatter'), {}, 2, 4)[0]
print('passed' if line.values == [3, None, 5] and scatter.values == [3, 5] else 'failed')
"""

_TRIANGULAR = """\
import itertools
import runpy
from types import SimpleNamespace


class Predicate:
    def __init__(self, value):
        self.value = value

    def __bool__(self):
        return self.value

    def __or__(self, other):
        return bool(self) or bool(other)

    def __and__(self, other):
        return bool(self) and bool(other)


accepted = []
for upper, lower, diagonal, symmetric, triangular in itertools.product((False, True), repeat=5):
    values = dict(upper_triangular=upper, lower_triangular=lower, diagonal=diagonal,
                  symmetric=symmetric, triangular=triangular, unit_triangular=True)
    q = SimpleNamespace(**{key: Predicate(value) for key, value in values.items()})
    namespace = runpy.run_path('sympy/assumptions/ask.py', init_globals={
        'Q': q, 'And': lambda *clauses: all(clauses), 'Implies': lambda p, q: not p or bool(q),
    })
    if namespace['known_facts']:
        accepted.append(triangular)
print('passed' if accepted and all(accepted) else 'failed')
"""

SWR_HOLDOUT_CHECKS = {
    "swr-pydata__xarray-177": (
        "array-concat-options",
        "Include the array variable in the options forwarded to a stub dataset concatenator",
        _CONCAT,
    ),
    "swr-sympy__sympy-7614": (
        "evolute-translation",
        "Preserve the evolute value under a common translation in a numeric evaluation of the formula",
        _EVOLUTE,
    ),
    "swr-matplotlib__matplotlib-18395": (
        "toolbar-checkbuttons",
        "Select the active mode and deselect the inactive mode using stub toolbar buttons",
        _TOOLBAR,
    ),
    "swr-scikit-learn__scikit-learn-12155": (
        "split-count-sentinel",
        "Forward the default split count to a stub base splitter when an equal warning sentinel is supplied",
        _SPLIT_COUNT,
    ),
    "swr-matplotlib__matplotlib-1294": (
        "scatter-z-broadcasting",
        "Repeat a scalar z coordinate unchanged for each scatter point using a stub vector API",
        _Z_COORDINATE,
    ),
    "swr-pydata__xarray-8535": (
        "line-null-gaps",
        "Preserve a gap in line data and filter the same gap from scatter data using stub samples",
        _LINE_GAPS,
    ),
    "swr-sympy__sympy-1688": (
        "unit-triangular-implication",
        "Check whether the matrix fact excerpt implies triangular using a Boolean evaluator",
        _TRIANGULAR,
    ),
}


def load_swr_holdout() -> list[CasePair]:
    return load_case_pairs(_DATA / "public-swr-holdout.json")
