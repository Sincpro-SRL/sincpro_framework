"""What tenancy puts around every execution of a bus — the one place a use case's declaration is
read: the tenant context resolved and validated, then the use case run as it declared or, declaring
nothing, as its bus says.

    billing.interceptor(sequence=TENANCY_SEQUENCE)(
        TenantInterceptor(billing, resolution, discriminators, WhenUndeclared.ISOLATE, set())
    )

Context: the nearest declaration wins and a use case that declares nothing inherits its caller's;
called alone, it gets what its bus says (`WhenUndeclared`). An isolation inherited from another
bounded context learns what this one partitions. What was decided goes on the use case's span
(`sincpro.tenancy`), as `Tenancy.describe()` says it.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from sincpro_framework.common.naming.registered_name import registered_name
from sincpro_framework.context import use_context
from sincpro_framework.observability import traces
from sincpro_framework.plugins.auth import Identity
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.declaration import TenantDeclaration
from sincpro_framework.plugins.tenancy.domain.discriminator import WhenMissing, WhenUndeclared
from sincpro_framework.plugins.tenancy.services import crossing, fan_out, isolation
from sincpro_framework.plugins.tenancy.services.discrimination import Discriminators
from sincpro_framework.plugins.tenancy.services.resolution import Resolution

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext

UNDECLARED = {
    WhenUndeclared.ISOLATE: "undeclared: isolated by the bus",
    WhenUndeclared.WARN: "undeclared: run as written, watched",
    WhenUndeclared.IGNORE: "undeclared: run as written",
}
"""What a use case that declares nothing gets, called alone — as `describe()` and a span say it."""

INHERITED = "undeclared: as its caller decided"
"""What a use case that declares nothing gets inside an execution that decided already."""


class TenantInterceptor:
    """Runs the use cases of one bus as they declared about tenants — the interceptor itself,
    named after the bus in the build log and the introspection: `Tenancy.interceptor[billing]`.
    """

    def __init__(
        self,
        bounded_context: "BoundedContext",
        resolution: Resolution,
        discriminators: Discriminators,
        when_undeclared: WhenUndeclared,
        warned: set[tuple[str, type]],
    ) -> None:
        self.bounded_context = bounded_context
        self.resolution = resolution
        self.discriminators = discriminators
        self.when_undeclared = when_undeclared
        self.warned = warned
        """The undecided use cases already logged, with the aggregate each touched — shared by
        every bus and generation of one `Tenancy`."""
        self.__qualname__ = f"Tenancy.interceptor[{bounded_context.name}]"
        """What the build log and the introspection call the interceptor."""

    def run_declared(
        self, declared: TenantDeclaration, use_case: str, run: Callable[[], Any]
    ) -> Any:
        """One execution, as its use case declared.

        1. Every tenant: once per tenant, each run as the rest declares.
        2. Across tenants: the tenant filter off, logged.
        3. A tenant required: refused before it runs when none is active.
        4. Isolated: skipped when it skips and no tenant is named; else isolated.
        Final: the use case — no longer watched as its caller is, having declared.
        """
        if declared.each is not None:
            once = replace(declared, each=None)

            def run_once() -> None:
                if self.run_declared(once, use_case, run) is not None:
                    raise exceptions.ProgrammingError(
                        f"{use_case} runs once per tenant and answers nothing; collect an "
                        "answer per tenant with self.tenancy.each(...)"
                    )

            fan_out.each(
                self.resolution,
                run_once,
                concurrency=declared.each,
                status=declared.status,
            )
            return None
        with isolation.unwatched():
            if declared.across is not None:
                with crossing.across_tenants(declared.across):
                    return run()
            if declared.required:
                self.resolution.require(use_context(), use_case)
            if declared.isolated is None:
                return run()
            if isolation.skips(declared.isolated):
                return None
            with isolation.isolated_in(
                self.resolution, self.discriminators, declared.isolated
            ):
                return run()

    def run_undeclared(self, use_case: str, run: Callable[[], Any]) -> Any:
        """One execution of a use case that declared nothing: inside an execution that decided
        already, it inherits that; alone, it is what the bus says — isolated (refused only when it
        touches something partitioned with no tenant), watched, or left as written."""
        if isolation.decided():
            traces.annotate({"sincpro.tenancy": INHERITED})
            return run()
        traces.annotate({"sincpro.tenancy": UNDECLARED[self.when_undeclared]})
        if self.when_undeclared is WhenUndeclared.IGNORE:
            return run()
        if self.when_undeclared is WhenUndeclared.ISOLATE:
            with isolation.isolated_in(
                self.resolution, self.discriminators, WhenMissing.RAISE, up_front=False
            ):
                return run()
        with isolation.watched(self.discriminators, use_case, self.warned):
            return run()

    def _resolve(
        self, command: type, context: Any, identity: Identity | None, entering: bool
    ) -> None:
        """Context: a tenant the caller may not use is refused — unless the use case names its
        own tenants (across them, once per tenant): then it runs without it."""
        try:
            self.resolution.resolved(context, identity=identity, entering=entering)
        except exceptions.TenantNotAllowed as refusal:
            declared = TenantDeclaration.of(self.bounded_context.handler_of(command))
            if declared is None or (declared.across is None and declared.each is None):
                raise
            self.resolution.dropped(context, refusal)

    def select(self, command: type, identity: Identity, context: Any) -> str | None:
        """The tenant `identity` acts in when it runs `command` — auth's `TenantSelection`: what
        the guard asks before it decides, so a permission is judged where the call works."""
        self._resolve(command, context, identity, False)
        return self.resolution.chosen(context)

    def __call__(self, dto: Any, call_next: Callable[[Any], Any]) -> Any:
        """One execution of the bus.

        1. The tenant context resolved and validated — done already when a guard asked for it.
        2. An isolation inherited from another bounded context learns what this one partitions.
        3. Declared: run as the use case declared, what it declared on its span.
        Final: undeclared — inherited inside an execution that decided, else as the bus says.
        """
        use_case = registered_name(type(dto), self.bounded_context.name)
        declared = TenantDeclaration.of(self.bounded_context.handler_of(type(dto)))
        self._resolve(type(dto), use_context(), None, True)
        with isolation.extended(self.discriminators):
            if declared is not None:
                traces.annotate({"sincpro.tenancy": str(declared)})
                return self.run_declared(declared, use_case, lambda: call_next(dto))
            return self.run_undeclared(use_case, lambda: call_next(dto))
