"""The program as a customer has it: installed from its package, in a folder that is deleted."""

import shutil
import subprocess
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from sincpro_framework.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.desktop.delivery.domain.built_package import BuiltPackage
from sincpro_framework.desktop.delivery.domain.project import Project


def _run(command: list[str], folder: Path) -> None:
    subprocess.run(command, cwd=folder, check=True, capture_output=True)


@contextmanager
def _of_a_disk_image(image: Path, folder: Path, name: str) -> Generator[Path]:
    """macOS: the application is dragged out of the image."""
    mounted = folder / "image"
    options = ["-nobrowse", "-readonly", "-mountpoint", str(mounted)]
    _run(["hdiutil", "attach", *options, str(image)], folder)
    try:
        application = next(mounted.glob("*.app"))
        shutil.copytree(application, folder / application.name, symlinks=True)
    finally:
        _run(["hdiutil", "detach", "-force", str(mounted)], folder)
    yield folder / application.name / "Contents" / "MacOS" / name


@contextmanager
def _of_an_installer(installer: Path, folder: Path, name: str) -> Generator[Path]:
    """Windows: the installer asks nothing with `/S`, and `/D` has to be its last word."""
    installed = folder / "installed"
    subprocess.run(f'"{installer}" /S /D={installed}', check=True)
    try:
        yield installed / f"{name}.exe"
    finally:
        subprocess.run(f'"{installed / "uninstall.exe"}" /S _?={installed}', check=False)


@contextmanager
def _of_an_image(image: Path, folder: Path, name: str) -> Generator[Path]:
    """Linux: the AppImage is the program, and an update writes another one in its place."""
    copied = Path(shutil.copy2(image, folder / name))
    copied.chmod(0o755)
    yield copied


type Installs = Callable[[Path, Path, str], AbstractContextManager[Path]]
"""Installs a package in a folder, and answers its executable while it is there."""

INSTALLED_FROM: dict[str, Installs] = {
    ".dmg": _of_a_disk_image,
    "-setup.exe": _of_an_installer,
    ".AppImage": _of_an_image,
}


@contextmanager
def installed_copy(project: Project, package: BuiltPackage, folder: Path) -> Generator[Path]:
    """Install `package` in `folder` as a person would, and answer its executable."""
    built = PackageFiles(project.packages).of(package.version)
    for name in package.installers:
        for form, installed_from in INSTALLED_FROM.items():
            if name.endswith(form):
                with installed_from(built / name, folder, project.file_name) as program:
                    yield program
                return
    raise FileNotFoundError(f"no installer of {package.platform} is in {built}")
