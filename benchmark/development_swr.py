"""SWR-Bench development excerpts from the pinned revisions in the split manifest.

The Matplotlib excerpt isolates Artist.pick in a class with unrelated methods
omitted. The xarray excerpt retains only the time-unit parser and its re import.
The bundled swr-matplotlib-LICENSE.txt and swr-xarray-LICENSE.txt cover the excerpts.
"""

from pathlib import Path

from .cases import CasePair, load_case_pairs

_DATA = Path(__file__).parent / "data"

_ARTIST_PICK_CHECK = """\
import runpy
from types import SimpleNamespace

artist = runpy.run_path(
    'lib/matplotlib/artist.py', init_globals={'six': SimpleNamespace(callable=callable)},
)['Artist']()
active_axes, other_axes = object(), object()
visited = []
artist.pickable = lambda: False
artist.get_children = lambda: [
    SimpleNamespace(axes=active_axes, pick=lambda event: visited.append('active')),
    SimpleNamespace(axes=other_axes, pick=lambda event: visited.append('other')),
    SimpleNamespace(pick=lambda event: visited.append('without axes')),
]
artist.pick(SimpleNamespace(inaxes=active_axes))
active_matches = visited == ['active', 'without axes']
visited.clear()
artist.pick(SimpleNamespace(inaxes=None))
outside_matches = visited == ['active', 'other', 'without axes']
print('passed' if active_matches and outside_matches else 'failed')
"""

_TIME_UNITS_CHECK = """\
import runpy
import warnings

with warnings.catch_warnings():
    # Keep the upstream regex literal and suppress its legacy escape warning.
    warnings.filterwarnings('ignore', message='invalid escape sequence.*', category=SyntaxWarning)
    parse = runpy.run_path('xray/conventions.py')['_unpack_netcdf_time_units']
ordinary = parse('hours since 2014-01-02 00:00:00')
padded = parse('   hours since 2014-01-02 00:00:00   ')
print('passed' if ordinary == padded == ('hours', '2014-01-02 00:00:00') else 'failed')
"""

SWR_CHECKS = {
    "swr-matplotlib__matplotlib-2756": (
        "artist-pick-axes",
        "Pick children associated with the event axes or with no axes",
        _ARTIST_PICK_CHECK,
    ),
    "swr-pydata__xarray-310": (
        "time-unit-whitespace",
        "Parse padded CF time units into trimmed unit and date strings",
        _TIME_UNITS_CHECK,
    ),
}


def load_swr_pairs() -> list[CasePair]:
    matplotlib, xarray = load_case_pairs(_DATA / "public-swr-development.json")
    astropy = next(
        pair for pair in load_case_pairs(_DATA / "public-pair-pilot.json") if pair.id == "swr-astropy__astropy-5868"
    )
    return [matplotlib, astropy, xarray]
