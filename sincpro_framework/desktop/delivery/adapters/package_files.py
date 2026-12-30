"""`packages/`: what reaches a customer, a folder for each version, and the file of each channel.

packages/
├── stable.json                          what the installed programs read
├── beta.json
└── 4.0.0/
    ├── release.json                     the same, for who wants this version and no other
    ├── darwin-aarch64.json              what `build` and `test` know: nobody downloads it
    ├── example-shop-4.0.0-darwin-aarch64.dmg
    └── example-shop-4.0.0-darwin-aarch64.app.tar.gz
"""

import json
from pathlib import Path
from typing import Any

from sincpro_framework.desktop.delivery.domain.built_package import BuiltPackage

RELEASE = "release.json"


class PackageFiles:
    """The folder of the packages of a project."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def of(self, version: str) -> Path:
        """The folder of a version."""
        return self.folder / version

    def write(self, package: BuiltPackage) -> None:
        """Say what is known of the files of a system."""
        record = self.of(package.version) / f"{package.platform}.json"
        record.write_text(package.model_dump_json(indent=2), encoding="utf-8")

    def read(self, version: str) -> list[BuiltPackage]:
        """The packages of a version, one for each system it was built on."""
        return [
            BuiltPackage.model_validate_json(record.read_bytes())
            for record in sorted(self.of(version).glob("*.json"))
            if record.name != RELEASE
        ]

    def publish(self, version: str, channel: str, published: dict[str, Any]) -> list[Path]:
        """Write what the installed programs read, the file of the channel last."""
        content = json.dumps(published, indent=2, ensure_ascii=False)
        files = [self.of(version) / RELEASE, self.folder / f"{channel}.json"]
        for file in files:
            file.write_text(content, encoding="utf-8")
        return files
