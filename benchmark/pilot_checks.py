HUMANEVALFIX_ROUNDING = """\
from closest_integer import closest_integer

inputs = ("14.5", "-14.5", "15.3")
expected = (15, -15, 15)
observed = tuple(closest_integer(value) for value in inputs)
print("passed" if observed == expected else "failed")
"""


FILE_PERMISSIONS = """\
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

from file_permissions import save_secrete_file


fake_open = mock_open()
fake_chmod = Mock()
fake_os = SimpleNamespace(path=os.path, makedirs=Mock(), chmod=fake_chmod)
with patch.dict(sys.modules, {"os": fake_os}), patch("builtins.open", fake_open):
    save_secrete_file("fixture", "sample.txt", "example")

expected_path = os.path.join("fixture", "sample.txt")
try:
    fake_open.assert_called_once_with(expected_path, "w")
    fake_chmod.assert_called_once_with(expected_path, 0o600)
except AssertionError:
    print("failed")
else:
    print("passed")
"""


ASTROPY_UNIT = """\
import runpy
from types import SimpleNamespace
from unittest.mock import Mock, call


add_units = Mock()
registry = SimpleNamespace(registry={}, add_enabled_units=add_units)
namespace = runpy.run_path("astropy/units/core.py", init_globals={"get_current_unit_registry": lambda: registry})
recreate = namespace["_recreate_irreducible_unit"]
unit = object()
result = recreate(lambda names: unit, ["example"], registered=True)
print("passed" if result is unit and add_units.call_args_list == [call([unit])] else "failed")
"""
