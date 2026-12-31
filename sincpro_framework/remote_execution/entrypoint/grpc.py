"""The gRPC Open Host: `/sincpro.Contexts/Execute`, answering what `grpc://` addresses send.

    billing.serve("0.0.0.0:50051")                      # its own server: the open host and health
    open_host([billing]).mount(server)                  # or on a server of the caller's, on purpose

Context: the internal door — the project's own services reaching a bounded context that runs
here. It is never mounted as a side effect: a public `GrpcGateway` publishes its declared
surface only, and a deployment that wants both on one port mounts this one explicitly. The
execution is the one both Open Hosts share (`services.hosted_execution.execute_hosted`); the
wire is the caller's (`adapters.grpc`).
"""

from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sincpro_framework.infrastructure.transport.grpc import (
    TRACE_HEADERS,
    grpc,
    health_handler,
    server,
)
from sincpro_framework.observability import process
from sincpro_framework.plugins.auth import Credentials
from sincpro_framework.remote_execution.adapters.grpc import (
    ACCEPTED_HEADER,
    BOUNDED_CONTEXT_HEADER,
    ERROR_DETAILS,
    ERROR_KIND,
    ERROR_MODULE,
    METHOD,
    SERVICE,
    chunks_of,
)
from sincpro_framework.remote_execution.domain import exceptions
from sincpro_framework.remote_execution.domain.failure_codec import FailureCodec
from sincpro_framework.remote_execution.services.hosted_execution import execute_hosted
from sincpro_framework.sincpro_logger import logger

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


def open_host_handler(bounded_contexts: "Mapping[str, BoundedContext]") -> Any:
    """`/sincpro.Contexts/Execute` for `bounded_contexts`, keyed by their names.

        server.add_generic_rpc_handlers((open_host_handler({"billing": billing}),))
        <call, sp-bounded-context "billing", a CommandPay>  ->  the answer, in chunks
        <call, sp-bounded-context "sales">                  ->  aborted NOT_FOUND

    1. `execute`, the stream-stream method for one call:
       1.1 `sp-accepted` sent first, before the DTO is read;
       1.2 the bounded context, trace and credentials from the metadata; the chunks joined and run
           (`execute_hosted`);
       1.3 a bounded context not hosted: aborted NOT_FOUND;
       1.4 any other failure: its module, class and details as trailing metadata, aborted
           UNKNOWN — logged unless already reported;
       1.5 the answer in chunks.
    Final: a generic handler serving it at `sincpro.Contexts/Execute`.
    """

    def execute(requests: Iterator[bytes], call: Any) -> Iterator[bytes]:
        """One call from a calling service, answered as a stream of chunks.

        1. `sp-accepted` sent first, before the DTO is read — a call lost after it may have
           run, and the caller says so (`BoundedContextOutcomeUnknown`).
        2. The bounded context from the metadata, the chunks joined into the message, the trace
           and the credentials taken from the metadata; executed (`execute_hosted`).
        3. `BoundedContextNotHosted`: aborted `NOT_FOUND`.
        4. Any other failure: logged unless already reported, its module, class and details as
           trailing metadata, aborted `UNKNOWN` — the caller raises it as itself.
        Final: the answer's message in `CHUNK_SIZE` chunks.
        """
        call.send_initial_metadata(((ACCEPTED_HEADER, "1"),))
        metadata = call.invocation_metadata()
        name = (
            next((value for key, value in metadata if key == BOUNDED_CONTEXT_HEADER), None)
            or ""
        )
        answer = b""
        try:
            answer = execute_hosted(
                bounded_contexts,
                name,
                b"".join(requests),
                {key: value for key, value in metadata if key in TRACE_HEADERS},
                Credentials.from_headers("service", metadata),
            )
        except exceptions.BoundedContextNotHosted as error:
            call.abort(grpc.StatusCode.NOT_FOUND, str(error))
        except Exception as error:
            if not process.was_reported(error):
                logger.exception("execution for a calling service failed on %s", name)
            call.set_trailing_metadata(
                (
                    (ERROR_MODULE, type(error).__module__),
                    (ERROR_KIND, type(error).__qualname__),
                    (ERROR_DETAILS, FailureCodec.details(error)),
                )
            )
            call.abort(grpc.StatusCode.UNKNOWN, str(error))
        yield from chunks_of(answer)

    return grpc.method_handlers_generic_handler(
        SERVICE, {METHOD: grpc.stream_stream_rpc_method_handler(execute)}
    )


class OpenHostDoor:
    """The internal door for `bounded_contexts`, to mount on a gRPC server — its own, or one
    shared with a public gateway on purpose. The bounded contexts it hosts run in this process,
    whatever the context map says."""

    def __init__(
        self, bounded_contexts: "Sequence[BoundedContext] | Mapping[str, BoundedContext]"
    ) -> None:
        """The bounded contexts by name — as given, or each under its own name — each told to
        run in this process (`run_here`), whatever the context map says — a service whose map
        names itself never calls itself."""
        self.bounded_contexts: "dict[str, BoundedContext]" = (
            dict(bounded_contexts)
            if isinstance(bounded_contexts, Mapping)
            else {one.name: one for one in bounded_contexts}
        )
        for bounded_context in self.bounded_contexts.values():
            bounded_context.run_here()

    def is_ready(self) -> bool:
        """Whether every bounded context it hosts is ready — what the health service answers."""
        return all(one.is_ready for one in self.bounded_contexts.values())

    def handlers(self, health: bool = True) -> tuple[Any, ...]:
        """`sincpro.Contexts/Execute` and, with `health`, `grpc.health.v1.Health` for it.

            OpenHostDoor([billing]).handlers()              ->  (<Execute>, <Health>)
            OpenHostDoor([billing]).handlers(health=False)  ->  (<Execute>,)

        Without `grpcio-health-checking` there is no health handler to add.
        """
        found: list[Any] = [open_host_handler(self.bounded_contexts)]
        probe = health_handler([SERVICE], self.is_ready) if health else None
        if probe is not None:
            found.append(probe)
        return tuple(found)

    def mount(self, server: Any, health: bool = False) -> Any:
        """Add the door to `server` — without its own health service by default, the server
        having one already when it is a gateway's."""
        server.add_generic_rpc_handlers(self.handlers(health=health))
        return server

    def server(self, max_workers: int = 10) -> Any:
        """A server of its own: the door and its health, nothing else — no public method, no
        introspection, no reflection. Not started, no port.

        Context: its port is its own. gRPC shares one by default (`SO_REUSEPORT`), and two hosts
        on one port would each be handed some of the connections meant for the other."""
        for bounded_context in self.bounded_contexts.values():
            bounded_context.build_root_bus()
        return self.mount(
            server(max_workers, options=[("grpc.so_reuseport", 0)]), health=True
        )


def open_host(
    bounded_contexts: "Sequence[BoundedContext] | Mapping[str, BoundedContext]",
) -> OpenHostDoor:
    """The internal door for `bounded_contexts` — see `OpenHostDoor`."""
    return OpenHostDoor(bounded_contexts)
