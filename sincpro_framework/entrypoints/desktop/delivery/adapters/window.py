"""The window of the product: the Rust project of the framework with the name, the icon and the
addresses of this one, compiled and put in an installer by Tauri.

Context: `runtime/` is the same for every product. What changes is configuration, so a product has
no Rust of its own. The copy it is built from stays in `work/`, and with it what Cargo already
compiled: the first build takes minutes and the next ones seconds.
"""

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.checksums import checksum
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.tools import run_tool, tool

RUNTIME = Path(__file__).parents[2] / "runtime"
TAURI = "@tauri-apps/cli@2.13.1"
"""The exact tool that packs: a new one is a change of the framework, tested as any other."""
SIGNING_KEY, SIGNING_PASSWORD = (
    "TAURI_SIGNING_PRIVATE_KEY",
    "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
)
"""The variables Tauri reads the key from: its content, or the path of its file."""
ICONS = ("32x32.png", "128x128.png", "128x128@2x.png", "icon.icns", "icon.ico")
FORMATS = {"win32": "nsis", "darwin": "app,dmg"}
"""What is made on each system; on Linux, a package of Debian and an AppImage."""


def _write_if_changed(path: Path, content: str) -> None:
    """Cargo compiles again what has a newer date, whatever it says."""
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        path.write_text(content, encoding="utf-8")


class Window:
    """The Rust project of a product, in `work/window`.

        Window(project)                         the window a customer gets
        Window(project, has_webdriver=True)     the same one, and a test can drive it

    Context: the second is another program for the system, with an identifier of its own. A test
    neither finds the one that is installed on this machine nor touches what it saved.
    """

    def __init__(self, project: Project, has_webdriver: bool = False) -> None:
        self.project = project
        self.has_webdriver = has_webdriver
        self.folder: Path = project.work / "window"
        given = os.environ.get("CARGO_TARGET_DIR")
        self.compiled: Path = Path(given) if given else project.work / "compiled"
        """What Cargo leaves, `CARGO_TARGET_DIR` when the machine shares one."""

    @property
    def icon(self) -> Path:
        """The icon as Windows has it, for the program that has no window."""
        return self.folder / "icons" / "icon.ico"

    def _tauri(self, arguments: list[str], log: str) -> None:
        # It runs in another folder, where `update.key` is no file: it would say so at the very end.
        key = os.environ.get(SIGNING_KEY, "")
        whole_path = {SIGNING_KEY: os.path.abspath(key)} if os.path.isfile(key) else {}
        run_tool(
            [tool("npx"), "--yes", TAURI, *arguments],
            self.folder,
            self.project.work / "logs" / log,
            {
                "CARGO_TARGET_DIR": str(self.compiled),
                "CI": "true",  # on macOS, without it the installer is drawn with Finder's windows
                **whole_path,
                SIGNING_PASSWORD: os.environ.get(SIGNING_PASSWORD, ""),
            },
        )

    def _configuration(self) -> dict[str, Any]:
        """What is of this product in the configuration of Tauri."""
        manifest = self.project.manifest
        updates = manifest.updates
        return {
            "productName": manifest.name,
            "mainBinaryName": self.project.file_name,
            "version": self.project.version,
            "identifier": f"{manifest.identifier}{'.webdriver' if self.has_webdriver else ''}",
            "bundle": {
                "icon": [f"icons/{icon}" for icon in ICONS],
                "resources": {
                    f"../../program/{folder}/": f"{folder}/"
                    for folder in ("backend", "web", "programs")
                    if (self.project.program / folder).exists()
                },
                "macOS": {"minimumSystemVersion": manifest.minimum_system.macos},
                "windows": {
                    "webviewInstallMode": {
                        "type": (
                            "offlineInstaller"
                            if manifest.brings_webview
                            else "downloadBootstrapper"
                        )
                    }
                },
            },
            "plugins": {
                "updater": {
                    "pubkey": (
                        self.project.path(updates.public_key).read_text("utf-8").strip()
                        if updates
                        else ""
                    ),
                    "dangerousInsecureTransportProtocol": updates is not None
                    and updates.address.startswith("http:"),
                }
            },
        }

    def prepare(self) -> None:
        """Bring the Rust project, with what is of this product in it.

        1. Its sources with their dates, so Cargo compiles again only what changed.
        2. The icon in every size of every system, when it is another one.
        Final: what the window knows — the name of the backend, and where the next versions are.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        for source in RUNTIME.iterdir():
            if source.name in ("src", "capabilities", "page", "installer"):
                shutil.rmtree(self.folder / source.name, ignore_errors=True)
                shutil.copytree(source, self.folder / source.name)
            elif source.is_file() and source.name != "product.json":
                shutil.copy2(source, self.folder / source.name)

        icon = self.project.path(self.project.manifest.icon)
        drawn = self.folder / "icons" / "drawn_from.txt"
        if not drawn.exists() or drawn.read_text() != checksum(icon):
            self._tauri(["icon", str(icon), "--output", "icons"], "icon.log")
            drawn.write_text(checksum(icon))

        updates = self.project.manifest.updates
        product = {
            "backend": self.project.backend_name,
            "updates": updates.address if updates else None,
        }
        _write_if_changed(self.folder / "product.json", json.dumps(product))

    def _build(self, options: list[str], more: dict[str, Any]) -> None:
        """Compile the window with Tauri; `more` is over the configuration of the product."""
        configuration = self.folder / "tauri.product.json"
        configuration.write_text(json.dumps(self._configuration(), indent=2), "utf-8")
        given = ["--config", str(configuration), "--config", json.dumps(more)]
        features = ["--features", "webdriver"] if self.has_webdriver else []
        log = "window_with_webdriver.log" if self.has_webdriver else "window.log"
        self._tauri(["build", *options, *features, *given], log)

    def build_installers(self, is_signed: bool) -> list[Path]:
        """Make what a person opens the first time and what the installed programs download, for
        the system this runs on; answers the files, each signature beside its own."""
        bundle = self.compiled / "release" / "bundle"
        shutil.rmtree(bundle, ignore_errors=True)
        formats = FORMATS.get(sys.platform, "deb,appimage")
        more = {"bundle": {"createUpdaterArtifacts": is_signed}}
        self._build(["--bundles", formats], more)
        return [file for file in sorted(bundle.glob("*/*")) if file.is_file()]

    def build_program(self) -> Path:
        """Compile the window alone, with no installer and nothing beside it; answers its
        executable, in `work/program`."""
        self._build(["--no-bundle"], {"bundle": {"resources": None}})
        ending = ".exe" if sys.platform == "win32" else ""
        name = f"{self.project.file_name}{ending}"
        alone = self.project.work / "program"
        alone.mkdir(exist_ok=True)
        shutil.copy2(self.compiled / "release" / name, alone / name)
        return alone / name
