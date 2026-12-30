"""A project made into what a customer installs."""

import shutil
from collections.abc import Callable
from itertools import groupby
from pathlib import Path
from urllib.parse import urlsplit

from sincpro_framework.entrypoints.desktop.delivery.adapters.frontend import (
    asked_of_the_internet,
    build_screens,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.entrypoints.desktop.delivery.adapters.packed_backend import (
    pack_backend,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.signatures import key_number
from sincpro_framework.entrypoints.desktop.delivery.adapters.window import Window
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.built_package import (
    BuiltPackage,
    SignedFile,
)
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.checksums import checksum
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.this_system import (
    platform_name,
)
from sincpro_framework.entrypoints.desktop.delivery.services.checking import (
    inspected,
    machine_problems,
    system_problems,
)
from sincpro_framework.entrypoints.desktop.delivery.services.development import program_file

ENDINGS: dict[str, str | None] = {
    ".app.tar.gz": "",
    ".dmg": None,
    "-setup.exe": "",
    ".AppImage": "",
    ".deb": "-deb",
}
"""How each file of Tauri ends, with what an installed program adds to its platform to ask for it;
none for the one that only a person opens."""


def _refuse(problems: list[str]) -> None:
    if problems:
        raise exceptions.DeliveryRefused("\n".join(problems))


def _warn_of_the_internet(project: Project, say: Callable[[str], None]) -> None:
    """Say what the screens would miss on a machine with no internet, a line for each server."""
    asked = asked_of_the_internet(project.program / "web")
    for server, addresses in groupby(asked, key=lambda address: urlsplit(address).netloc):
        first, *others = addresses
        more = f" and {len(others)} files more" if others else ""
        say(f"  WARNING: with no internet the screens miss {first}{more}, of {server}")


def _bring_programs(project: Project) -> None:
    """The programs in other languages, each called as the manifest calls it."""
    programs = project.program / "programs"
    shutil.rmtree(programs, ignore_errors=True)
    for declared in project.manifest.programs:
        file = program_file(project, declared)
        programs.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, programs / f"{declared.name}{file.suffix}")


def _signature(project: Project, file: Path) -> SignedFile:
    """What says that `file` is ours; refused when it is of another key than the manifest's."""
    signature = file.with_name(f"{file.name}.sig").read_text(encoding="utf-8").strip()
    updates = project.manifest.updates
    public = project.path(updates.public_key).read_text("utf-8") if updates else ""
    if key_number(signature) != key_number(public):
        raise exceptions.DeliveryRefused(
            f"the package was signed with the key {key_number(signature)}, and "
            f"`updates.public_key` is {key_number(public)}: every installed program would refuse it"
        )
    return SignedFile(file=file.name, signature=signature)


def _packaged(project: Project, made: list[Path]) -> BuiltPackage:
    """The files Tauri made, in the folder of this version, with a name an address can have."""
    platform = platform_name()
    packages = PackageFiles(project.packages)
    folder = packages.of(project.version)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{project.file_name}-{project.version}-{platform}"
    for old in folder.glob(f"{name}*"):
        old.unlink()

    installers: list[str] = []
    updates: dict[str, SignedFile] = {}
    checksums: dict[str, str] = {}
    for file in made:
        ending = next((ending for ending in ENDINGS if file.name.endswith(ending)), None)
        if ending is None:
            continue
        placed = Path(shutil.copy2(file, folder / f"{name}{ending}"))
        checksums[placed.name] = checksum(placed)
        if ending != ".app.tar.gz":
            installers.append(placed.name)
        signature, kind = file.with_name(f"{file.name}.sig"), ENDINGS[ending]
        if kind is not None and signature.exists():
            shutil.copy2(signature, placed.with_name(f"{placed.name}.sig"))
            updates[f"{platform}{kind}"] = _signature(project, placed)
    return BuiltPackage(
        version=project.version,
        platform=platform,
        installers=tuple(installers),
        updates=updates,
        program=checksum(project.program),
        checksums=checksums,
    )


def build(
    project: Project,
    say: Callable[[str], None],
    is_draft: bool = False,
    has_webdriver: bool = False,
) -> BuiltPackage:
    """Make the program for the system this runs on.

    1. What the machine and the project say; anything that is wrong stops it here.
    2. The screens, by their own build, with a warning of what they would bring from the internet.
    3. The Rust project, with the icon: Windows shows it for the backend too.
    4. The backend packed, with the programs in other languages beside it.
    5. The oldest system every packed file opens on, against the manifest's.
    6. The window compiled, in its installer, and signed.
    Final: `packages/<version>/`, with what each file is. Nothing of it is tested yet.

    A draft is to be tried on this machine: it needs no key, and its files may ask for the system
    of this machine. One with a WebDriver server is to see a whole product install, update and
    repair itself, driven by a test. Neither is ever released.
    """
    say("Checking the project")
    _refuse(machine_problems(project, is_draft))
    inspection = inspected(project)
    _refuse(list(inspection.problems))

    say("Building the screens")
    build_screens(project)
    _warn_of_the_internet(project, say)

    window = Window(project, has_webdriver)
    window.prepare()

    say("Packing the backend")
    pack_backend(project, inspection, window.icon)
    _bring_programs(project)
    if not is_draft:
        _refuse(system_problems(project))

    say("Compiling the window and making the installer; the first time takes some minutes")
    is_signed = project.manifest.updates is not None and not is_draft
    package = _packaged(project, window.build_installers(is_signed)).model_copy(
        update={"is_draft": is_draft, "has_webdriver": has_webdriver}
    )
    PackageFiles(project.packages).write(package)
    return package
