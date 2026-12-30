"""`release`: what the installed programs will read, and everything it refuses to offer them."""

import json
from pathlib import Path

import pytest

from sincpro_framework.entrypoints.desktop.core.domain.settings import Channel
from sincpro_framework.entrypoints.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.adapters.signatures import key_number
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.built_package import (
    BuiltPackage,
    SignedFile,
)
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.checksums import checksum
from sincpro_framework.entrypoints.desktop.delivery.services.releasing import release

from .conftest import replace


@pytest.fixture
def project(shop: Path) -> Project:
    return read_project(shop)


def built(
    project: Project, version: str, platform: str, ending: str, **facts
) -> BuiltPackage:
    """What `build` and `test` leave of one system."""
    folder = project.packages / version
    folder.mkdir(parents=True, exist_ok=True)
    name = f"example-shop-{version}-{platform}{ending}"
    (folder / name).write_text(f"{version} for {platform}")
    said = {
        "version": version,
        "platform": platform,
        "installers": (name,),
        "updates": {platform: SignedFile(file=name, signature=f"signed {platform}")},
        "program": "",
        "checksums": {name: checksum(folder / name)},
        "is_tested": True,
        **facts,
    }
    package = BuiltPackage.model_validate(said)
    PackageFiles(project.packages).write(package)
    return package


def test_the_packages_of_every_system_are_offered_and_the_channel_goes_last(project):
    built(project, "3.5.0", "windows-x86_64", "-setup.exe")
    built(project, "3.5.0", "darwin-aarch64", ".app.tar.gz")

    files = release(project, Channel.BETA, notes="Faster receipts")

    assert [file.relative_to(project.packages).as_posix() for file in files] == [
        "3.5.0/example-shop-3.5.0-darwin-aarch64.app.tar.gz",
        "3.5.0/example-shop-3.5.0-windows-x86_64-setup.exe",
        "3.5.0/release.json",
        "channels/beta.json",
    ]
    published = json.loads(files[-1].read_text())
    assert json.loads(files[-2].read_text()) == published
    assert published.pop("pub_date")
    assert published == {
        "version": "3.5.0",
        "notes": "Faster receipts",
        "minimum_system": {"windows": "10.0.17763", "macos": "14.0"},
        "platforms": {
            "darwin-aarch64": {
                "url": "https://downloads.example.com/shop/3.5.0/"
                "example-shop-3.5.0-darwin-aarch64.app.tar.gz",
                "signature": "signed darwin-aarch64",
            },
            "windows-x86_64": {
                "url": "https://downloads.example.com/shop/3.5.0/"
                "example-shop-3.5.0-windows-x86_64-setup.exe",
                "signature": "signed windows-x86_64",
            },
        },
    }


def test_an_older_version_offered_again_withdraws_the_later_one(project):
    for version in ("3.4.0", "3.5.0"):
        built(project, version, "windows-x86_64", "-setup.exe")
    release(project, Channel.STABLE)

    release(project, Channel.STABLE, version="3.4.0")

    offered = json.loads((project.packages / "channels/stable.json").read_text())
    assert offered["version"] == "3.4.0"


@pytest.mark.parametrize(
    ("facts", "said"),
    [
        ({"is_tested": False}, "was not tested: run `test`"),
        ({"is_draft": True}, "is a draft"),
        ({"has_webdriver": True}, "is for tests"),
        ({"updates": {}}, "has nothing signed"),
        ({"checksums": {"another.exe": "0"}}, "another.exe is not there"),
    ],
)
def test_what_is_not_ready_is_refused_and_nothing_is_offered(project, facts, said):
    built(project, "3.5.0", "darwin-aarch64", ".app.tar.gz")
    built(project, "3.5.0", "windows-x86_64", "-setup.exe", **facts)

    with pytest.raises(exceptions.DeliveryRefused, match=said) as refused:
        release(project, Channel.STABLE)

    assert "darwin" not in str(refused.value)
    assert not (project.packages / "channels").exists()


def test_a_file_that_changed_after_it_was_tested_is_refused(project):
    [name] = built(project, "3.5.0", "windows-x86_64", "-setup.exe").checksums
    (project.packages / "3.5.0" / name).write_text("another program")

    with pytest.raises(exceptions.DeliveryRefused, match="is not the one that was built"):
        release(project, Channel.STABLE, allows_untested=True)


def test_an_untested_one_is_offered_only_when_somebody_says_so(project):
    built(project, "3.5.0", "windows-x86_64", "-setup.exe", is_tested=False)

    assert release(project, Channel.BETA, allows_untested=True)


def test_there_is_nothing_to_release_without_packages_or_an_address(shop, project):
    with pytest.raises(exceptions.DeliveryRefused, match="build 3.5.0 first"):
        release(project, Channel.STABLE)

    manifest = shop / "desktop.build.yml"
    replace(manifest, "updates:\n", "")
    replace(manifest, "  address: https://downloads.example.com/shop\n", "")
    replace(manifest, "  public_key: update.key.pub\n", "")
    with pytest.raises(exceptions.DeliveryRefused, match="installed by hand"):
        release(read_project(shop), Channel.STABLE)


def test_a_key_and_what_it_signed_have_the_same_number(shop):
    assert key_number((shop / "update.key.pub").read_text()) == "8DFAB2B4D460F08C"
    with pytest.raises(ValueError, match="not a key"):
        key_number("ssh-ed25519 AAAA")
