"""`RemoteTestEnvironment`: the test environment of an application in another process. A generated client
extends it with the names and types of one application; the test reads as it does in the process.

    from tests.clients.payments_test_environment import PaymentsTestEnvironment, PendingPaymentDataset

    environment = PaymentsTestEnvironment("http://127.0.0.1:9900")
    with environment.test_run("a payment is charged once") as test_run:
        payment = environment.data.populate(PendingPaymentDataset(amount=150))
        requests.post(f"{address}/payments/{payment.payment_id}", headers=test_run.request_headers)
        assert environment.proxy.executions.payments.count_executions("CommandChargePayment") == 1
"""

import inspect
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, ClassVar

from pydantic import TypeAdapter

from sincpro_framework.common.naming import upper_snake
from sincpro_framework.sincpro_abstractions import DataTransferObject
from sincpro_framework.test_environment.adapters.evidence_files import write_evidence
from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.domain.monkey_patches import MethodReference
from sincpro_framework.test_environment.domain.operations import TestEnvironmentOperations
from sincpro_framework.test_environment.domain.reports import (
    BusinessRuleViolation,
    ReadinessCheck,
    ReadinessReport,
    TestReport,
    TestRun,
)
from sincpro_framework.test_environment.entrypoint.environment import (
    CurrentRun,
    TestClock,
    data_unchanged,
    note_the_end,
    writes_rejected,
)
from sincpro_framework.test_environment.entrypoint.proxy import (
    ApplicationExecutions,
    TestProxy,
)
from sincpro_framework.test_environment.infrastructure.configuration import (
    CONTRACT_PATH,
    TEST_TOKEN_HEADER,
)

ANSWERS_WITHIN = 60.0
RAISED_AS = {
    upper_snake(name): one
    for name, one in vars(exceptions).items()
    if isinstance(one, type) and issubclass(one, Exception)
}
"""The error each refusal of the server is raised as here, by its reason."""


class RemoteOperationFailed(Exception):
    """The application raised while it did what the test asked: its type and its message."""


class RemoteEnvironmentNotAnswering(RemoteOperationFailed):
    """The request, or its answer, was lost: what the application did is not known."""


class RemoteCalls:
    """The HTTP requests to one test environment."""

    def __init__(
        self, address: str, alias: str, token: str, current: CurrentRun, http: Any
    ) -> None:
        if http is None:
            try:
                import httpx
            except ImportError as error:
                raise ImportError(
                    "a remote test environment needs httpx: pip install sincpro-framework[httpx]"
                ) from error
            http = httpx.Client(timeout=ANSWERS_WITHIN)
        self.http = http
        self.address: str = address.rstrip("/")
        self.alias = alias
        self.headers: dict[str, str] = {TEST_TOKEN_HEADER: token} if token else {}
        self.current = current

    def _refused(self, response: Any) -> Exception:
        try:
            told = response.json()
        except ValueError:
            return RemoteOperationFailed(f"{response.status_code}: {response.text[:500]}")
        detail = str(told.get("detail") or told.get("title") or told)
        errors = [
            f"{one.get('field')}: {one.get('message')}" for one in told.get("errors", [])
        ]
        raised = RAISED_AS.get(str(told.get("reason")), RemoteOperationFailed)
        return raised("; ".join([detail, *errors]))

    def call(
        self,
        group: str,
        member: str,
        given: Mapping[str, Any],
        answer: Any,
        omitted_when_none: tuple[str, ...] = (),
    ) -> Any:
        """The operation `member` of `group` run, inside the test run when one is open; its answer
        read as `answer`. `omitted_when_none` are the arguments whose default only the application
        knows: left out, it gives its own."""
        given = {
            name: value
            for name, value in given.items()
            if value is not None or name not in omitted_when_none
        }
        test_run = self.current.test_run
        written = TypeAdapter(Any).dump_python(given, mode="json", by_alias=True)
        try:
            response = self.http.request(
                "POST",
                f"{self.address}/{self.alias}/{group}/{member}",
                json=written,
                headers={**self.headers, **(test_run.request_headers if test_run else {})},
            )
        except Exception as error:
            raise RemoteEnvironmentNotAnswering(
                f"{self.address} did not answer {member}: {type(error).__name__}: {error}"
            ) from error
        if response.status_code >= 400:
            raise self._refused(response)
        if answer is None:
            return None
        return TypeAdapter(answer).validate_python(response.json())

    def contract(self) -> dict[str, Any]:
        response = self.http.request(
            "GET", f"{self.address}{CONTRACT_PATH}", headers=self.headers
        )
        if response.status_code >= 400:
            raise self._refused(response)
        return response.json()


def _remote(name: str, declared: Callable[..., Any]) -> Callable[..., Any]:
    """The operation `name`, as `TestEnvironmentOperations` declares it, done over HTTP."""
    signature = inspect.signature(declared, eval_str=True)

    def run(self: "RemoteOperations", *args: Any, **kwargs: Any) -> Any:
        given = dict(signature.bind(self, *args, **kwargs).arguments)
        given.pop("self")
        return self.calls.call("environment", name, given, signature.return_annotation)

    return run


def _over_http[Remote: type](remote: Remote) -> Remote:
    """Every operation `TestEnvironmentOperations` declares, added to `remote`."""
    for name, declared in inspect.getmembers(TestEnvironmentOperations, inspect.isfunction):
        if not name.startswith("_"):
            setattr(remote, name, _remote(name, declared))
    return remote


@_over_http
class RemoteOperations:
    """`TestEnvironmentOperations`, each one a request."""

    def __init__(self, calls: RemoteCalls) -> None:
        self.calls = calls


class RemoteDataset[Result](DataTransferObject):
    """A dataset of the application, as its generated client writes it."""

    dataset_name: ClassVar[str] = ""
    dataset_result: ClassVar[Any] = None


class RemoteDependency:
    """A dependency of the application, as its generated client writes it."""

    def __init__(
        self, calls: RemoteCalls, bounded_context: str, registered_name: str, member: str
    ) -> None:
        """`member` is what its methods are published under."""
        self._calls = calls
        self._bounded_context = bounded_context
        self._registered_name = registered_name
        self._member = member

    def _call(
        self,
        method: str,
        given: Mapping[str, Any],
        answer: Any,
        omitted_when_none: tuple[str, ...] = (),
    ) -> Any:
        return self._calls.call(
            "dependencies", f"{self._member}_{method}", given, answer, omitted_when_none
        )


class RemoteTestDataManager:
    """The data of a test, created and cleaned by the application."""

    def __init__(self, calls: RemoteCalls, operations: Any) -> None:
        self._calls = calls
        self._operations = operations

    def populate[Result](self, dataset: "RemoteDataset[Result]") -> Result:
        """Create a dataset in the application; answers what it created. Refused outside a test
        run: nobody would clean it."""
        self._calls.current.test_run_id
        given = {name: getattr(dataset, name) for name in dataset.model_fields_set}
        return self._calls.call(
            "datasets", dataset.dataset_name, given, dataset.dataset_result
        )

    def clean(self) -> None:
        """Every database, store and file empty; refused where the data is preserved."""
        self._operations.clean_data()

    def verify_unchanged(self) -> AbstractContextManager[None]:
        """Every row and every file, after the block, as it was before it."""
        return data_unchanged(self._operations)

    def reject_writes(self, table: str) -> AbstractContextManager[None]:
        """Every write of this test to `table` fails inside the block, in every process."""
        return writes_rejected(self._operations, self._calls.current.test_run_id, table)


def reference_of(method: Callable[..., Any]) -> MethodReference:
    """Which method of the application a method of a generated client is."""
    owner = getattr(method, "__self__", None)
    if not isinstance(owner, RemoteDependency):
        raise exceptions.InvalidMonkeyPatch(
            f"{method!r} is no method of a dependency: read it from "
            "environment.proxy.dependencies"
        )
    return MethodReference(owner._bounded_context, owner._registered_name, method.__name__)


def references_of(dependencies: Any) -> list[MethodReference]:
    """The methods of a generated dependency, or of every one its bounded context has."""
    found = (
        [dependencies]
        if isinstance(dependencies, RemoteDependency)
        else [
            one
            for one in getattr(dependencies, "__dict__", {}).values()
            if isinstance(one, RemoteDependency)
        ]
    )
    return [
        reference_of(getattr(one, name))
        for one in found
        for name, method in vars(type(one)).items()
        if inspect.isfunction(method) and not name.startswith("_")
    ]


class RemoteTestEnvironment[Dependencies, Executions: ApplicationExecutions]:
    """The application under test, in another process."""

    __test__ = False

    contract_version: ClassVar[str] = ""
    """The version of the contract the client was generated from."""
    alias: ClassVar[str] = ""
    """What the application publishes its test environment under."""
    use_cases: ClassVar[dict[str, frozenset[str]]] = {}

    def __init__(self, address: str, token: str = "", http: Any = None) -> None:
        """`address` is where its `TestEnvironmentServer` answers, and `token` the service's
        `SINCPRO_TEST_TOKEN`. `http` is an `httpx.Client`, or a Starlette `TestClient`; one is
        opened when none is given."""
        self._current = CurrentRun()
        self._is_finish_unanswered = False
        self.calls: RemoteCalls = RemoteCalls(address, self.alias, token, self._current, http)
        self.operations: Any = RemoteOperations(self.calls)
        self.data: RemoteTestDataManager = RemoteTestDataManager(self.calls, self.operations)
        self.clock: TestClock = TestClock(self.operations, self._current)
        executions: Any = ApplicationExecutions(
            self.operations, self._current, self.use_cases
        )
        self.proxy: TestProxy[Dependencies, Executions] = TestProxy(
            self.operations,
            self._current,
            self._dependencies(),
            executions,
            reference_of,
            references_of,
        )

    def _dependencies(self) -> Dependencies:
        """The dependencies of the application: the generated client writes them."""
        raise NotImplementedError("generate the client of the application")

    @property
    def current_test_run(self) -> TestRun:
        """The test run this environment is in."""
        self._current.test_run_id
        assert self._current.test_run is not None
        return self._current.test_run

    def check_readiness(self) -> ReadinessReport:
        """Whether the tests can start: the application's own checks, and that this client is the
        one its contract writes today."""
        try:
            version = self.calls.contract()["version"]
        except Exception as error:
            detail = f"{type(error).__name__}: {error}"
            return ReadinessReport(
                checks=[
                    ReadinessCheck(name="test environment", is_ready=False, detail=detail)
                ]
            )
        is_current = not self.contract_version or version == self.contract_version
        client = ReadinessCheck(
            name="generated client",
            is_ready=is_current,
            detail="" if is_current else "the application changed: generate it again",
        )
        return ReadinessReport(checks=[client, *self.operations.check_readiness().checks])

    def finish_test_run(self) -> TestReport:
        """End the test: evidence, patches removed, data cleaned. When the application does not
        answer, the test run stays open here: finish it again, or start the next one, which does.
        """
        self._is_finish_unanswered = False
        try:
            return self.operations.finish_test_run(self._current.test_run_id)
        except RemoteEnvironmentNotAnswering:
            self._is_finish_unanswered = True
            raise
        finally:
            if not self._is_finish_unanswered:
                self._current.test_run = None

    def start_test_run(self, holder: str = "", test_run_id: str = "") -> TestRun:
        """Begin a test. For one test on several services, give the second one the identity the
        first one answered."""
        if self._is_finish_unanswered:
            self.finish_test_run()
        if self._current.test_run is not None:
            raise exceptions.EnvironmentInUse("a test run is still open here")
        self._current.test_run = self.operations.start_test_run(holder, test_run_id)
        return self.current_test_run

    @contextmanager
    def test_run(
        self,
        holder: str = "",
        evidence_folder: Path | None = None,
        test_run_id: str = "",
    ) -> Generator[TestRun]:
        """One test, ended whatever happens in it; one that passed fails when the environment found
        something wrong. A request is part of it when it sends `test_run.request_headers`."""
        test_run = self.start_test_run(holder, test_run_id)
        try:
            yield test_run
        except BaseException as error:
            note_the_end(error, self.finish_test_run, evidence_folder)
            raise
        report = self.finish_test_run()
        if not report.is_successful:
            if evidence_folder is not None:
                write_evidence(report, evidence_folder)
            raise exceptions.TestRunFailed(report.summary())

    def verify_business_rules(self) -> list[BusinessRuleViolation]:
        """The rules this test broke."""
        return self.operations.verify_business_rules(self._current.test_run_id)

    def create_report(self) -> TestReport:
        """The evidence of the test so far."""
        return self.operations.create_report(self._current.test_run_id)

    def close(self) -> None:
        self.calls.http.close()
