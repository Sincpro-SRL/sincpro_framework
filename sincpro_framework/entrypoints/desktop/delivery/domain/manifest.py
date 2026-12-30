"""`desktop.build.yml`: what a program is made of, and what it is called.

    name: Example POS
    identifier: com.example.pos
    icon: icon.png
    backend: desktop:application
    backend_folder: backend
    frontend_folder: web
    frontend_output: web/dist
    minimum_system: { windows: "10.0.17763", macos: "14.0" }
    updates:
      address: https://downloads.example.com/pos
      public_key: update.key.pub

Every path is written from the folder of the manifest. The version is not here: it is the one of
the Python project.
"""

from pathlib import Path
from typing import Annotated, ClassVar

from pydantic import ConfigDict, Field, StringConstraints

from sincpro_framework.settings import SincproConfig

type SystemVersion = Annotated[str, StringConstraints(pattern=r"^\d+(\.\d+)*$")]
"""A version of an operating system: `14.0`, `10.0.17763`."""


class ManifestSection(SincproConfig):
    """A part of the manifest. A key nobody reads is refused: it is a mistake that would be found on
    the machine of a customer."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class MinimumSystem(ManifestSection):
    """The oldest system of each kind the program opens on. `build` reads every packed file and
    refuses one that asks for more; an older machine is not offered this version."""

    windows: SystemVersion = "10.0.17763"
    macos: SystemVersion = "14.0"


class Updates(ManifestSection):
    """Where the installed programs look for the next version."""

    address: str = Field(pattern=r"^(https://|http://(127\.0\.0\.1|localhost)[:/]).*[^/]$")
    """The folder `release` files are uploaded to, over HTTPS; this same machine, to try it."""
    public_key: Path
    """The public half of the key that signs the packages. The other half is a secret of the CI."""


class DeclaredProgram(ManifestSection):
    """A program in another language the package brings."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    path: Path
    """The executable, built before; on Windows its `.exe` may be left out."""


class Manifest(ManifestSection):
    """What is packed, and what it is called."""

    name: str = Field(pattern=r"^\w[\w .-]*$")
    """What the person sees: the name of the window, of the icon and of the folder."""
    identifier: str = Field(pattern=r"^[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$")
    """`com.example.pos`: names the folder of the data, so it never changes."""
    icon: Path
    """A square image, a PNG of 1024 pixels or an SVG: every size of every system comes from it."""
    backend: str = Field(pattern=r"^[\w.]+:\w+$")
    """`module:name` of the `DesktopApplication`."""
    backend_folder: Path
    """The folder the modules of the backend are imported from."""
    frontend_folder: Path
    frontend_output: Path
    """The folder with the built screens, an `index.html` among them."""
    frontend_command: str = "npm run build"
    """What builds the screens, run in their folder."""
    contract_folder: Path | None = None
    """Where the contract of each bounded context is written before the screens are built, for the
    generator of their client."""
    settings: Path | None = None
    """The project's own sections of `desktop.yml`, with their comments, as a customer gets them."""
    backend_files: tuple[Path, ...] = ()
    """Files and folders of the backend that are not Python: a template, a certificate."""
    collected_packages: tuple[str, ...] = ()
    """Installed packages whose files travel whole, because they are looked for by name."""
    minimum_system: MinimumSystem = MinimumSystem()
    updates: Updates | None = None
    """None: every new version is installed by hand."""
    brings_webview: bool = False
    """The Windows installer carries WebView2, some 180 MB more, for machines that never had
    internet. Windows 10 and 11 have it."""
    programs: tuple[DeclaredProgram, ...] = ()
    tests: Path | None = None
    """The tests that open the window: `test` runs them with pytest on the packed program, before
    it reaches anybody."""
