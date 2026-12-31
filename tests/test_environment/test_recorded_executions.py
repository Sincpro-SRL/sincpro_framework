"""What an execution keeps of what its use case did — its cache, its idempotency, its SQL, its logs, who
was refused, the calls on its dependencies — and that being recorded changes nothing of it."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import MetaData, text
from sqlalchemy.exc import DBAPIError

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import ContextExecutor
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.test_environment import (
    DataPolicy,
    DependencyCall,
    EnvironmentTarget,
    ExecutionStatus,
    TestEnvironment,
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.adapters.database import TestDatabase
from sincpro_framework.test_environment.unit import granting

from .billing import CommandPay, CommandRefund, ResponsePay, billing_context


def environment_of(bounded_context: BoundedContext, **declared: Any) -> TestEnvironment:
    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[bounded_context],
            **declared,
        )
    )
    environment.operations.prepare()
    return environment


@pytest.fixture
def billing():
    context = billing_context()
    environment = environment_of(context)
    with environment.test_run("billing"):
        yield context, environment.proxy.executions.billing
    environment.close()


def test_what_the_cache_and_the_idempotency_did_is_on_the_use_case_that_asked(billing):
    context, executions = billing
    for key in ("P-1", "P-2", "P-1"):
        context(CommandPay(payment_key=key, amount=10), ResponsePay)

    rated = executions.get_executions("CommandRate")
    paid = executions.get_executions("CommandPay")
    assert [one.cache_operations for one in rated] == [
        ["rates: computed"],
        ["rates: hit"],
        ["rates: hit"],
    ]
    assert [one.idempotency_operations for one in paid] == [
        ["receipts: claimed"],
        ["receipts: claimed"],
        ["receipts: replayed"],
    ]
    assert rated[0].caused_by_execution_id == paid[0].execution_id
    assert paid[0].response == {"total": 69.6}


def test_who_was_refused_and_what_failed_are_told_apart(billing):
    context, executions = billing
    with granting(), pytest.raises(Exception):
        context(CommandRefund(payment_key="P-1"))
    with pytest.raises(ValueError):
        context(CommandPay(payment_key="P-9", amount=0), ResponsePay)

    (refused,) = executions.get_executions("CommandRefund")
    (failed,) = executions.get_executions("CommandPay")
    assert refused.error.kind == "permission_denied"
    assert (failed.error.type, failed.error.message) == (
        "ValueError",
        "a payment is more than zero",
    )
    assert refused.status == failed.status == ExecutionStatus.FAILED


class CommandWork(DataTransferObject):
    name: str = "Ana"


@dataclass
class Node:
    name: str
    parent: Any = None


class Gateway:
    """A client as projects write them: a session opened with `with`, an index, a setting, an
    error of its own it carries, a method that is awaited."""

    class Declined(Exception):
        """The payment was refused."""

    def __init__(self) -> None:
        self.mode = "live"
        self.sent: list[Any] = []

    def __enter__(self) -> "Gateway":
        return self

    def __exit__(self, *raised: Any) -> None:
        self.sent.append("closed")

    def __getitem__(self, index: int) -> Any:
        return self.sent[index]

    def __len__(self) -> int:
        return len(self.sent)

    def send(self, value: Any) -> "Gateway":
        self.sent.append(value)
        return self

    def decline(self) -> None:
        raise self.Declined("no funds")

    async def balance(self, account: str) -> dict[str, Any]:
        return {"account": account, "amount": 8}

    def login(self, user: str, password: str) -> dict[str, Any]:
        return {"user": user, "session": {"password": password}}


def working(work: Callable[[Any], Any]) -> tuple[BoundedContext, Gateway]:
    """A bounded context whose one use case does `work` with its gateway."""
    context = BoundedContext("sending", log_after_execution=False)
    gateway = Gateway()
    context.add_dependency("gateway", gateway)

    @context.feature(CommandWork)
    class Work(Feature):
        gateway: Gateway

        def execute(self, dto: CommandWork) -> None:
            work(self.gateway)

    return context, gateway


def calls_of(work: Callable[[Any], Any]) -> tuple[list[DependencyCall], Gateway]:
    """The calls recorded while the use case did `work`."""
    context, gateway = working(work)
    environment = environment_of(context)
    try:
        with environment.test_run("work"):
            context(CommandWork())
            (execution,) = environment.proxy.executions.sending.get_executions()
            return execution.dependency_calls, gateway
    finally:
        environment.close()


def test_a_recorded_dependency_is_the_dependency_to_the_use_case():
    seen: dict[str, Any] = {}

    def work(gateway: Any) -> None:
        with gateway as opened:
            opened.send("a").send("b")
        gateway.mode = "test"
        seen.update(is_one=isinstance(gateway, Gateway), first=gateway[0], held=len(gateway))

    calls, gateway = calls_of(work)

    assert seen == {"is_one": True, "first": "a", "held": 3}
    assert gateway.mode == "test"
    assert [(one.method, one.arguments) for one in calls] == [
        ("send", {"value": "a"}),
        ("send", {"value": "b"}),
    ]


def test_a_use_case_catches_the_error_its_dependency_carries():
    caught: list[str] = []

    def work(gateway: Any) -> None:
        try:
            gateway.decline()
        except gateway.Declined as error:
            caught.append(str(error))

    (call,), _ = calls_of(work)

    assert caught == ["no funds"]
    assert (call.method, call.error, call.response) == ("decline", "Declined: no funds", None)


def test_a_call_keeps_what_the_dependency_answered_awaited_or_not():
    answered: list[Any] = []

    def work(gateway: Any) -> None:
        gateway.send("a")
        answered.append(asyncio.run(gateway.balance("A-1")))

    (sent, asked), _ = calls_of(work)

    assert answered == [{"account": "A-1", "amount": 8}]
    assert (sent.response, asked.response) == ("<Gateway>", {"account": "A-1", "amount": 8})


def test_no_sensitive_field_is_kept_given_by_position_or_inside_an_answer():
    (call,), _ = calls_of(lambda gateway: gateway.login("ana", "hunter2"))

    assert call.arguments == {"user": "ana", "password": "<hidden>"}
    assert call.response == {"user": "ana", "session": {"password": "<hidden>"}}


def test_a_call_made_in_a_thread_that_carries_the_context_is_of_the_same_execution():
    def work(gateway: Any) -> None:
        with ContextExecutor() as threads:
            threads.submit(gateway.send, 1).result()

    (call,), _ = calls_of(work)

    assert call.arguments == {"value": 1}


def test_an_argument_that_cannot_be_written_never_breaks_the_use_case():
    class Unwritable:
        def __str__(self) -> str:
            raise ValueError("no text")

    itself = Node("root")
    itself.parent = itself
    sent = [itself, Unwritable(), b"\xff", float("nan")]

    (call,), gateway = calls_of(lambda gateway: gateway.send(sent))

    assert gateway.sent == [sent]
    assert call.arguments["value"] == [
        {"name": "root", "parent": "<Node that contains itself>"},
        "<Unwritable>",
        "\\xff",
        "nan",
    ]


def test_each_environment_of_one_application_records_the_calls():
    context, _ = working(lambda gateway: gateway.send(1))

    for _ in range(2):
        environment = environment_of(context)
        with environment.test_run("again"):
            context(CommandWork())
            (execution,) = environment.proxy.executions.sending.get_executions()
            assert len(execution.dependency_calls) == 1
        environment.close()


def test_the_sql_it_ran_what_the_database_refused_and_what_it_logged_are_kept(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 'work.sqlite3'}")

    def work(gateway: Any) -> None:
        logger.info("asking the database", attempt=1)
        with database.engine.connect() as connection:
            with pytest.raises(DBAPIError):
                connection.execute(text("SELECT * FROM no_such_table"))
            connection.rollback()
            connection.execute(text("SELECT 1"))

    context, _ = working(work)
    environment = environment_of(context, databases=[TestDatabase(database, MetaData())])
    with environment.test_run("asking"):
        context(CommandWork())
        (execution,) = environment.proxy.executions.sending.get_executions()
    environment.close()

    refused, ran = execution.sql_statements
    assert (refused.sql, refused.row_count) == ("SELECT * FROM no_such_table", -1)
    assert "no_such_table" in refused.error
    assert (ran.sql, ran.error) == ("SELECT 1", "")
    (logged,) = [one for one in execution.log_entries if one.message == "asking the database"]
    assert (logged.level, logged.fields["attempt"]) == ("info", 1)
