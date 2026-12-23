"""`TestEnvironmentServer`: the test environment, for tests written in another process or in another
language — over HTTP, on a port of its own, apart from what the application serves.

    # payments/entrypoints/test_environment.py — what a test run starts; production never imports it
    server = TestEnvironmentServer(environment, "payments")

    if __name__ == "__main__":
        server.serve(app)        # a web application, and the test environment beside it

        server.start()           # anything else: returns once it answers
        run_worker()

    python -m sincpro_framework.test_environment generate-client payments.entrypoints.test_environment:server \\
        --language typescript --output tests/clients
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.test_environment.entrypoint.environment import TestEnvironment
from sincpro_framework.test_environment.services.application_clock import ApplicationClock
from sincpro_framework.testing.entrypoint.proxy import TestingProxy

if TYPE_CHECKING:
    from sincpro_framework.testing.services.publication import TestingContext


class _Served:
    """What `TestingProxy` asks of the environment it serves."""

    def __init__(self, environment: TestEnvironment) -> None:
        self.operations = environment.operations
        self.recorder = environment.operations.recording.recorder

    def prepare(self) -> None:
        self.operations.prepare()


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


class TestEnvironmentServer(TestingProxy):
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
        its own: the one the test run that started this process gave it, else 9900. It asks for
        `SINCPRO_TEST_TOKEN` on `qa` and `staging`."""
        self.test_environment = environment
        super().__init__(_Served(environment), service, port, host)  # type: ignore[arg-type]

    def serve(self, application: Any, port: int | None = None) -> None:
        """The application and its test environment, until it is told to end."""
        super().serve(_OnTime(application, self.test_environment.operations.clock), port)

    @property
    def context(self) -> "TestingContext":
        """The operations it publishes, built the first time they are asked for."""
        if self._context is None:
            from sincpro_framework.test_environment.services.publication import publish
            from sincpro_framework.testing.services.publication import TestingContext

            context = TestingContext(self.service)
            self.environment.recorder.ignore(context.bus.name)
            publish(context, self.test_environment.operations)
            self._context = context
        return self._context

    def contract(self) -> dict[str, Any]:
        """What a client is generated from, with its version."""
        from sincpro_framework.entrypoints.services.client_contract import with_version
        from sincpro_framework.test_environment.services.publication import catalog

        written = self.context.contract()
        written["service"] = self.service
        written["test_environment"] = catalog(self.test_environment.operations)
        return with_version(written)
