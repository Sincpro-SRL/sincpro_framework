"""The Open Host Service: a bounded context hosted for other services however this process runs.

`THREAD` beside the rest of the process — a REST API's lifespan; `PROCESS` in a subprocess of its
own, tied to this one. Each answers an `OpenHost` whose `stop()` ends it.
"""

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.remote_execution import Attach, HostTls, serve_bounded_contexts
from sincpro_framework.remote_execution.domain import exceptions

HOSTED = """
import os

from sincpro_framework import DataTransferObject, Feature, BoundedContext


class CommandWhere(DataTransferObject):
    pass


class ResponseWhere(DataTransferObject):
    pid: int
    context: str


billing = BoundedContext("hosts-billing", log_after_execution=False)
catalog = BoundedContext("hosts-catalog", log_after_execution=False)


@billing.feature(CommandWhere)
class BillingWhere(Feature):
    def execute(self, dto: CommandWhere) -> ResponseWhere:
        return ResponseWhere(pid=os.getpid(), context="billing")


@catalog.feature(CommandWhere)
class CatalogWhere(Feature):
    def execute(self, dto: CommandWhere) -> ResponseWhere:
        return ResponseWhere(pid=os.getpid(), context="catalog")
"""


class CommandPing(DataTransferObject):
    pass


class ResponsePing(DataTransferObject):
    pid: int


def _ping(name: str) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)

    @bus.feature(CommandPing)
    class Ping(Feature):
        def execute(self, dto: CommandPing) -> ResponsePing:
            return ResponsePing(pid=os.getpid())

    return bus


@pytest.fixture
def hosted_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    """A context module on disk, imported here and importable by a fresh process."""
    import importlib

    (tmp_path / "hosts_contexts.py").write_text(HOSTED)
    monkeypatch.syspath_prepend(str(tmp_path))
    module = importlib.import_module("hosts_contexts")
    yield module
    sys.modules.pop("hosts_contexts", None)


def test_a_thread_host_answers_until_it_is_stopped():
    host = _ping("hosts-thread").serve("127.0.0.1:0", Attach.THREAD)
    caller = _ping("hosts-thread")
    caller.hosted_by(f"grpc://{host.address}?timeout=5")

    assert caller(CommandPing(), ResponsePing).pid == os.getpid()

    host.stop(0)
    with pytest.raises(exceptions.BoundedContextUnavailable):
        caller(CommandPing(), ResponsePing)


def test_one_host_serves_several_contexts():
    host = serve_bounded_contexts(
        [_ping("hosts-one"), _ping("hosts-two")], "127.0.0.1:0", Attach.THREAD
    )
    try:
        for name in ("hosts-one", "hosts-two"):
            caller = _ping(name)
            caller.hosted_by(f"grpc://{host.address}")
            assert caller(CommandPing(), ResponsePing).pid == os.getpid()
    finally:
        host.stop(0)


def test_two_hosts_never_share_one_port():
    """Sharing it (`SO_REUSEPORT`, gRPC's default) would hand each connection to either of them."""
    first = _ping("hosts-first").serve("127.0.0.1:0", Attach.THREAD)
    try:
        with pytest.raises(RuntimeError, match="[Bb]ind"):
            _ping("hosts-second").serve(first.address, Attach.THREAD)
    finally:
        first.stop()


def test_a_process_host_answers_from_its_own_process_by_import_path(hosted_module):
    host = serve_bounded_contexts(
        ["hosts_contexts:billing", "hosts_contexts:catalog"], "127.0.0.1:0", Attach.PROCESS
    )
    assert host.pid != os.getpid()
    try:
        for name in ("billing", "catalog"):
            caller: BoundedContext = getattr(hosted_module, name)
            caller.hosted_by(f"grpc://{host.address}?timeout=10")
            where = caller(hosted_module.CommandWhere(), hosted_module.ResponseWhere)
            assert where.pid != os.getpid() and where.context == name
    finally:
        host.stop(1)

    with pytest.raises(exceptions.BoundedContextUnavailable):
        hosted_module.billing(hosted_module.CommandWhere(), hosted_module.ResponseWhere)


def test_a_bus_hosted_in_a_process_is_found_by_the_module_that_holds_it(hosted_module):
    host = hosted_module.billing.serve("127.0.0.1:0", Attach.PROCESS)
    try:
        hosted_module.billing.hosted_by(f"grpc://{host.address}?timeout=10")
        where = hosted_module.billing(
            hosted_module.CommandWhere(), hosted_module.ResponseWhere
        )
        assert where.pid != os.getpid()
    finally:
        host.stop(1)


def test_a_process_host_that_cannot_start_says_why():
    with pytest.raises(RuntimeError, match="could not start: ModuleNotFoundError"):
        serve_bounded_contexts(["nowhere_to_be_found:billing"], "127.0.0.1:0", Attach.PROCESS)


def test_a_bus_no_module_holds_cannot_be_hosted_in_a_process():
    with pytest.raises(ValueError, match="module:attribute"):
        _ping("hosts-orphan").serve("127.0.0.1:0", Attach.PROCESS)


PARENT = """
import json
import time

from sincpro_framework.remote_execution import Attach, HostTls, serve_bounded_contexts

host = serve_bounded_contexts(["hosts_contexts:billing"], "127.0.0.1:0", Attach.PROCESS)
print(json.dumps({"child": host.pid}), flush=True)
time.sleep(60)
"""


def test_a_process_host_stops_when_its_parent_dies(tmp_path: Path, hosted_module):
    (tmp_path / "parent.py").write_text(PARENT)
    parent = subprocess.Popen(
        [sys.executable, str(tmp_path / "parent.py")],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert parent.stdout is not None
    said = next(line for line in parent.stdout if line.startswith('{"child"'))
    child = json.loads(said)["child"]

    parent.kill()
    parent.wait(10)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and _alive(child):
        time.sleep(0.2)

    assert not _alive(child)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _certificate(folder: Path) -> HostTls:
    """A self-signed certificate for `localhost` and 127.0.0.1, written as PEM files."""
    pytest.importorskip("cryptography")
    import ipaddress
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    chain, private = folder / "host.pem", folder / "host.key"
    chain.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return HostTls(str(chain), str(private))


def _speaks_tls(address: str, tls: HostTls) -> bool:
    """Whether a TLS channel trusting `tls`'s certificate reaches `address`, and a plaintext one
    does not."""
    import grpc

    port = address.rpartition(":")[2]
    trusted = grpc.ssl_channel_credentials(Path(tls.certificate_chain).read_bytes())
    with grpc.secure_channel(f"localhost:{port}", trusted) as secure:
        grpc.channel_ready_future(secure).result(timeout=10)
    with grpc.insecure_channel(f"127.0.0.1:{port}") as plain:
        try:
            grpc.channel_ready_future(plain).result(timeout=1)
        except grpc.FutureTimeoutError:
            return True
    return False


def test_a_host_given_tls_answers_over_tls_only(tmp_path):
    tls = _certificate(tmp_path)
    host = _ping("hosts-tls").serve("127.0.0.1:0", Attach.THREAD, tls)
    try:
        assert _speaks_tls(host.address, tls)
    finally:
        host.stop(0)


def test_a_process_host_given_tls_answers_over_tls_only(hosted_module, tmp_path):
    tls = _certificate(tmp_path)
    host = serve_bounded_contexts(
        ["hosts_contexts:billing"], "127.0.0.1:0", Attach.PROCESS, tls
    )
    try:
        assert _speaks_tls(host.address, tls)
    finally:
        host.stop(1)
