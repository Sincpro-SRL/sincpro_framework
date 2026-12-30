"""The packages of every system offered to the installed programs."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from sincpro_framework.entrypoints.desktop.core.domain.settings import Channel
from sincpro_framework.entrypoints.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.built_package import BuiltPackage
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.checksums import checksum


def _problems(package: BuiltPackage, folder: Path, allows_untested: bool) -> Iterator[str]:
    """Why a package is not ready to reach a customer."""
    said = f"{package.version} for {package.platform}"
    if package.is_draft:
        yield f"{said} is a draft: build it without `--draft`"
    elif package.has_webdriver:
        yield f"{said} is for tests: any program of the machine could drive its window"
    elif not package.updates:
        yield f"{said} has nothing signed for the installed programs: build it again"
    for name, built in package.checksums.items():
        file = folder / name
        if not file.exists():
            yield f"{said}: {name} is not there"
        elif checksum(file) != built:
            yield f"{said}: {name} is not the one that was built"
    if not package.is_tested and not allows_untested:
        yield f"{said} was not tested: run `test` where it was built"


def release(
    project: Project,
    channel: Channel,
    version: str | None = None,
    notes: str | None = None,
    allows_untested: bool = False,
) -> list[Path]:
    """Offer a version, this one unless another is said, on `channel`; answers the files to
    upload, in the order to do it.

    1. Its packages, one for each system it was built on, brought to `packages/<version>/`.
    2. Each as it was built and tested; anything else is refused, with every reason.
    Final: `release.json` beside them, and the file of the channel. That one goes last: with it, the
    installed programs find the version, and every package has to be up.

    Offering an older version again withdraws the later one: who did not install it is not offered
    it any more. Passing one from `beta` to `stable` builds nothing: it is the same packages.
    """
    updates = project.manifest.updates
    if updates is None:
        raise exceptions.DeliveryRefused(
            "the manifest has no `updates`: every version is installed by hand, from its installer"
        )
    offered = version or project.version
    packages = PackageFiles(project.packages)
    built, folder = packages.read(offered), packages.of(offered)
    if not built:
        raise exceptions.DeliveryRefused(f"{folder} has no package: build {offered} first")
    problems = [said for one in built for said in _problems(one, folder, allows_untested)]
    if problems:
        raise exceptions.DeliveryRefused("\n".join(problems))

    platforms = {
        name: {
            "url": f"{updates.address}/{offered}/{quote(signed.file)}",
            "signature": signed.signature,
        }
        for one in built
        for name, signed in one.updates.items()
    }
    published = {
        "version": offered,
        "notes": notes,
        "pub_date": datetime.now(UTC).isoformat(timespec="seconds"),
        "minimum_system": project.manifest.minimum_system.model_dump(),
        "platforms": platforms,
    }
    files = [folder / name for one in built for name in one.checksums]
    return [*files, *packages.publish(offered, channel, published)]
