"""What every step of an interaction carries: the session it is about, and the version it read."""

from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly


class InteractionCommand(DataTransferObject):
    """A step that may write the session. `id` is absent only on `start`. `version` is the one
    the caller read; a write without it is refused, and a write of an older one loses."""

    id: str | None = None
    version: int | None = None


class HeartbeatCall(InteractionCommand):
    """The generated `heartbeat`: which client is here, and a short token of what it is doing."""

    client_id: str
    says: str = ""


class InteractionQuery(ReadOnly):
    """A step that does not write the session: `read` and `presence`. A wire publishes it as a
    read."""

    id: str | None = None
    version: int | None = None
