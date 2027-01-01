"""The test environment served beside the application: on a thread and a port of its own, to whoever
presents the token, and never where production runs."""

import socket
from base64 import b64decode, b64encode
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastapi.testclient import TestClient
from starlette.applications import Starlette

from sincpro_framework import BoundedContext, DataTransferObject
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import (
    DataPolicy,
    EnvironmentTarget,
    TestEnvironment,
    TestEnvironmentConfiguration,
    TestEnvironmentServer,
)

from .declared_environment import declare_environment


def test_it_answers_from_a_thread_of_its_own_and_frees_the_port(environment):
    with TestEnvironmentServer(environment, "payments", port=0) as server:
        port = int(server.address.rsplit(":", 1)[1])
        with pytest.raises(ProgrammingError, match="already served"):
            server.start()

    with socket.create_server(("127.0.0.1", port)):
        pass
    with pytest.raises(ProgrammingError, match="start\\(\\) it"):
        server.address


def test_the_application_starts_on_its_tables_and_ends_when_its_test_environment_cannot(
    environment,
):
    happened: list[str] = []
    (database,) = environment.configuration.databases

    @asynccontextmanager
    async def lifespan(_):
        happened.append(f"{len(database.contents()['payment'])} payments")
        yield
        happened.append("ended")

    with socket.create_server(("127.0.0.1", 0)) as taken:
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        server = TestEnvironmentServer(environment, "payments", port=taken.getsockname()[1])
        with pytest.raises(OSError):
            server.serve(Starlette(lifespan=lifespan), port)

    assert happened == ["0 payments", "ended"]


def test_both_doors_keep_a_connection_longer_than_who_calls_does(environment, monkeypatch):
    """A proxy keeps one for a minute and sends the next request through it. Closed first by the server,
    that request is lost now and then: a test that fails once in a while (#574)."""
    kept: list[int] = []
    configured = uvicorn.Config

    def noted(*args, **options):
        configuration = configured(*args, **options)
        kept.append(configuration.timeout_keep_alive)
        return configuration

    monkeypatch.setattr(uvicorn, "Config", noted)
    with TestEnvironmentServer(environment, "payments", port=0):
        pass
    with socket.create_server(("127.0.0.1", 0)) as taken:
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        server = TestEnvironmentServer(environment, "payments", port=taken.getsockname()[1])
        with pytest.raises(OSError):
            server.serve(Starlette(), port)

    assert len(kept) == 2 and min(kept) > 60


def test_only_who_presents_the_token_is_answered(application, monkeypatch):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "qa")
    environment = declare_environment(
        application, EnvironmentTarget.QUALITY_ASSURANCE, allows_python_functions=False
    )
    server = TestEnvironmentServer(environment, "payments")
    monkeypatch.delenv("SINCPRO_TEST_TOKEN", raising=False)
    with pytest.raises(ProgrammingError, match="SINCPRO_TEST_TOKEN is not set"):
        server.start()

    monkeypatch.setenv("SINCPRO_TEST_TOKEN", "the-token")
    client = TestClient(server.app())
    path = "/payments_testing/environment/check_readiness"
    for headers in ({}, {"x-sincpro-test-token": "wrong"}):
        for refused in (client.post(path, json={}, headers=headers), client.get("/docs")):
            assert refused.status_code == 401
            assert "TEST_TOKEN_REFUSED" in refused.text
    allowed = client.post(path, json={}, headers={"x-sincpro-test-token": "the-token"})
    assert allowed.status_code == 200
    server.stop()


class Scan(DataTransferObject):
    name: str
    content: bytes


class Printer:
    """What prints a document answers bytes: some no text holds."""

    def print_document(self, watermark: bytes = b"") -> bytes:
        """Print it."""
        return b"%PDF \xff" + watermark

    def scan_document(self) -> Scan:
        """Scan it."""
        return Scan(name="real", content=b"\xff")


def test_a_dependency_that_takes_and_answers_bytes_is_called_from_outside():
    archive = BoundedContext("archive", log_after_execution=False)
    archive.add_dependency("printer", Printer())
    environment = TestEnvironment(
        TestEnvironmentConfiguration(
            target=EnvironmentTarget.LOCAL,
            data_policy=DataPolicy.CLEAN_AFTER_EACH_TEST,
            bounded_contexts=[archive],
        )
    )
    server = TestEnvironmentServer(environment, "archive")
    client = TestClient(server.app())
    path = "/archive_testing/dependencies/archive_printer"

    printed = client.post(
        f"{path}_print_document", json={"watermark": b64encode(b"\xfe").decode()}
    )
    refused = client.post(f"{path}_print_document", json={"watermark": "not base64!"})

    assert b64decode(printed.json()) == b"%PDF \xff\xfe"
    assert client.post(f"{path}_scan_document", json={}).json() == {
        "name": "real",
        "content": "/w==",
    }
    assert refused.status_code == 422 and "base64" in refused.text
    server.stop()
