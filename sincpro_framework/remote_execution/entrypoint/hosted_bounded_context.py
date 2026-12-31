"""`HostedBoundedContextMixin`: what a `BoundedContext` mixes in to stand for a bounded context
another service hosts — a reference that forwards every call — or to host its own for other
services.

Context: the context map (`hosted_by` in the settings) is read when the bus is created; a bus a
process serves (`run_here`) runs here whatever the map says.
"""

import threading
from dataclasses import replace
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Literal,
    Mapping,
    cast,
    get_type_hints,
    overload,
)

from pydantic import ValidationError
from sincpro_log.logger import LoggerProxy

from sincpro_framework.common.naming import registered_name
from sincpro_framework.common.serialization import rebuilt
from sincpro_framework.common.units import in_a_unit_of_work
from sincpro_framework.context import context_executions, context_scopes
from sincpro_framework.infrastructure.circuit_breaker import CircuitBreaker, CircuitOpen
from sincpro_framework.observability.api import Observability
from sincpro_framework.remote_execution.domain import exceptions
from sincpro_framework.remote_execution.domain.address import HostedAt, HostTls
from sincpro_framework.remote_execution.domain.payload import Payload
from sincpro_framework.remote_execution.entrypoint.hosts import (
    Attach,
    OpenHost,
    serve_bounded_contexts,
)
from sincpro_framework.remote_execution.infrastructure.configuration import configured_host
from sincpro_framework.remote_execution.services.transports import (
    circuit_breaker_for,
    transport_for,
)


class HostedBoundedContextMixin:
    """What a `BoundedContext` adds to be reached where it is hosted, or to host it."""

    _registrations: list[Callable[[Any], Any]]
    handler_of: Callable[[type], "type | None"]
    observability: Observability

    if TYPE_CHECKING:

        @property
        def name(self) -> str: ...

        @property
        def logger(self) -> LoggerProxy: ...

        @property
        def dto_registry(self) -> Mapping[str, type]: ...

    def _reach_at(self, hosted_at: HostedAt) -> None:
        """Point this bus at the service hosting it — said once in the logs, so a process's start
        shows every bounded context it reaches elsewhere."""
        self._hosted_at = hosted_at
        self.logger.info(
            f"{self.name} is hosted at {hosted_at}: this bus forwards every call"
        )

    def _init_hosting(self, name: str) -> None:
        """Run here, no circuit breaker said — and pointed at its host when the context map of this
        process's configuration (`configured_host`) names one for the bounded context `name`, so
        a reference needs no code to forward."""
        self._hosted_at: HostedAt | None = None
        """Where another service hosts this bounded context — the context map, or `hosted_by`."""
        self._runs_here: bool = False
        """Run in this process whatever the map says — it serves the bounded context
        (`run_here`)."""
        self._circuit_breaker: CircuitBreaker | bool | None = None
        """What `hosted_by(circuit_breaker=...)` said: a circuit breaker of the project's, the address's own one
        (`True`), none (`False`) — or nothing (`None`): the address decides."""
        self._warned_outside_unit: set[type] = set()
        """The DTOs already warned about, sent from inside a unit of work — each one once."""
        self._observing = False
        """Whether this bus's observability is up — a reference is never built, so its first
        call brings it up instead."""
        self._observing_lock = threading.Lock()
        configured = configured_host(name)
        if configured is not None:
            self._reach_at(configured)

    def _declared_response(self, dto_type: type) -> Any:
        """What the handler of `dto_type` declares it answers — `None` when it declares nothing
        a value can be rebuilt as (`Any`)."""
        handler = self.handler_of(dto_type)
        declared = None if handler is None else get_type_hints(handler.execute).get("return")
        return None if declared is Any else declared

    def _guarding(self, hosted_at: HostedAt) -> CircuitBreaker | None:
        """The circuit a call goes through: the one `hosted_by` was handed, the address's own when
        `hosted_by(circuit_breaker=True)`, none when `circuit_breaker=False` — else what the address says
        (`circuit_breaker=on`), and none by default."""
        match self._circuit_breaker:
            case CircuitBreaker():
                return self._circuit_breaker
            case True:
                return circuit_breaker_for(replace(hosted_at, circuit_breaker=True))
            case False:
                return None
            case _:
                return circuit_breaker_for(hosted_at)

    def _forwarded(
        self, hosted_at: HostedAt, dto: Any, context: Mapping[str, Any]
    ) -> Payload:
        """The call sent where the bounded context is hosted — through its circuit breaker, when
        it has one: while the service goes on not answering, `BoundedContextUnavailable` at
        once, with the seconds left as its `retry_after`, instead of every call waiting out the
        deadline.

        Context: admitted apart from the call, so only this circuit's refusal becomes
        `BoundedContextUnavailable` — a `CircuitOpen` the hosting service raised is its answer,
        and arrives as itself.
        """
        transport = transport_for(hosted_at)
        breaker = self._guarding(hosted_at)
        if breaker is None:
            return transport.execute(self.name, dto, context)
        try:
            admission = breaker.admit()
        except CircuitOpen as refused:
            unavailable = exceptions.BoundedContextUnavailable(
                f"{self.name} at {hosted_at.address}: {refused}"
            )
            unavailable.retry_after = refused.retry_after
            raise unavailable from refused
        try:
            answer = transport.execute(self.name, dto, context)
        except BaseException as error:
            breaker.settle(admission, error)
            raise
        breaker.settle(admission, None)
        return answer

    def _executed_where_hosted(self, dto: Any, return_type: Any) -> Any:
        """The DTO executed by the service hosting this bounded context, answered as
        `return_type` — or the response its handler here declares, or the class this bus
        registers under the answer's identity; its JSON values when none of them says.

        Context: it is handed the flow of the execution calling it (`context_scopes.flow`) —
        caused by that execution and in its flow (`handed_on`). The process, the global and a
        bounded context's level stay: the hosting service reads its own.

        The call is a span of its own here (`sincpro.layer="remote"`, where it went, its
        outcome — an answer that does not fit included), the parent of the host's; the first
        call brings this bus's observability up, since a reference is never built: a trace shows the wait, and what the host never
        answered, on the caller's side too. The failure is reported where it happened — the
        host — so here it is only judged on the span.

        Sent from inside a unit of work, it is warned about once per DTO: in this process the
        same call would join that unit and commit or roll back with it; on another service it
        commits on its own, whatever the unit does after.
        """
        hosted_at = self._hosted_at
        if hosted_at is None:
            raise exceptions.SincproFrameworkNotBuilt(
                f"'{self.name}' is not hosted by another service"
            )
        if in_a_unit_of_work() and type(dto) not in self._warned_outside_unit:
            self._warned_outside_unit.add(type(dto))
            self.logger.warning(
                f"{type(dto).__name__} is sent to {self.name} at {hosted_at.address} from inside "
                "a unit of work: it does not join it — what it writes there commits on its own, "
                "and a rollback here does not undo it. Send it after the commit, or as an event "
                "stored with the change (publish_on_commit)"
            )
        if not self._observing:
            with self._observing_lock:
                if not self._observing:
                    self.observability.start(self.logger)
                    self._observing = True
        context = context_executions.handed_on(context_scopes.flow())
        with self.observability.span(
            type(dto).__name__, "remote", registered_name(type(dto), self.name)
        ) as span:
            self.observability.annotate(span, {"sincpro.hosted_at": str(hosted_at)})
            try:
                answer = self._forwarded(hosted_at, dto, context)
                response = (
                    return_type
                    if return_type is not None
                    else self._declared_response(type(dto))
                    or self.dto_registry.get(answer.type)
                )
                try:
                    return rebuilt(answer.data, response)
                except ValidationError as error:
                    raise exceptions.DTODoesNotFit(
                        f"the answer of {self.name} at {hosted_at.address}", error
                    ) from None
            except Exception as error:
                self.observability.annotate(span, self.observability.judged(error))
                raise

    @property
    def hosted_at(self) -> HostedAt | None:
        """Where the context map — or `hosted_by` — hosts this bounded context; `None` when
        nothing places it elsewhere."""
        return self._hosted_at

    @property
    def is_reference(self) -> bool:
        """Whether this bus is a reference to a bounded context another service hosts: a client
        with the face of the bus — never built here, no Feature instantiated, no dependency
        resolved — that forwards every call. A bounded context this process runs (`run_here`)
        never is one."""
        return self._hosted_at is not None and not self._runs_here

    def run_here(self) -> None:
        """Run this bounded context in this process, whatever the context map says — what
        serving it does (`serve`, an open host), so a service whose map names itself never calls
        itself.
        """
        if not self._runs_here:
            self._runs_here = True
            self._registrations.append(lambda bounded_context: bounded_context.run_here())

    def hosted_by(
        self, address: HostedAt | str, circuit_breaker: CircuitBreaker | bool | None = None
    ) -> None:
        """Execute every DTO of this bounded context on the service at `address` — what the
        context map says, in code: a URL, or the typed address — and, when `circuit` says, stop
        calling it while it does not answer.

            billing.hosted_by("grpc://10.0.0.5:50051?timeout=5")
            billing.hosted_by(HostedAt(Scheme.HTTPS, "billing-service:443", timeout=5))
            billing.hosted_by("grpc://b:50051", circuit_breaker=True)                   the address's own
            billing.hosted_by("grpc://b:50051", circuit_breaker=CircuitBreaker("billing", failures=3))

        `circuit_breaker` wins over what the address says (`?circuit_breaker=on`): `True` its own circuit,
        `False` none, a `CircuitBreaker` that one; left out, the address decides — none by default. An
        address no wire reaches is refused here (`InvalidAddress`), saying what to write.

        See `docs/entrypoints/remote-contexts.md`, `docs/application_components/reliability/circuit-breaker.md`.
        """
        self._reach_at(HostedAt.of(address))
        self._circuit_breaker = circuit_breaker
        self._registrations.append(
            lambda bounded_context: bounded_context.hosted_by(address, circuit_breaker)
        )

    @overload
    def serve(
        self,
        address: str,
        attach: Literal[Attach.FOREGROUND] = Attach.FOREGROUND,
        tls: HostTls | None = None,
    ) -> None: ...

    @overload
    def serve(
        self,
        address: str,
        attach: Literal[Attach.THREAD, Attach.PROCESS],
        tls: HostTls | None = None,
    ) -> OpenHost: ...

    def serve(
        self, address: str, attach: Attach = Attach.FOREGROUND, tls: HostTls | None = None
    ) -> OpenHost | None:
        """Host this bounded context for other services at `address` — `host:port`, `:0` for a
        free port — over gRPC.

            billing.serve("0.0.0.0:50051")                           its own deployment: blocks
            host = billing.serve("0.0.0.0:50051", Attach.THREAD)     beside a REST API
            host = billing.serve("0.0.0.0:50051", Attach.PROCESS)    a subprocess of its own
            billing.serve("0.0.0.0:50051", tls=HostTls("b.pem", "b.key"))  over TLS: grpcs://
            host.stop()

        Several at once: `serve_bounded_contexts([billing, catalog], address, attach)`.
        """
        hosted = [cast(Any, self)]
        if attach == Attach.FOREGROUND:
            serve_bounded_contexts(hosted, address, Attach.FOREGROUND, tls)
            return None
        if attach == Attach.THREAD:
            return serve_bounded_contexts(hosted, address, Attach.THREAD, tls)
        return serve_bounded_contexts(hosted, address, Attach.PROCESS, tls)
