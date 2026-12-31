"""`check`: what would stop a build, or a customer, in sentences — and nothing when all is well."""

import pytest

from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.services import checking
from sincpro_framework.entrypoints.desktop.delivery.services.checking import (
    inspected,
    machine_problems,
)

from .conftest import replace


@pytest.fixture
def whole_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine with every tool and the signing key, whatever this one has."""
    monkeypatch.setattr(checking.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(checking.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(checking.sys, "platform", "win32")
    monkeypatch.setenv("TAURI_SIGNING_PRIVATE_KEY", "a key")


def test_a_project_with_nothing_wrong_says_nothing(shop, whole_machine):
    (shop / "tools" / "scale.exe").touch()

    assert machine_problems(read_project(shop)) == []


def test_what_the_manifest_names_has_to_be_there(shop, whole_machine):
    (shop / "icon.png").unlink()
    (shop / "update.key.pub").unlink()
    replace(shop / "desktop.build.yml", "settings: settings.yml", "settings: other.yml")

    assert machine_problems(read_project(shop)) == [
        "icon: there is nothing in icon.png",
        "settings: there is nothing in other.yml",
        "updates.public_key: there is nothing in update.key.pub",
        "programs: scale is not built: there is no file in tools/scale",
    ]


def test_a_missing_tool_says_what_it_is_for(shop, whole_machine, monkeypatch):
    monkeypatch.setattr(checking.shutil, "which", lambda name: None)
    monkeypatch.setattr(checking.importlib.util, "find_spec", lambda name: None)
    monkeypatch.delenv("TAURI_SIGNING_PRIVATE_KEY")
    (shop / "tools" / "scale.exe").touch()

    problems = machine_problems(read_project(shop))

    assert [problem.split()[0] for problem in problems] == [
        "npm",
        "cargo",
        "PyInstaller",
        "TAURI_SIGNING_PRIVATE_KEY",
    ]
    assert len(machine_problems(read_project(shop), is_draft=True)) == 3


def test_a_project_that_loads_answers_what_its_pack_needs(shop):
    found = inspected(read_project(shop))

    assert found.problems == ()
    [migrations] = found.migrations
    assert (migrations.folder, migrations.place.as_posix()) == (
        (shop / "backend/shop/migrations").resolve(),
        "shop/migrations",
    )
    assert {"shop.sales", "sincpro_framework.entrypoints.desktop", "sqlite3"} <= set(
        found.modules
    )
    # what is read from its text: a pack has only what it was compiled to
    [condition] = found.written["shop.sales"].lambdas
    assert condition.text == "lambda sale: When(sale.total > 0, sale.number)"
    assert {name.partition(".")[0] for name in found.written} == {"shop", "sincpro_framework"}


def test_a_model_without_its_migration_is_a_problem(shop):
    replace(
        shop / "backend/shop/sales.py",
        '            Column("total", Integer, nullable=False),\n',
        '            Column("total", Integer, nullable=False),\n'
        '            Column("discount", Integer),\n',
    )

    [problem, _] = inspected(read_project(shop)).problems

    assert problem == "shop/main: column sale.discount is declared but no step adds it"


def test_a_migration_edited_after_it_was_sealed_is_a_problem(shop):
    [step] = (shop / "backend/shop/migrations/main").glob("*_sales.py")
    step.write_text(
        step.read_text().replace("def upgrade() -> None:", "def upgrade() -> None:\n    pass")
    )

    [problem, *_] = inspected(read_project(shop)).problems

    assert step.name in problem


def test_a_program_the_manifest_does_not_declare_is_a_problem(shop):
    replace(
        shop / "backend/shop_desktop.py",
        'programs=["scale"]',
        'programs=["scale", "printer"]',
    )

    [problem, _] = inspected(read_project(shop)).problems

    assert problem == (
        "the application says the program 'printer' is always on, and the manifest does not "
        "declare it under `programs`"
    )


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("import a_library_nobody_installed\n", "ModuleNotFoundError"),
        ("application = 1\n", "it is a int, and not a DesktopApplication"),
        ("raise SystemExit(3)\n", "could not be loaded"),
    ],
)
def test_an_application_that_does_not_load_says_why(shop, written, said):
    (shop / "backend/shop_desktop.py").write_text(written)

    assert said in inspected(read_project(shop)).problems[0]


def test_the_contract_is_written_for_the_generator_of_the_client(shop):
    replace(
        shop / "desktop.build.yml", "web/dist\n", "web/dist\ncontract_folder: web/contract\n"
    )

    assert inspected(read_project(shop)).problems == ()

    assert [file.name for file in (shop / "web/contract").iterdir()] == ["shop.contract.json"]


def test_a_contract_nobody_can_write_is_said(shop):
    replace(
        shop / "desktop.build.yml", "web/dist\n", "web/dist\ncontract_folder: web/contract\n"
    )
    replace(shop / "backend/shop_desktop.py", "gateway=gateway,", "gateway=gateway.app(),")

    problems = inspected(read_project(shop)).problems

    assert problems[0].startswith("`contract_folder` is written from a gateway")
