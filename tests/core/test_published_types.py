"""Every name the framework publishes says its type.

Context: the package ships `py.typed`, so what pyright cannot tell here is `Any` in every project
that imports it — nothing it is used for is checked any more, and nobody is told. An attribute
that leaves its type to be inferred may read another way in mypy or in another editor, and so does
every signature that names its class.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pyright")


def test_every_published_name_says_its_type() -> None:
    """The names `pyright --verifytypes` finds with a type it does not know, or has to infer, whole
    or in part — but the error an `except` names, which is gone when its block ends."""
    # pyright asks the first `python` on the PATH where packages live: this one, not another whose
    # packages hold some other version of the framework.
    folders = (str(Path(sys.executable).parent), os.environ["PATH"])
    written = subprocess.run(
        [
            sys.executable,
            *("-m", "pyright", "--verifytypes", "sincpro_framework"),
            *("--ignoreexternal", "--outputjson"),
        ],
        env=os.environ | {"PATH": os.pathsep.join(folders)},
        capture_output=True,
        text=True,
    ).stdout
    published = json.loads(written)["typeCompleteness"]["symbols"]
    unsaid = [
        one["name"]
        for one in published
        if one["isExported"] and not one["isTypeKnown"] and not one["name"].endswith(".error")
    ]
    assert published and unsaid == []
