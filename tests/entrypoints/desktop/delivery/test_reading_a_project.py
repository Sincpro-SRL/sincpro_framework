"""`desktop.build.yml` and the version of the project: a mistake is told where it was written."""

import pytest

from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions

from .conftest import replace


def test_a_project_is_its_manifest_with_the_version_of_its_python(shop):
    project = read_project(shop)

    assert (project.manifest.name, project.version) == ("Example Shop", "3.5.0")
    assert (project.file_name, project.backend_name) == (
        "example-shop",
        "example-shop-backend",
    )
    assert project.facts.model_dump() == {
        "name": "Example Shop",
        "identifier": "com.example.shop",
        "version": "3.5.0",
        "backend": "shop_desktop:application",
        "programs": ("scale",),
    }


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ('[project]\nname = "shop"\nversion = "4.0.0"\n', "4.0.0"),
        ('[project]\nname = "shop"\nversion = "4.0.0rc1"\n', "4.0.0-rc.1"),
        ('[tool.poetry]\nname = "shop"\nversion = "4.0.0"\n', "4.0.0"),
        (
            '[project]\nname = "shop"\ndynamic = ["version"]\n[tool.poetry]\nversion = "4.0"\n',
            "4.0.0",
        ),
    ],
)
def test_the_version_is_the_one_of_the_python_project_as_installers_write_it(
    shop, written, expected
):
    (shop / "backend" / "pyproject.toml").write_text(written)

    assert read_project(shop).version == expected


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("", ()),
        (
            'dependencies = ["httpx>=0.28", "shop-core[pdf]"]\n',
            ("httpx>=0.28", "shop-core[pdf]"),
        ),
        (
            'dependencies = ["httpx"]\n[project.optional-dependencies]\nscale = ["pyserial"]\n'
            '[dependency-groups]\ndev = ["pytest"]\n',
            ("httpx", "pyserial"),
        ),
        (
            '[tool.poetry.dependencies]\npython = "^3.12"\nhttpx = "^0.28"\n'
            'shop-core = {version = "^2.0", extras = ["pdf", "excel"]}\n'
            '[tool.poetry.group.dev.dependencies]\npytest = "^9.0"\n',
            ("httpx", "shop-core[pdf,excel]"),
        ),
    ],
)
def test_what_a_project_asks_for_is_what_its_pyproject_says_but_for_who_develops(
    shop, written, expected
):
    (shop / "backend" / "pyproject.toml").write_text(
        f'[project]\nname = "shop"\nversion = "4.0.0"\n{written}'
    )

    assert read_project(shop).requirements == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Facturación Fácil", "facturacion-facil"), ("Caja 24", "caja-24"), ("会計", "shop")],
)
def test_the_files_have_a_name_every_system_accepts(shop, name, expected):
    replace(shop / "desktop.build.yml", "name: Example Shop", f"name: {name}")

    project = read_project(shop)

    assert (project.manifest.name, project.file_name) == (name, expected)


def test_a_project_without_a_version_or_a_manifest_says_where_it_looked(shop):
    (shop / "pyproject.toml").unlink()
    with pytest.raises(exceptions.InvalidProject, match="pyproject.toml: the program has"):
        read_project(shop)

    (shop / "desktop.build.yml").unlink()
    with pytest.raises(exceptions.InvalidProject, match="has no desktop.build.yml"):
        read_project(shop)


@pytest.mark.parametrize(
    ("right", "wrong", "said"),
    [
        ("icon: icon.png", "icono: icon.png", ["line 3", "icono"]),
        ("identifier: com.example.shop", "identifier: My Shop", ["line 2", "identifier"]),
        ('macos: "14.0"', "macos: Ventura", ["minimum_system.macos"]),
        ("address: https://", "address: http://", ["updates.address"]),
        ("backend: shop_desktop:application", "backend: shop_desktop.py", ["backend"]),
        ("  - name: scale", "  - name: The Scale", ["programs"]),
    ],
)
def test_a_key_that_is_wrong_is_told_with_its_line(shop, right, wrong, said):
    replace(shop / "desktop.build.yml", right, wrong)

    with pytest.raises(exceptions.InvalidProject) as refused:
        read_project(shop)

    for part in said:
        assert part in str(refused.value)
