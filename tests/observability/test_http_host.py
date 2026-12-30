"""The HTTP host: one line and one span per request — what never reaches a use case included —
never its query string, at the level its status says; and the libraries' logging in the same
format, on the same trace."""

import asyncio
import logging
from typing import Any

import pytest

from sincpro_framework.observability import http
from sincpro_framework.observability.tracing.setup import current_otel_context


class SpyLog:
    """Each line written, with its level, its fields and the trace ids active as it was."""

    def __init__(self) -> None:
        self.lines: list[dict[str, Any]] = []

    def _line(self, level: str, said: str, **fields: Any) -> None:
        self.lines.append({"level": level, "said": said, **fields, **current_otel_context()})

    def info(self, said: str, **fields: Any) -> None:
        self._line("info", said, **fields)

    def warning(self, said: str, **fields: Any) -> None:
        self._line("warning", said, **fields)

    def error(self, said: str, **fields: Any) -> None:
        self._line("error", said, **fields)

    def exception(self, said: str, **fields: Any) -> None:
        self._line("exception", said, **fields)


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    spy = SpyLog()
    monkeypatch.setattr(http, "access_log", spy)
    return spy.lines


def answering(status: int):
    """An ASGI app that answers `status` by itself — no use case behind it."""

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return app


async def failing(scope, receive, send):
    raise RuntimeError("the app broke before answering")


def call(app, path: str = "/", query: bytes = b"", headers: list | None = None) -> list[dict]:
    """One HTTP request through `app`; the messages it sent."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": query,
        "headers": headers or [],
    }
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent


def test_a_401_no_use_case_saw_leaves_a_line_with_its_trace_and_no_query(lines, otel_setup):
    app = http.http_middleware(answering(401))

    call(app, "/mcp", query=b"mcp_access_token=s3cr3t")

    [line] = lines
    assert (line["level"], line["http_status"], line["http_path"]) == ("warning", 401, "/mcp")
    assert "s3cr3t" not in str(line) and len(line["trace_id"]) == 32


def test_a_413_is_a_warning_and_a_500_an_error():
    seen: list[dict[str, Any]] = []
    spy = SpyLog()
    spy.lines = seen
    original = http.access_log
    http.access_log = spy
    try:
        call(http.http_middleware(answering(413)), "/uploads/1")
        with pytest.raises(RuntimeError):
            call(http.http_middleware(failing), "/boom")
    finally:
        http.access_log = original

    assert [(one["level"], one["http_status"]) for one in seen] == [
        ("warning", 413),
        ("exception", 500),
    ]


@pytest.mark.parametrize("path", ["/health", "/healthz", "/readyz"])
def test_a_probe_path_is_written_only_when_it_fails(lines, path):
    call(http.http_middleware(answering(200)), path)
    call(http.http_middleware(answering(503)), path)

    assert [one["http_status"] for one in lines] == [503]


def test_the_request_runs_in_a_server_span_child_of_its_traceparent(lines, otel_setup):
    incoming = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    call(http.http_middleware(answering(200)), headers=[(b"traceparent", incoming.encode())])
    call(
        http.http_middleware(answering(200), trust_incoming_trace=False),
        headers=[(b"traceparent", incoming.encode())],
    )

    trusted, rooted = otel_setup.get_finished_spans()
    assert format(trusted.context.trace_id, "032x") == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert format(rooted.context.trace_id, "032x") != "4bf92f3577b34da6a3ce929d0e0e4736"
    assert trusted.attributes["http.response.status_code"] == 200


def test_anything_but_http_passes_untouched(lines):
    seen: list[str] = []

    async def lifespan(scope, receive, send):
        seen.append(scope["type"])

    async def receive():
        return {}

    async def send(message):
        return None

    asyncio.run(http.http_middleware(lifespan)({"type": "lifespan"}, receive, send))

    assert seen == ["lifespan"] and lines == []


@pytest.fixture
def root_logging():
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    library = logging.getLogger("uvicorn.error")
    library_saved = (list(library.handlers), library.propagate)
    yield root
    for handler in root.handlers:
        if handler not in saved[0]:
            handler.close()
    root.handlers, root.level = saved[0], saved[1]
    library.handlers, library.propagate = library_saved


def test_a_library_logs_through_the_root_in_the_framework_format(root_logging):
    library = logging.getLogger("uvicorn.error")
    library.addHandler(logging.NullHandler())
    library.propagate = False

    http.configure_process_logging("INFO")

    assert library.handlers == [] and library.propagate is True
    [handler] = root_logging.handlers
    assert handler.formatter.__class__.__name__ == "ProcessorFormatter"
    assert root_logging.level == logging.INFO


def test_a_library_logger_that_was_turned_off_stays_off(root_logging, monkeypatch):
    access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access, "handlers", [])  # as `uvicorn --no-access-log` leaves it
    monkeypatch.setattr(access, "propagate", False)

    http.configure_process_logging("INFO")

    assert not access.hasHandlers()


def test_with_the_host_logging_the_root_is_left_to_the_host(root_logging, monkeypatch):
    monkeypatch.setattr(http.framework_settings, "sincpro_framework_log_backend", "stdlib")
    hosts = logging.Handler()
    root_logging.handlers = [hosts]

    http.configure_process_logging("INFO")

    assert root_logging.handlers == [hosts]
    assert logging.getLogger("uvicorn.error").propagate is True


def test_with_a_log_file_the_libraries_write_to_it(root_logging, monkeypatch, tmp_path):
    written = tmp_path / "service.log"
    monkeypatch.setattr(http.framework_settings, "sincpro_framework_log_backend", "file")
    monkeypatch.setattr(
        http.framework_settings, "sincpro_framework_log_file_path", str(written)
    )

    http.configure_process_logging("INFO")
    logging.getLogger("uvicorn.error").warning("port in use")
    for handler in root_logging.handlers:
        handler.flush()

    assert "port in use" in written.read_text()


def refusing(status: int, body: bytes):
    """An ASGI app that answers `status` with `body`, in two chunks."""

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": body[:4], "more_body": True})
        await send({"type": "http.response.body", "body": body[4:]})

    return app


def test_a_refusal_carries_what_the_host_describes_from_the_answer(lines):
    def describe(scope, status, body):
        return {
            "answered": body.decode(),
            "agent": dict(scope["headers"])[b"user-agent"].decode(),
        }

    app = http.http_middleware(
        refusing(400, b"Bad Request: no session"), describe=describe, body_bytes=11
    )
    call(app, "/mcp", headers=[(b"user-agent", b"claude-code/2.1")])
    call(http.http_middleware(answering(200), describe=describe), "/mcp")

    refused, served = lines
    assert (refused["answered"], refused["agent"]) == ("Bad Request", "claude-code/2.1")
    assert "answered" not in served


def test_a_description_that_fails_never_fails_the_line(lines):
    def describe(scope, status, body):
        raise KeyError("x")

    call(http.http_middleware(answering(404), describe=describe), "/missing")

    [line] = lines
    assert line["http_status"] == 404 and line["describe_failed"] == "KeyError"


def test_the_line_says_the_size_the_request_declared(lines):
    call(
        http.http_middleware(answering(413)),
        "/uploads",
        headers=[(b"content-length", b"9000")],
    )

    assert lines[0]["request_bytes"] == 9000


def test_what_escaped_before_answering_is_reported_with_its_traceback(lines, monkeypatch):
    reported: list[tuple[str, str]] = []
    monkeypatch.setattr(
        http.process,
        "record_error",
        lambda error, layer: reported.append((str(error), layer)),
    )

    with pytest.raises(RuntimeError):
        call(http.http_middleware(failing), "/boom")

    assert lines[0]["level"] == "exception"
    assert reported == [("the app broke before answering", "asgi")]


def test_a_probe_path_is_never_traced(lines, otel_setup):
    call(http.http_middleware(answering(200)), "/health")
    call(http.http_middleware(answering(200)), "/api")

    assert [span.name for span in otel_setup.get_finished_spans()] == ["POST /api"]


def test_httpx_is_traced_only_when_its_instrumentation_is_installed():
    assert http.instrument_httpx() is False  # not installed here: nothing to trace, no error


def test_a_probe_that_breaks_while_answering_is_written(lines):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("the database went away")

    with pytest.raises(RuntimeError):
        call(http.http_middleware(app), "/readyz")

    assert [line["http_path"] for line in lines] == ["/readyz"]
