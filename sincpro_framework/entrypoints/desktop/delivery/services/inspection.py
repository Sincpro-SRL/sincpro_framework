"""A project loaded for real, to know what a pack needs and what would stop it.

Context: it imports the modules of the project, so it runs in a process of its own: `check` may be
asked by one that already has other modules with those names, and a project that ends the process
while it is imported ends only this one.
"""

import sys
import traceback
from collections.abc import Iterator
from importlib.util import decode_source
from pathlib import Path

from sincpro_framework.common.naming import imported_object
from sincpro_framework.data_layer.migrations import Migrations
from sincpro_framework.ddd.criteria.services.written import WrittenModule
from sincpro_framework.entrypoints import export_client_contract
from sincpro_framework.entrypoints.desktop.core.entrypoint.application import (
    DesktopApplication,
)
from sincpro_framework.entrypoints.desktop.core.services.installation import (
    prepare_installation,
)
from sincpro_framework.entrypoints.desktop.delivery.domain.inspection import (
    Inspection,
    PackedFolder,
)
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.services.development import (
    installation_of,
)
from sincpro_framework.entrypoints.entrypoint.gateway import Gateway


def _place(folder: Path) -> Path | None:
    """Where a folder is from the root its modules are imported from; none when it is outside of
    all of them.

    /repository/backend/shop/migrations   ->  shop/migrations
    """
    roots = [Path(root).resolve() for root in sys.path if root]
    places = [folder.relative_to(root) for root in roots if folder.is_relative_to(root)]
    return min(places, key=lambda place: len(place.parts), default=None)


def _migration_problems(migrations: Migrations) -> Iterator[str]:
    """What is wrong with the steps, or with the models they should have left as they are."""
    try:
        migrations.upgrade()
    except Exception as error:
        traceback.print_exc()
        yield f"the migrations do not run on an empty database: {error}"
        return
    yield from migrations.check()


def _folders(migrations: Migrations) -> dict[str, PackedFolder | None]:
    """The folder of the steps of each context, with where it is found when it is packed."""
    found: dict[str, PackedFolder | None] = {}
    for name, context in migrations.contexts.items():
        folder = context.folder.resolve()
        place = _place(folder)
        found[name] = None if place is None else PackedFolder(folder=folder, place=place)
    return found


def _loaded(project: Project, data_folder: Path) -> DesktopApplication:
    """The application of the manifest, with the folders and the settings of a first start."""
    prepare_installation(installation_of(project, data_folder))
    sys.path.insert(0, str(project.path(project.manifest.backend_folder)))
    application = imported_object(project.manifest.backend)
    if not isinstance(application, DesktopApplication):
        raise TypeError(f"it is a {type(application).__name__}, and not a DesktopApplication")
    return application


def _written(backend: Path) -> dict[str, WrittenModule]:
    """What is read from its text at runtime, of every module that was imported and may say it: the
    ones of the project, in `backend`, and the ones that name the framework."""
    found: dict[str, WrittenModule] = {}
    for name, module in sorted(sys.modules.items()):
        file = Path(getattr(module, "__file__", None) or "")
        if file.suffix != ".py" or name.partition(".")[0] in sys.stdlib_module_names:
            continue
        source = file.read_bytes()
        if not file.is_relative_to(backend) and b"sincpro_framework" not in source:
            continue
        written = WrittenModule.of(decode_source(source))
        if written != WrittenModule():
            found[name] = written
    return found


def inspect_project(project: Project, data_folder: Path) -> Inspection:
    """Load the project on `data_folder`, which is empty, and answer what there is.

    1. Its application. One that does not load has nothing more to tell.
    2. The programs it says are always on: the manifest has to bring them.
    3. Its migrations, run from the first one, and the models compared with what they left.
    4. The contract of each bounded context, when the frontend builds its client from them.
    Final: the folders of the steps, every module that was imported, and what of them is read from
    its text.
    """
    try:
        application = _loaded(project, data_folder)
    except Exception as error:
        traceback.print_exc()
        said = f"{project.manifest.backend} does not load: {type(error).__name__}: {error}"
        return Inspection(problems=(said,))

    problems: list[str] = []
    brought = [declared.name for declared in project.manifest.programs]
    problems += [
        f"the application says the program {name!r} is always on, and the manifest does not "
        "declare it under `programs`"
        for name in application.programs
        if name not in brought
    ]
    folders: dict[str, PackedFolder | None] = {}
    if application.migrations is not None:
        problems += _migration_problems(application.migrations)
        folders = _folders(application.migrations)
        problems += [
            f"the migrations of {name} are outside of every folder of modules, so a pack would "
            "not find them: put them beside the code of their context"
            for name, folder in folders.items()
            if folder is None
        ]
    contracts = project.manifest.contract_folder
    if contracts is not None:
        if isinstance(application.gateway, Gateway):
            export_client_contract(application.gateway, project.path(contracts))
        else:
            problems.append(
                "`contract_folder` is written from a gateway, and the application has an ASGI "
                "application of the project: give it the gateway"
            )
    return Inspection(
        problems=tuple(problems),
        migrations=tuple(folder for folder in folders.values() if folder is not None),
        modules=tuple(sorted(name for name in sys.modules if name != "__main__")),
        written=_written(project.path(project.manifest.backend_folder)),
    )
