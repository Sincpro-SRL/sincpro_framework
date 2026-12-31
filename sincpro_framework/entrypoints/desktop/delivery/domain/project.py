"""The project a program is built from, and where each thing of its build is."""

import re
import unicodedata
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain.installation import ProgramFacts
from sincpro_framework.entrypoints.desktop.delivery.domain.manifest import Manifest
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class Project(ImmutableDataTransferObject):
    """A repository with a manifest.

    dist/desktop/
    ├── work/               what the tools leave, for the next build to be fast
    ├── program/            what a customer gets installed: backend/, web/ and programs/
    └── packages/4.0.0/     the installers, the updates, and what is known of them
    """

    folder: Path
    manifest: Manifest
    version: str
    """As installers write it: `4.0.0-rc.1`."""
    requirements: tuple[str, ...] = ()
    """The packages its `pyproject.toml` asks for. None when it does not say: what is installed is
    packed."""

    def path(self, written: Path) -> Path:
        """Where a path of the manifest is."""
        return self.folder / written

    @property
    def work(self) -> Path:
        """What a build may use again. Deleting it costs time and nothing else."""
        return self.folder / "dist" / "desktop" / "work"

    @property
    def program(self) -> Path:
        """What is installed beside the window."""
        return self.folder / "dist" / "desktop" / "program"

    @property
    def packages(self) -> Path:
        """What reaches a customer, a folder for each version."""
        return self.folder / "dist" / "desktop" / "packages"

    @property
    def file_name(self) -> str:
        """The name of the product as a file of any system has it, or the last word of its
        identifier when it has no such letters.

            Facturación Fácil   ->  facturacion-facil
            会計                ->  shop, of com.example.shop
        """
        letters = unicodedata.normalize("NFKD", self.manifest.name).encode("ascii", "ignore")
        plain = re.sub(r"[^a-z0-9]+", "-", letters.decode().lower()).strip("-")
        return plain or self.manifest.identifier.rpartition(".")[2]

    @property
    def backend_name(self) -> str:
        """The executable of the backend. Not the one of the window: the Windows installer closes
        whatever has that name."""
        return f"{self.file_name}-backend"

    @property
    def facts(self) -> ProgramFacts:
        """What the installed program knows of itself."""
        return ProgramFacts(
            name=self.manifest.name,
            identifier=self.manifest.identifier,
            version=self.version,
            backend=self.manifest.backend,
            programs=tuple(program.name for program in self.manifest.programs),
        )
