"""`TestingProxy`: a second door to a running service, for its tests — on a thread and a port of its
own, apart from what the service serves.

    # payments/entrypoints/testing.py — what a test run starts; production never imports it
    proxy = TestingProxy(environment, "payments")

    if __name__ == "__main__":
        proxy.serve(app)     # a web application, and the proxy beside it

        proxy.start()        # anything else: returns once it answers
        run_worker()         # the application as always: gRPC, a queue, a cron

    python -m sincpro_framework.testing export-contract payments.entrypoints.testing:proxy contracts
    python -m sincpro_framework.service_client contracts/payments_testing.contract.json --out tests/clients

    payments = system.services["payments"].client(PaymentsTestingClient)
    created = payments.seeds.a_payment_waiting(member_name="Juan")
    payments.simulate.payment_gateway_charge(failure=PaymentGatewayFailure.GATEWAY_CLOSED)
    …the test uses the application…
    payments.records.payment(id=created.payment).status

Context: a test drives the application through its own entrypoint, as a user does, and prepares
and checks it through this one. Two doors, because they are two things: what the service offers its
clients, and what it lets its tests touch. A service that has no HTTP at all — a worker, a cron — is
tested the same way.

It speaks JSON over HTTP because that is what every language, every CI and every browser speaks
already with what it has, `curl` included: a test in Python and one in TypeScript need no library
of ours to reach it, only the client generated from its contract. It is not the application's
protocol, and changes nothing of it.

What it publishes is what the environment declares and nothing else: `reset`, `flow`, `wait_for`,
`stored_events`, `broken_invariants`, `hold`, `release`, and by group its `seeds`, `probes`,
`records`, `stores` and `simulate`. It starts only where `SINCPRO_TEST_TARGET` says tests run.
"""

from pathlib import Path
from typing import TYPE_CHECKING, Any

from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.holding import Hold
from sincpro_framework.testing.infrastructure.configuration import (
    APPLICATION_PORT_VARIABLE,
    CONTRACT_PATH,
    DEFAULT_PROXY_PORT,
    PROXY_PORT_VARIABLE,
    declared_port,
    declared_test_target,
    declared_test_token,
    listening_host,
)
from sincpro_framework.testing.infrastructure.http_server import ThreadedHttpServer

if TYPE_CHECKING:
    from sincpro_framework.testing.entrypoint.environment import TestEnvironment
    from sincpro_framework.testing.services.publication import TestingContext


class TestingProxy:
    """The testing door of one service."""

    __test__ = False

    def __init__(
        self,
        environment: "TestEnvironment",
        service: str,
        port: int | None = None,
        host: str | None = None,
    ) -> None:
        """`service` names it in its contract and in its client: `payments` is
        `PaymentsTestingClient`. `port` is free and its own: the one the test run that
        started this process gave it (`SINCPRO_TEST_PROXY_PORT`), else 9900; `0` takes any.
        `host` is the
        interface it listens on: this machine alone on `local` and `ci`, every one on `qa` and
        `staging`, unless one is named. Nothing is served until `start`."""
        self.environment = environment
        self.service = service
        self.port = (
            declared_port(PROXY_PORT_VARIABLE, DEFAULT_PROXY_PORT) if port is None else port
        )
        self.host = host
        self.hold = Hold()
        self._context: "TestingContext | None" = None
        self._server: ThreadedHttpServer | None = None

    @property
    def context(self) -> "TestingContext":
        """The bounded context it publishes, built the first time it is asked for, with no
        database touched. Refused where `SINCPRO_TEST_TARGET` declares no test
        target."""
        if self._context is None:
            from sincpro_framework.testing.entrypoint.published_operations import (
                publish_declared,
                publish_every_service_offers,
            )
            from sincpro_framework.testing.services.publication import TestingContext

            self.environment.instrument()
            context = TestingContext(self.service)
            self.environment.recorder.ignore(context.bus.name)
            publish_every_service_offers(context, self.environment, self.hold)
            publish_declared(context, self.environment)
            self._context = context
        return self._context

    def contract(self) -> dict[str, Any]:
        """What its clients are generated from: every operation, what it takes and answers."""
        return self.context.contract()

    def export_contract(self, out_dir: str | Path) -> Path:
        """Write its contract to `<out_dir>/<service>_testing.contract.json`."""
        from sincpro_framework.entrypoints.services.client_contract import contract_bytes

        path = Path(out_dir) / f"{self.context.bus.name}.contract.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contract_bytes(self.contract()))
        return path

    def app(self) -> Any:
        """What it serves, as an ASGI application: for a test in this process, or a project that
        serves it its own way. The environment is prepared — its databases' schema built — and
        its flows recorded from here on."""
        from starlette.responses import Response
        from starlette.routing import Route

        from sincpro_framework.entrypoints.services.client_contract import contract_bytes
        from sincpro_framework.testing.infrastructure.admission import Admission

        token = declared_test_token()
        written = contract_bytes(self.contract())

        def contract(request: Any) -> Response:
            return Response(written, media_type="application/json")

        self.environment.prepare()
        app = self.context.app()
        app.router.routes.insert(0, Route(CONTRACT_PATH, contract))
        self.environment.recorder.start()
        return Admission(app, token, self.hold)

    @property
    def address(self) -> str:
        """Where it answers, once started."""
        if self._server is None:
            raise RuntimeError("the testing proxy is not started")
        return self._server.address

    def start(self) -> "TestingProxy":
        """Serve on a thread of its own, and return once it answers: the service goes on starting
        as always. Raises `OSError` when the port is taken — one proxy per process, on a port of
        its own.

        Context: a thread is not carried into a forked process, so a server that forks its workers
        (gunicorn) starts it in the worker.
        """
        if self._server is not None:
            raise exceptions.ProgrammingError(
                f"the testing proxy already serves {self.address}"
            )
        host = self.host or listening_host(declared_test_target())
        server = ThreadedHttpServer(self.app(), host, self.port)
        try:
            server.start()
        except BaseException:
            self.environment.recorder.stop()
            raise
        self._server = server
        return self

    def stop(self) -> None:
        """Stop serving and recording."""
        if self._server is not None:
            self._server.stop()
            self._server = None
        self.environment.recorder.stop()

    def serve(self, application: Any, port: int | None = None) -> None:
        """Both doors of a service that is an ASGI application, until it is told to end:
        `application` on `port` — the one the test run that started this process gave it
        (`SINCPRO_TEST_APPLICATION_PORT`), else 8000 — and, once it answers, this proxy on its own.

            if __name__ == "__main__":
                proxy.serve(app)
        """
        import uvicorn

        proxy = self

        class BothDoors(uvicorn.Server):
            """The application's server, which opens the proxy once it listens."""

            async def startup(self, sockets: Any = None) -> None:
                await super().startup(sockets)
                if self.should_exit:
                    return
                try:
                    proxy.start()
                except BaseException:
                    await self.shutdown(sockets)
                    raise

        host = self.host or listening_host(declared_test_target())
        if port is None:
            port = declared_port(APPLICATION_PORT_VARIABLE, 8000)
        self.environment.prepare()  # what the application does as it starts finds its tables
        try:
            BothDoors(
                uvicorn.Config(application, host=host, port=port, log_level="warning")
            ).run()
        finally:
            self.stop()

    def __enter__(self) -> "TestingProxy":
        return self.start()

    def __exit__(self, *raised: Any) -> None:
        self.stop()
