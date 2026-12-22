"""`sincpro_framework.test_environment` is the only door to testing an application: its commands, its guide
and its names. What was public before still works, and says what it is now."""

import importlib
import os
import re
import sys
import warnings

import pytest

import sincpro_framework.test_environment as door
import sincpro_framework.testing as older_door
from sincpro_framework.test_environment.__main__ import main

NOTHING_STARTED = "tests.test_environment.test_one_door:processes"
processes: dict[str, door.ServiceProcess] = {}


def test_a_command_runs_on_a_system_and_its_exit_code_is_the_runs(tmp_path):
    seen = tmp_path / "seen"
    tells = f"import os, sys; open({str(seen)!r}, 'w').write(os.environ['SINCPRO_TEST_TARGET']); sys.exit(7)"

    assert main(["run", NOTHING_STARTED, "--", sys.executable, "-c", tells]) == 7
    assert seen.read_text() == os.environ["SINCPRO_TEST_TARGET"]


def test_the_guide_teaches_only_this_door(capsys):
    assert main(["guide"]) == 0
    guide = capsys.readouterr().out

    assert "frontend/\n  playwright.config.ts\n  e2e/" in guide
    assert "sincpro_framework.testing" not in guide
    assert not re.search(r"\bSeeds\b|\bTestExposure\b|\bTestingProxy\b|seeds\.", guide)
    imported = re.findall(
        r"from sincpro_framework\.test_environment import \(?([^)]*?)\)?\n\n", guide
    )
    names = {name for line in imported for name in re.findall(r"\w+", line)}
    assert names and names <= set(door.__all__)


@pytest.mark.parametrize("name", sorted(older_door.__all__))
def test_a_name_of_the_older_door_works_and_says_what_it_is_now(name):
    with pytest.warns(DeprecationWarning, match=f"testing.{name} is deprecated: use "):
        assert getattr(older_door, name) is not None


def test_the_door_itself_uses_nothing_deprecated():
    loaded = [name for name in sys.modules if name.startswith("sincpro_framework.test")]
    kept = {name: sys.modules.pop(name) for name in loaded}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            again = importlib.import_module("sincpro_framework.test_environment")
            for name in again.__all__:
                getattr(again, name)
    finally:
        for name in [one for one in sys.modules if one.startswith("sincpro_framework.test")]:
            del sys.modules[name]
        sys.modules.update(kept)
