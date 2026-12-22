"""A test that would reach the real bank is told so, and fails."""

import asyncio
import socket
import threading

import httpx
import pytest

from sincpro_framework.test_environment import TestRunFailed

from .declared_environment import declare_environment

BANK = (
    "bank.example.invalid"  # no resolver knows it: a test that reached one would be told so
)


@pytest.fixture
def isolated(application):
    environment = declare_environment(application, allowed_hosts=frozenset({"192.0.2.7"}))
    assert environment.check_readiness().missing == []
    yield environment
    environment.close()


def test_the_call_is_refused_and_the_test_fails_even_when_the_error_is_handled(isolated):
    with pytest.raises(TestRunFailed, match=f"went to {BANK}") as failed, isolated.test_run():
        for _ in range(2):
            with pytest.raises(httpx.ConnectError, match="monkey patch"):
                httpx.get(f"http://{BANK}/charge")
    assert str(failed.value).count(BANK) == 1


def test_an_asynchronous_call_is_refused_too(isolated):
    async def charge() -> None:
        async with httpx.AsyncClient() as client:
            await client.get("http://192.0.2.1/charge", timeout=2)

    with pytest.raises(TestRunFailed, match="went to 192.0.2.1"), isolated.test_run():
        with pytest.raises(httpx.HTTPError):
            asyncio.run(charge())


def test_this_machine_is_reached(isolated):
    with socket.create_server(("127.0.0.1", 0)) as server:
        with isolated.test_run():
            socket.create_connection(("localhost", server.getsockname()[1]), 2).close()


def test_an_allowed_machine_is_tried(isolated):
    with isolated.test_run():
        with socket.socket() as opened:
            opened.setblocking(False)
            opened.connect_ex(("192.0.2.7", 80))  # refused by nobody: not an answer either


def test_what_runs_outside_a_test_and_after_the_environment_is_not_touched(isolated):
    connect = socket.socket.connect
    with socket.socket() as opened:
        opened.setblocking(False)
        opened.connect_ex(("192.0.2.1", 80))
    isolated.close()
    assert socket.socket.connect is not connect


def test_a_thread_of_nobody_is_not_the_tests(isolated):
    reached = []

    def visit() -> None:
        with socket.socket() as opened:
            opened.setblocking(False)
            reached.append(opened.connect_ex(("192.0.2.1", 80)))

    with isolated.test_run():
        other = threading.Thread(target=visit)
        other.start()
        other.join()
    assert len(reached) == 1
