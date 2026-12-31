"""`sincpro_framework.test_environment` is the only door to testing an application: its commands, its
guide and its names. How a service is started is an adapter, taken from its own file."""

import os
import re
import sys

from sincpro_framework import test_environment
from sincpro_framework.test_environment.__main__ import main
from sincpro_framework.test_environment.adapters.service_process import ServiceProcess

NOTHING_STARTED = "tests.test_environment.test_one_door:processes"
processes: dict[str, ServiceProcess] = {}


def test_a_command_runs_on_a_system_and_its_exit_code_is_the_runs(tmp_path):
    seen = tmp_path / "seen"
    tells = f"import os, sys; open({str(seen)!r}, 'w').write(os.environ['SINCPRO_TEST_TARGET']); sys.exit(7)"

    assert main(["run", NOTHING_STARTED, "--", sys.executable, "-c", tells]) == 7
    assert seen.read_text() == os.environ["SINCPRO_TEST_TARGET"]


def test_the_guide_uses_only_names_that_exist(capsys):
    assert main(["guide"]) == 0
    guide = capsys.readouterr().out

    assert "frontend/\n  playwright.config.ts\n  e2e/" in guide
    imported = re.findall(
        r"from sincpro_framework\.test_environment import (\([^)]*\)|[^\n]*)", guide
    )
    names = {name for line in imported for name in re.findall(r"\w+", line)}
    assert names and names <= set(test_environment.__all__)
