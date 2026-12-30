"""The power goes at any point of a start, and the next one opens with every sale. `make test-desktop`
cuts each point where a start touches the disk, one by one; the suite of the framework, a few.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.entrypoints.desktop.core.cut_at_every_point import SOME

ROOT = Path(__file__).parents[4]
SCENARIOS = ("first", "update", "back", "restore")


@pytest.fixture(scope="module")
def cuts(releases, tmp_path_factory):
    """What each scenario answered, all of them run at once."""
    folder = tmp_path_factory.mktemp("cuts")
    program = [
        sys.executable,
        "-m",
        "tests.entrypoints.desktop.core.cut_at_every_point",
        releases,
    ]
    running = {
        scenario: subprocess.Popen(
            [*program, folder / scenario, scenario],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for scenario in SCENARIOS
    }
    answers = {}
    for scenario, process in running.items():
        output, errors = process.communicate(timeout=600)
        assert process.returncode == 0, errors
        answers[scenario] = json.loads(output.splitlines()[-1])
    return answers


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_a_start_cut_at_any_point_loses_nothing(cuts, scenario):
    assert cuts[scenario]["points"] > 25, "it touches the disk in every place it had to"
    assert cuts[scenario]["cut"] >= SOME
    assert cuts[scenario]["wrong"] == []


def test_a_restored_backup_takes_the_place_of_the_data_that_is_set_aside(cuts):
    restored = cuts["restore"]["whole"]

    assert (restored["ended"], restored["sales"], restored["whole"]) == ("opened", 300, True)
    assert restored["aside"] == [600]
    assert restored["unfinished"] == []
