"""`TestEnvironmentServer`: the test environment, for tests written in another process or in another
language — over HTTP, on a thread and a port of its own, apart from what the application serves.

    # payments/entrypoints/test_environment.py — what a test run starts; production never imports it
    server = TestEnvironmentServer(environment, "payments")

    if __name__ == "__main__":
        server.serve(app)        # a web application, and the test environment beside it

        server.start()           # anything else: returns once it answers
        run_worker()             # the application as always: gRPC, a queue, a cron

    python -m sincpro_framework.test_environment generate-client payments.entrypoints.test_environment:server \\
        --language typescript --output tests/clients

Context: a test drives the application through its own entrypoint, as a user does, and prepares and
checks it through this one. Two doors, because they are two things: what the service offers its
clients, and what its tests may touch. A service with no HTTP at all — a worker, a cron — is tested
the same way. It speaks JSON over HTTP because every language, every CI and every browser speaks it
with what it has.
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.entrypoint.environment import TestEnvironment
from sincpro_framework.test_environment.infrastructure.configuration import (
    APPLICATION_PORT_VARIABLE,
    CONTRACT_PATH,
    DEFAULT_TEST_ENVIRONMENT_PORT,
    TEST_ENVIRONMENT_PORT_VARIABLE,
    declared_port,
    declared_test_target,
    declared_test_token,
    listening_host,
)
from sincpro_framework.test_environment.infrastructure.http_server import (
    A_CONNECTION_IS_KEPT,
    ThreadedHttpServer,
)
from sincpro_framework.test_environment.services.application_clock import ApplicationClock

if TYPE_CHECKING:
    from sincpro_framework.test_environment.services.published_bounded_context import (
        PublishedBoundedContext,
    )


class _OnTime:
    """The application, each request at the time the test says: its session is checked, and its token,
    before any use case begins."""

    def __init__(self, application: Any, clock: ApplicationClock) -> None:
        self.application = application
        self.clock = clock

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "lifespan":
            self.clock.follow()
        await self.application(scope, receive, send)


class TestEnvironmentServer:
    """The HTTP door of one test environment."""

    __test__ = False

    def __init__(
        self,
        environment: TestEnvironment,
        service: str,
        port: int | None = None,
        host: str | None = None,
    ) -> None:
        """`service` names it and its client: `payments` is `PaymentsTestEnvironment`. `port` is
        its own: the one the test run that started this process gave it, else 9900; `0` takes any.
        `host` is the interface it listens on: this machine alone on `local` and `ci`, every one on
        `qa` and `staging`, unless one is named. It asks for `SINCPRO_TEST_TOKEN` on those two.
        Nothing is served until `start`."""
        self.test_environment = environment
        self.service = service
        self.port: int = (
            declared_port(TEST_ENVIRONMENT_PORT_VARIABLE, DEFAULT_TEST_ENVIRONMENT_PORT)
            if port is None
            else port
        )
        self.host = host
        self._published: "PublishedBoundedContext | None" = None
        self._server: ThreadedHttpServer | None = None

    @property
    def published(self) -> "PublishedBoundedContext":
        """The operations it publishes, built the first time they are asked for, with no database
        touched."""
        if self._published is None:
            from sincpro_framework.test_environment.services.publication import publish
            from sincpro_framework.test_environment.services.published_bounded_context import (
                PublishedBoundedContext,
            )

            operations = self.test_environment.operations
            published = PublishedBoundedContext(self.service)
            operations.recording.recorder.ignore(published.bounded_context.name)
            publish(published, operations)
            self._published = published
        return self._published

    def contract(self) -> dict[str, Any]:
        """What a client is generated from, with its version."""
        from sincpro_framework.entrypoints.entrypoint.client_contract import with_version
        from sincpro_framework.test_environment.services.publication import catalog

        written = self.published.contract()
        written["service"] = self.service
        written["test_environment"] = catalog(self.test_environment.operations)
        return with_version(written)

    def app(self) -> Any:
        """What it serves, as an ASGI application: for a test in this process, or a project that
        serves it its own way. The environment is prepared — its databases' schema built — and
        its executions recorded from here on."""
        from starlette.responses import Response
        from starlette.routing import Route

        from sincpro_framework.entrypoints.entrypoint.client_contract import contract_bytes
        from sincpro_framework.test_environment.infrastructure.admission import Admission

        token = declared_test_token()
        written = contract_bytes(self.contract())

        def contract(request: Any) -> Response:
            return Response(written, media_type="application/json")

        self.test_environment.operations.prepare()
        app = self.published.app()
        app.router.routes.insert(0, Route(CONTRACT_PATH, contract))
        return Admission(app, token)

    @property
    def address(self) -> str:
        """Where it answers, once started."""
        if self._server is None:
            raise exceptions.ProgrammingError(
                "the test environment is not served: start() it"
            )
        return self._server.address

    def start(self) -> "TestEnvironmentServer":
        """Serve on a thread of its own, and return once it answers: the service goes on starting
        as always. Raises `OSError` when the port is taken — one per process, on a port of its own.

        Context: a thread is not carried into a forked process, so a server that forks its workers
        (gunicorn) starts it in the worker.
        """
        if self._server is not None:
            raise exceptions.ProgrammingError(
                f"the test environment is already served at {self.address}"
            )
        host = self.host or listening_host(declared_test_target())
        server = ThreadedHttpServer(self.app(), host, self.port)
        try:
            server.start()
        except BaseException:
            self.test_environment.close()
            raise
        self._server = server
        return self

    def stop(self) -> None:
        """Stop serving and recording."""
        if self._server is not None:
            self._server.stop()
            self._server = None
        self.test_environment.close()

    def serve(self, application: Any, port: int | None = None) -> None:
        """The application and its test environment, until it is told to end: `application`, an ASGI
        one, on `port` — the one the test run that started this process gave it, else 8000 — and,
        once it answers, this one on its own."""
        import uvicorn

        server = self

        class BothDoors(uvicorn.Server):
            """The application's server, which opens the test environment once it listens."""

            async def startup(self, sockets: Any = None) -> None:
                await super().startup(sockets)
                if self.should_exit:
                    return
                try:
                    server.start()
                except BaseException:
                    await self.shutdown(sockets)
                    raise

        host = self.host or listening_host(declared_test_target())
        if port is None:
            port = declared_port(APPLICATION_PORT_VARIABLE, 8000)
        operations = self.test_environment.operations
        operations.prepare()  # what the application does as it starts finds its tables
        on_time = _OnTime(application, operations.clock)
        try:
            BothDoors(
                uvicorn.Config(
                    on_time,
                    host=host,
                    port=port,
                    log_level="warning",
                    timeout_keep_alive=A_CONNECTION_IS_KEPT,
                )
            ).run()
        finally:
            self.stop()

    def __enter__(self) -> "TestEnvironmentServer":
        return self.start()

    def __exit__(self, *raised: Any) -> None:
        self.stop()
