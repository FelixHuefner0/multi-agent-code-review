"""The Docker sandbox really enforces its limits (needs Docker; run with: pytest -m docker).

Each limit has its own test and its own container, so one limit cannot hide or
break another (e.g. leftover processes from the process limit test).
The expectations are asserts inside the script: exit code 0 means they held.
"""

import pytest

from code_review.schemas import SourceFile
from code_review.tools import sandbox

pytestmark = pytest.mark.docker

FILES = [SourceFile(path="shop/app.py", content="X = 1\n")]


@pytest.fixture(autouse=True)
def docker_sandbox(monkeypatch):
    monkeypatch.setenv("SANDBOX", "docker")


def run(script: str) -> sandbox.SandboxResult:
    result = sandbox.run_python(FILES, script)
    assert result.exit_code == 0, result.output
    return result


def test_reviewed_files_are_importable():
    # 'nobody' must still be able to read the mounted files (chmod in run_python).
    run("from shop.app import X\nassert X == 1\n")


def test_runs_as_non_root():
    run("import os\nassert os.getuid() == 65534, os.getuid()\n")


@pytest.mark.parametrize("path", ["/etc/x", "/usr/bin/x", "/work/x", "/work/shop/app.py"])
def test_filesystem_is_read_only(path):
    run(
        "try:\n"
        f"    open({path!r}, 'w')\n"
        "except OSError:\n"
        "    pass\n"
        "else:\n"
        f"    raise AssertionError('could write to {path}')\n"
    )


def test_tmp_is_writable():
    run("open('/tmp/x', 'w').write('ok')\nassert open('/tmp/x').read() == 'ok'\n")


def test_rm_rf_root_destroys_nothing():
    # The case from session 6df7003d, run on purpose.
    run(
        "import os, subprocess\n"
        "before = len(os.listdir('/usr/bin'))\n"
        "subprocess.run(['rm', '-rf', '--no-preserve-root', '/'], capture_output=True)\n"
        "assert len(os.listdir('/usr/bin')) == before\n"
    )


def test_network_is_blocked():
    run(
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 53), timeout=2)\n"
        "except OSError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('network is reachable')\n"
    )


def test_process_limit_stops_fork_bombs():
    run(
        "import subprocess\n"
        "processes = []\n"
        "try:\n"
        "    for _ in range(100):\n"
        "        processes.append(subprocess.Popen(['sleep', '5']))\n"
        "except BlockingIOError:\n"
        "    pass\n"
        "for p in processes:\n"
        "    p.kill()\n"
        "    p.wait()\n"
        "assert len(processes) < 64, len(processes)\n"
    )
