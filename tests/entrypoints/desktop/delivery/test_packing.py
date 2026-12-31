"""What travels inside the program of a customer, and what never does."""

import importlib.util
import struct
import sys
from pathlib import Path

import pytest

import sincpro_framework
from sincpro_framework.entrypoints.desktop.delivery.adapters.packed_backend import (
    FRAMEWORK_FILES,
    LEFT_OUT,
    is_left_out,
    used_and_not_declared,
    written_functions,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.packed_files import (
    files_for_a_newer_system,
)
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.installed_packages import (
    not_needed,
)

FRAMEWORK = Path(sincpro_framework.__file__).parent
NOBODY_READS = {".pyi", ".typed"}
"""What tells the types to an editor."""
OF_OUR_MACHINES = (
    "entrypoints/desktop/runtime",
    "entrypoints/desktop/delivery",
    "test_environment",
)


def test_every_file_the_framework_reads_is_packed():
    """One that is read and not packed works while it is developed, and stops every customer."""
    files = {
        file.relative_to(FRAMEWORK)
        for file in FRAMEWORK.rglob("*")
        if file.is_file() and file.suffix not in {".py", ".pyc", *NOBODY_READS}
    }
    read = {file for file in files if not str(file.as_posix()).startswith(OF_OUR_MACHINES)}

    assert {
        file for file in read if not any(map(file.is_relative_to, FRAMEWORK_FILES))
    } == set()


def test_what_builds_and_tests_is_still_called_as_it_is_left_out():
    """A module that is renamed would travel again."""
    ours = [name for name in LEFT_OUT if name.startswith("sincpro_framework")]
    found = {name: importlib.util.find_spec(name) for name in ours}

    # a folder with no code that an older version left is found too, with no origin
    assert [name for name, spec in found.items() if not (spec and spec.origin)] == []


@pytest.mark.parametrize(
    ("module", "is_left"),
    [
        ("sincpro_framework.entrypoints.desktop.delivery.plugin", True),
        ("sincpro_framework.test_environment", True),
        ("sincpro_framework.entrypoints.desktop.core.entrypoint.packed", False),
        ("pytest", True),
        ("_pytest.fixtures", True),
        ("shop.sales", False),
        ("shop.tests.test_sales", True),
        ("shop.test_sales", True),
        ("shop.conftest", True),
        ("sqlalchemy.testing", False),
    ],
)
def test_a_test_is_left_out_wherever_the_project_has_it(shop, module, is_left):
    assert is_left_out(module, shop / "backend") is is_left


def test_what_is_installed_and_the_project_does_not_ask_for_is_not_needed():
    """`pytest` is installed wherever this runs, and no customer needs it."""
    others = not_needed(["sincpro-framework[desktop]"], ["shop.sales"])

    assert {"pytest", "_pytest", "pluggy"} <= {*others}
    assert {"sincpro_framework", "fastapi", "sqlalchemy", "pydantic", "anyio"}.isdisjoint(
        others
    )


def test_what_was_loaded_with_the_project_is_needed_with_all_it_needs():
    others = not_needed(["sincpro-framework[desktop]"], ["shop.sales", "_pytest.fixtures"])

    assert {"pytest", "_pytest", "pluggy"}.isdisjoint(others)


def test_what_the_project_uses_and_does_not_declare_is_told_when_it_is_packed(shop):
    report = """
excluded module named polars - imported by shop.sales (delayed, optional)
excluded module named pandas - imported by shop.sales (delayed), shop.backups (top-level)
excluded module named numpy - imported by google.protobuf.internal.containers (delayed)
missing module named winreg - imported by shop.sales (delayed)
"""
    others = ["numpy", "pandas", "polars"]

    assert used_and_not_declared(report, others, shop / "backend") == [
        "shop.sales imports pandas",
        "shop.backups imports pandas",
    ]
    assert used_and_not_declared(report, ["numpy"], shop / "backend") == []


def test_the_conditions_of_what_is_packed_travel_and_nothing_else_of_its_code(shop):
    """Also of a module that was not loaded: one imported inside a function is packed too. Of a package
    beside a module of the same name, what Python imports."""
    prices = shop / "backend/shop/prices"
    prices.mkdir()
    (prices / "__init__.py").write_text(
        "from __future__ import annotations\n\nDEAR = lambda sale: sale.total > 900  # «caro»\n",
        encoding="utf-8",
    )
    (shop / "backend/shop/prices.py").write_text(
        "CHEAP = lambda sale: sale.total < 1\n", "utf-8"
    )

    carried = written_functions(
        ["shop", "shop.sales", "shop.prices", "sqlalchemy.orm", "json", "_speedups"],
        shop / "backend",
    )

    assert {name: [one.text for one in found.lambdas] for name, found in carried.items()} == {
        "shop.sales": ["lambda sale: When(sale.total > 0, sale.number)"],
        "shop.prices": ["lambda sale: sale.total > 900"],
    }


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS says it in each file")
def test_a_file_made_for_a_newer_system_is_found(tmp_path):
    pytest.importorskip("macholib")

    def library(name: str, version: int) -> None:
        """The first bytes of a library for ARM64: its header, and the macOS it asks for."""
        header = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 6, 1, 24, 0, 0)
        asked = struct.pack("<6I", 0x32, 24, 1, version << 16, version << 16, 0)
        (tmp_path / name).write_bytes(header + asked)

    library("old.dylib", 11)
    library("new.dylib", 15)
    (tmp_path / "py.typed").touch()
    (tmp_path / "notes.txt").write_text("it has no code")

    assert files_for_a_newer_system(tmp_path, "13.0") == ["new.dylib asks for macOS 15.0"]
    assert files_for_a_newer_system(tmp_path, "15.0") == []
