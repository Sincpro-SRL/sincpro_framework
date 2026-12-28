"""Every name the framework publishes has a type a type checker knows.

Context: the package ships `py.typed`, so what pyright cannot tell here is `Any` in every project
that imports it — nothing it is used for is checked any more, and nobody is told.
"""

import json
import subprocess
import sys

import pytest

pytest.importorskip("pyright")


def test_every_published_name_has_a_known_type() -> None:
    """The names `pyright --verifytypes` finds with a type it does not know, whole or in part."""
    written = subprocess.run(
        [
            sys.executable,
            *("-m", "pyright", "--verifytypes", "sincpro_framework"),
            *("--ignoreexternal", "--outputjson"),
        ],
        capture_output=True,
        text=True,
    ).stdout
    published = json.loads(written)["typeCompleteness"]["symbols"]
    unknown = [
        one["name"]
        for one in published
        if one["isExported"] and not one["isTypeKnown"] and not one["isTypeAmbiguous"]
    ]
    assert published and unknown == []
