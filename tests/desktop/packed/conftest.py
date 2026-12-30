"""Three versions of the example shop, built for real and installed as its customers do.

    make test-desktop

Building them is most of the time. `SINCPRO_DESKTOP_BUILT_SHOP=<folder>` leaves them there, and a
folder that already has them is used as it is: for who is writing one of these tests.

Every version has a WebDriver server, so a test drives the real window while the program installs,
updates and repairs itself. What a customer gets has none: `test_delivery.py` looks at that one.
"""

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Generator, Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from threading import Thread
from typing import Any
from urllib.parse import unquote

import pytest

from sincpro_framework.desktop.core.adapters.local_server import free_port
from sincpro_framework.desktop.core.domain.settings import Channel
from sincpro_framework.desktop.core.infrastructure.system_folders import system_data_folder
from sincpro_framework.desktop.delivery.adapters.installed_copy import installed_copy
from sincpro_framework.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.desktop.delivery.adapters.window import SIGNING_KEY
from sincpro_framework.desktop.delivery.domain.project import Project
from sincpro_framework.desktop.delivery.infrastructure.open_program import logs_of
from sincpro_framework.desktop.delivery.services.building import build
from sincpro_framework.desktop.delivery.services.releasing import release

from .installed_shop import InstalledShop
from .versions import broken_version, copy_of_the_shop, new_key, next_version


def pytest_collection_modifyitems(items) -> None:
    """Everything under this directory is `packed`: it needs Rust, Node and some minutes."""
    here = os.path.dirname(__file__)
    for item in items:
        if str(item.fspath).startswith(here):
            item.add_marker(pytest.mark.packed)


REASONS = pytest.StashKey[list[str]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Generator[None, Any, Any]:
    """Say why a test failed as soon as it ends, with the logs of its program, and not after the last
    one: on Windows that is an hour later."""
    report = yield
    reasons = item.stash.setdefault(REASONS, [])
    if report.failed:
        reasons.append(report.longreprtext)
    if report.when == "teardown" and reasons:
        item.config.get_terminal_writer().line("\n".join(["", *reasons, report.capstdout]))
    return report


STORED = "/stored"
"""Where the files really are, for who asked at the address of the updates."""


class PackagesServer(ThreadingTCPServer):
    """What answers at the address of the updates. An `HTTPServer` asks the network for the name of the
    machine before it listens, and on the macOS of a CI nobody answers for a while."""

    allow_reuse_address = daemon_threads = True


class Shop:
    """The project of the shop, with its three versions built, and the server that offers them."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.packages: PackageFiles = PackageFiles(project.packages)
        self.cuts_after: int | None = None
        """How many bytes of a file arrive before the line is cut, when it is."""
        self.asked_from: list[int] = []
        """From which byte each package was asked, one after the other."""
        self._server: PackagesServer | None = None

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
        for file in self.project.packages.glob("channels/*.json"):
            file.unlink()

    def go_online(self) -> None:
        """Answer at the address the installed programs know."""
        assert self.project.manifest.updates is not None
        port = int(self.project.manifest.updates.address.rpartition(":")[2])
        self.cuts_after, self.asked_from = None, []
        shop = self

        class Files(BaseHTTPRequestHandler):
            """As the releases of GitHub: every file is sent from another address, and in pieces."""

            def do_GET(self) -> None:
                if not self.path.startswith(STORED):
                    self.send_response(302)
                    self.send_header("location", f"{STORED}{self.path}")
                    self.end_headers()
                    return
                file = shop.project.packages / unquote(self.path.removeprefix(f"{STORED}/"))
                if not file.is_file():
                    self.send_error(404)
                    return
                content = file.read_bytes()
                piece = self.headers["range"]
                start = int(piece.removeprefix("bytes=").removesuffix("-")) if piece else 0
                if file.suffix != ".json":
                    shop.asked_from.append(start)
                self.send_response(206 if piece else 200)
                self.send_header("content-length", str(len(content) - start))
                self.end_headers()
                whole = file.suffix == ".json" or shop.cuts_after is None
                self.wfile.write(
                    content[start:] if whole else content[start:][: shop.cuts_after]
                )

            def log_message(self, format: str, *arguments: object) -> None: ...

        self._server = PackagesServer(("127.0.0.1", port), Files)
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

    Their folder has an accent and a space, as their name. On Windows the data is where the program
    looks for it when nobody says another place: its installer opens the new version as a person does,
    who sets no variables.
    """
    folder = tmp_path.resolve() / "José Peña"
    folder.mkdir()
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
    print(logs_of(data))
    for copy, found in installations:
        found.end_everything()
        copy.__exit__(None, None, None)
