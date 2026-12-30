"""What a project declares to be a program of its own on a customer's machine."""

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sincpro_framework.data_layer.migrations import Migrations
from sincpro_framework.entrypoints import Loop
from sincpro_framework.entrypoints.desktop.core.adapters.local_application import (
    LocalApplication,
)
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.installation import Installation
from sincpro_framework.entrypoints.desktop.core.services.backend import Backend
from sincpro_framework.entrypoints.entrypoint.gateway import Gateway

if TYPE_CHECKING:
    from sincpro_framework.data_layer.object_storage import ObjectStorage


class DesktopApplication:
    """An application whose backend, screens and data live on one machine.

        gateway = FastApiGateway([sales, contacts])
        migrations = Migrations([sales_migrations, contacts_migrations])

        application = DesktopApplication(gateway=gateway, migrations=migrations)

    The manifest names it — `backend: desktop:application` — and the framework starts it: folders,
    settings and logs before the project's modules are loaded; then the copy of the data, its
    migrations, the loops and the programs; and last the API, at `/api`, with the screens.
    """

    def __init__(
        self,
        gateway: Any,
        migrations: Migrations | None = None,
        loops: Sequence[Loop] = (),
        programs: Sequence[str] = (),
        retained_copies: int = 3,
        files: "ObjectStorage | None" = None,
    ) -> None:
        """Declare it; nothing starts here.

        `gateway` is a gateway with an `app()` or an ASGI application of the project. Without
        `migrations` the product has no database of its own. `loops` run while it is open, a `Poll`
        that sends what waited for the internet. `programs` are the ones of the manifest that are
        always on. The databases as they were before the last `retained_copies` updates stay.
        `files` stores the photos and the documents of its records, that the gateway serves:
        `ObjectStorage(LocalObjectStore(desktop_folders().files), secrets.token_hex())`.
        """
        if files is not None and not isinstance(gateway, Gateway):
            raise exceptions.ProgrammingError(
                "`files` are served by a gateway, and this is an application of the project: it "
                "serves its own"
            )
        self.gateway = gateway
        self.migrations = migrations
        self.loops = loops
        self.programs = programs
        self.retained_copies = retained_copies
        self.files = files

    def _api(self) -> Any:
        """The project's ASGI application; a gateway builds it, with its buses, when asked."""
        if not isinstance(self.gateway, Gateway):
            return self.gateway
        serving: Any = self.gateway  # each wire that serves HTTP has an `app()` of its own
        return serving.app() if self.files is None else serving.app(files=self.files)

    def app(self, screens: Path | str | None = None, key: str | None = None) -> Any:
        """The ASGI application, for a project that serves it its own way: its API at `/api` and
        the `screens`. With no `key` it asks nothing of who calls it."""
        return LocalApplication(self._api(), screens, key)

    def backend(self, installation: Installation) -> Backend:
        """The one that opens and closes this application, on the machine `installation` says."""
        return Backend(
            installation,
            self._api,
            self.migrations,
            self.loops,
            self.programs,
            self.retained_copies,
        )
