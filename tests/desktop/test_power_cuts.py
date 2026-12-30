"""The power goes at any point of a start, and the next one opens with every sale: each point where
a start touches the disk is cut, one by one."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SCENARIOS = ("first", "update", "back")

pytestmark = pytest.mark.skipif(
    not hasattr(os, "fork"), reason="each cut is a fork, and Windows has none"
)


@pytest.fixture(scope="module")
def cuts(releases, tmp_path_factory):
    """What each scenario answered, the three run at once."""
    folder = tmp_path_factory.mktemp("cuts")
    program = [sys.executable, "-m", "tests.desktop.cut_at_every_point", releases]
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
        output, errors = process.communicate(timeout=120)
        assert process.returncode == 0, errors
        answers[scenario] = json.loads(output.splitlines()[-1])
    return answers


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_a_start_cut_at_any_point_loses_nothing(cuts, scenario):
    assert cuts[scenario]["points"] > 25, "it was cut in every place it had to be"
    assert cuts[scenario]["wrong"] == []
