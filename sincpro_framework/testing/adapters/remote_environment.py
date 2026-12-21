"""`RemoteTestEnvironment`: the test environment of a running service, reached through its
`TestingProxy` — what is the same for every service.

    billing = RemoteTestEnvironment("http://127.0.0.1:9900", token=…)
    billing.reset()
    billing.flow("registering-ana")                          ->  FlowRecord
    billing.wait_for("CommandOpenAccount", "registering-ana")  ->  FlowStep, once it ended
    billing.broken_invariants()                              ->  {}

    accounts = billing.client(BillingTestingClient)          what only billing has: its seeds, its
    accounts.seeds.an_account(member="Ana")                  records, its probes, its dependencies

Context: the client of what a service publishes is generated from its contract, typed; this one is
written once, because a system of N services resets all of them and joins their flows whatever each
one publishes.
"""

from datetime import timedelta
from typing import Any
from uuid import uuid4

from sincpro_framework.service_client import OperationFailed, ServiceClient
from sincpro_framework.sincpro_abstractions import DataTransferObject
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.flows import FlowRecord, FlowStep
from sincpro_framework.testing.infrastructure.configuration import (
    CONTRACT_PATH,
    INSTANCE_HEADER,
    TEST_RUN_HEADER,
    TEST_TOKEN_HEADER,
)

ANSWERS_WITHIN = 60.0
"""How many seconds an operation of the proxy has to answer, beside what a wait asks for."""


class _Nothing(DataTransferObject):
    """An operation without arguments."""


class _OfAFlow(DataTransferObject):
    correlation_id: str


class _Waiting(DataTransferObject):
    use_case: str
    correlation_id: str
    timeout_seconds: float


class _Holding(DataTransferObject):
    run: str
    holder: str
    lasts_seconds: float


class _Releasing(DataTransferObject):
    run: str


class _OneProcess(ServiceClient):
    """A client that notices when another process answers."""

    instance = ""

    def _answered(self, operation: str, response: Any, answer: Any) -> Any:
        instance = response.headers.get(INSTANCE_HEADER, "")
        if self.instance and instance and instance != self.instance:
            raise exceptions.ProgrammingError(
                f"two processes answered at {self.base_url}: the service runs more than one "
                "replica, or it was restarted. What a test sees of a service — its flows, its "
                "simulations — is of one process: run one replica, or name each by its own "
                "address"
            )
        self.instance = instance or self.instance
        return super()._answered(operation, response, answer)


class RemoteTestEnvironment:
    """The test environment of one service, over HTTP."""

    __test__ = False

    def __init__(
        self, base_url: str, token: str = "", run: str = "", http: Any = None
    ) -> None:
        """`base_url` is the proxy's. `token` is the service's `SINCPRO_TEST_TOKEN`, which one on
        `qa` or `staging` asks for. `run` names the run this test is part of, what a hold is for:
        one of its own when none is given. `http` is the client it is reached through — an
        `httpx.Client`, or a Starlette `TestClient` of the proxy's app in this process —; none,
        and one is opened."""
        self.run = run or uuid4().hex
        self._opened_its_client = http is None
        if http is None:
            try:
                import httpx  # pyright: ignore[reportMissingImports]
            except ImportError as error:
                raise ImportError(
                    "a remote test environment needs httpx: pip install httpx"
                ) from error
            http = httpx.Client(timeout=ANSWERS_WITHIN)
        self._http = http
        self._headers = {
            TEST_RUN_HEADER: self.run,
            **({TEST_TOKEN_HEADER: token} if token else {}),
        }
        self._client = _OneProcess(base_url, self._headers, http)
        self._contract: dict[str, Any] | None = None

    @property
    def base_url(self) -> str:
        """Where the proxy answers."""
        return self._client.base_url

    def contract(self) -> dict[str, Any]:
        """The proxy's client contract, asked once."""
        if self._contract is not None:
            return self._contract
        contract: dict[str, Any] = self._client.call(
            "client-contract", "GET", CONTRACT_PATH, _Nothing(), dict[str, Any]
        )
        self._contract = contract
        return contract

    def _run(self, member: str, command: DataTransferObject, answer: Any) -> Any:
        """One of the operations every proxy publishes, by its place in the contract."""
        for identity, operation in self.contract()["operations"].items():
            if (operation.get("group"), operation.get("member")) == ("", member):
                path = self.contract()["bindings"]["rest"][identity]["path"]
                return self._client.call(identity, "POST", path, command, answer)
        raise exceptions.ProgrammingError(
            f"what answers at {self.base_url} is no testing proxy: it has no {member!r}"
        )

    def client[Client: ServiceClient](self, client: type[Client]) -> Client:
        """The service's own generated client, reaching the same proxy as the same run; refused
        when it was generated from another contract than the one the service publishes.

            billing.client(BillingTestingClient).records.account(created.account)
        """
        published = self.contract()["version"]
        if client.contract_version and client.contract_version != published:
            raise exceptions.ProgrammingError(
                f"{client.__name__} was generated from contract "
                f"{client.contract_version[:12]} and {self.base_url} publishes "
                f"{published[:12]}: export the contract and generate the client again"
            )
        return client(self.base_url, self._headers, self._http)

    def reset(self) -> None:
        """Every database and store of the service empty, no flow recorded, nothing
        simulated."""
        self._run("reset", _Nothing(), None)

    def flow(self, correlation_id: str) -> FlowRecord:
        """What the service's use cases did under `correlation_id`."""
        return self._run("flow", _OfAFlow(correlation_id=correlation_id), FlowRecord)

    def wait_for(
        self, use_case: str, correlation_id: str, timeout: timedelta = timedelta(seconds=5)
    ) -> FlowStep:
        """The step of `use_case` under `correlation_id`, the moment it ends in the service — a
        queue's message handled, a cron's tick —; `StepNotReached`, a `TimeoutError` naming what
        ran instead, after `timeout`."""
        waiting = _Waiting(
            use_case=use_case,
            correlation_id=correlation_id,
            timeout_seconds=timeout.total_seconds(),
        )
        try:
            return self._run("wait_for", waiting, FlowStep)
        except OperationFailed as failed:
            if failed.problem.reason == "STEP_NOT_REACHED":
                raise exceptions.StepNotReached(failed.problem.detail) from failed
            raise

    def broken_invariants(self) -> dict[str, Any]:
        """The service's invariants that do not hold, and what breaks each."""
        return self._run("broken_invariants", _Nothing(), dict[str, Any])

    def hold(self, holder: str, lasts: timedelta = timedelta(minutes=5)) -> None:
        """Keep every other run out of the service's test environment; refused, naming who has
        it, while another run holds it. Each call of this run renews it for `lasts`."""
        self._run(
            "hold",
            _Holding(run=self.run, holder=holder, lasts_seconds=lasts.total_seconds()),
            None,
        )

    def release(self) -> None:
        """Let other runs in."""
        self._run("release", _Releasing(run=self.run), None)

    def close(self) -> None:
        """Close the client it opened — never one it was handed."""
        if self._opened_its_client:
            self._http.close()
