"""Where this process's configuration hosts each bounded context — the conf file's `context_map`,
with the environment's `SINCPRO_CONTEXT_MAP` winning for each one.

    configured_host("billing")    →  HostedAt(Scheme.GRPC, "billing-service:50051", 5.0)   or None

Context: a bounded context runs here unless this process's configuration says otherwise. Each deployment
names only what *it* reaches elsewhere — the service hosting `billing` does not name it, so its
server, its workers and its crons all run it. The environment is read whether or not the project's
own conf file declares `$ENV:SINCPRO_CONTEXT_MAP`: a deployment that sets it is never ignored. An
address no wire reaches is refused naming where it is written, `context_map.0.at` or the variable.
"""

import os
from functools import lru_cache

from sincpro_framework.remote_execution.domain import exceptions
from sincpro_framework.remote_execution.domain.address import HostedAt
from sincpro_framework.settings import BoundedContextAddress, framework_settings

CONTEXT_MAP_ENV = "SINCPRO_CONTEXT_MAP"


@lru_cache(maxsize=1)
def _configured(
    from_file: tuple[BoundedContextAddress, ...], from_environment: str | None
) -> dict[str, HostedAt]:
    """The address of each bounded context — the conf file's entries, then the environment's, the
    later winning."""
    hosted: dict[str, HostedAt] = {}
    where = CONTEXT_MAP_ENV
    try:
        overriding = HostedAt.parse_all(from_environment or "")
        for number, entry in enumerate(from_file):
            where = f"context_map.{number}.at"
            hosted[entry.bounded_context] = HostedAt.parse(entry.at)
    except exceptions.InvalidAddress as error:
        raise exceptions.InvalidAddress(f"{where}: {error}") from None
    return hosted | overriding


def configured_host(bounded_context: str) -> HostedAt | None:
    """Where this process's configuration hosts `bounded_context` — the conf file's
    `context_map`, with `SINCPRO_CONTEXT_MAP` winning — or `None` when it runs here."""
    from_environment = (
        os.environ.get(CONTEXT_MAP_ENV) or framework_settings.context_map_override
    )
    return _configured(tuple(framework_settings.context_map), from_environment).get(
        bounded_context
    )
