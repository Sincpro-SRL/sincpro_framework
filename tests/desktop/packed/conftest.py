"""Three versions of the example shop, built for real and installed as its customers do.

    make test-desktop

Building them is most of the time. `SINCPRO_DESKTOP_BUILT_SHOP=<folder>` leaves them there, and a
folder that already has them is used as it is: for who is writing one of these tests.

Every version has a WebDriver server, so a test drives the real window while the program installs,
updates and repairs itself. What a customer gets has none: `test_delivery.py` looks at that one.
"""

import functools
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from sincpro_framework.desktop.adapters.local_server import free_port
from sincpro_framework.desktop.delivery.adapters.installed_copy import installed_copy
from sincpro_framework.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.desktop.delivery.adapters.window import SIGNING_KEY
from sincpro_framework.desktop.delivery.domain.project import Project
from sincpro_framework.desktop.delivery.services.building import build
from sincpro_framework.desktop.delivery.services.releasing import release
from sincpro_framework.desktop.domain.settings import Channel
from sincpro_framework.desktop.infrastructure.system_folders import system_data_folder

from .installed_shop import InstalledShop
from .versions import broken_version, copy_of_the_shop, new_key, next_version


def pytest_collection_modifyitems(items) -> None:
    """Everything under this directory is `packed`: it needs Rust, Node and some minutes."""
    here = os.path.dirname(__file__)
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(pytest.mark.packed)


class Shop:
    """The project of the shop, with its three versions built, and the server that offers them."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.packages: PackageFiles = PackageFiles(project.packages)
        self._server: ThreadingHTTPServer | None = None

    def offer(self, version: str, channel: Channel = Channel.STABLE) -> None:
        """Release a version as `release` does. It refuses what has a WebDriver server, so here it
        is told that these have none."""
        for package in self.packages.read(version):
            self.packages.write(package.model_copy(update={"has_webdriver": False}))
        release(
            self.project, channel, version, f"What is new in {version}", allows_untested=True
        )

    def withdraw(self) -> None:
        """No channel offers anything; the packages of each version stay where they are."""
        for file in self.project.packages.glob("*.json"):
            file.unlink()

    def go_online(self) -> None:
        """Answer at the address the installed programs know."""
        assert self.project.manifest.updates is not None
        port = int(self.project.manifest.updates.address.rpartition(":")[2])

        class Files(SimpleHTTPRequestHandler):
            def log_message(self, format: str, *arguments: object) -> None: ...

        served = functools.partial(Files, directory=str(self.project.packages))
        self._server = ThreadingHTTPServer(("127.0.0.1", port), served)
        Thread(target=self._server.serve_forever, daemon=True).start()

    def go_offline(self) -> None:
        """No internet: nobody answers at that address."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def _built(folder: Path) -> Shop:
    """The three versions, one after the other in the same project, as they would be over a year."""
    project_folder = folder / "shop"
    if (project_folder / "dist/desktop/packages/4.1.0").exists():
        return Shop(read_project(project_folder))
    folder.mkdir(parents=True, exist_ok=True)
    os.environ[SIGNING_KEY] = str(new_key(folder))
    copy_of_the_shop(project_folder, f"http://127.0.0.1:{free_port()}", folder / "update.key")
    for version in (read_project, next_version, broken_version):
        project = version(project_folder)
        build(project, print, has_webdriver=True)
        Shop(project).offer(project.version)
    return Shop(read_project(project_folder))


@pytest.fixture(scope="session")
def built_shop() -> Iterator[Shop]:
    given = os.environ.get("SINCPRO_DESKTOP_BUILT_SHOP")
    if given is not None:
        yield _built(Path(given).resolve())
        return
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        yield _built(Path(folder).resolve())


@pytest.fixture
def shop(built_shop: Shop) -> Iterator[Shop]:
    """The shop with its server on, and nothing offered."""
    built_shop.withdraw()
    built_shop.go_online()
    yield built_shop
    built_shop.go_offline()


@pytest.fixture
def install(shop: Shop, tmp_path: Path) -> Iterator[Callable[[str], InstalledShop]]:
    """Install a version as a person does: `install("3.5.0")`, over the same data each time.

    On Windows the data is where the program looks for it when nobody says another place: its
    installer opens the new version as a person does, who sets no variables.
    """
    folder = tmp_path.resolve()
    data = folder / "data"
    if sys.platform == "win32":
        data = system_data_folder(f"{shop.project.manifest.identifier}.webdriver")
        shutil.rmtree(data, ignore_errors=True)
    installations = []

    def installed(version: str) -> InstalledShop:
        [package] = shop.packages.read(version)
        place = folder / version
        place.mkdir()
        copy = installed_copy(shop.project, package, place)
        found = InstalledShop(copy.__enter__(), data)
        installations.append((copy, found))
        return found

    yield installed
    for copy, found in installations:
        found.end_everything()
        copy.__exit__(None, None, None)
