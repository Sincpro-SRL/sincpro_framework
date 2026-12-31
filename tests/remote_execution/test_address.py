"""Where a bounded context is hosted: an address, and the context map — the conf file's list,
`SINCPRO_CONTEXT_MAP` winning per context — that names one per context."""

import pytest
from pydantic import ValidationError

from sincpro_framework import BoundedContext
from sincpro_framework.remote_execution import HostedAt, Scheme
from sincpro_framework.remote_execution.domain import exceptions
from sincpro_framework.remote_execution.infrastructure.configuration import (
    _configured,
    configured_host,
)
from sincpro_framework.settings import (
    BoundedContextAddress,
    FrameworkSettings,
    framework_settings,
)


def test_an_address_is_read_into_its_wire_its_host_and_its_deadline():
    assert HostedAt.parse("grpc://10.0.0.5:50051?timeout=5") == HostedAt(
        Scheme.GRPC, "10.0.0.5:50051", 5.0
    )
    assert HostedAt.parse(" https://catalog.example:443 ") == HostedAt(
        Scheme.HTTPS, "catalog.example:443", 30.0
    )
    assert str(HostedAt(Scheme.HTTP, "c:8000", 2)) == "http://c:8000?timeout=2"
    assert HostedAt.parse("grpcs://billing.example:443") == HostedAt(
        Scheme.GRPCS, "billing.example:443", 30.0
    )


def test_the_environment_names_each_context_and_its_address():
    assert HostedAt.parse_all(
        "billing=grpc://10.0.0.5:50051?timeout=5, catalog=http://catalog:8000"
    ) == {
        "billing": HostedAt(Scheme.GRPC, "10.0.0.5:50051", 5.0),
        "catalog": HostedAt(Scheme.HTTP, "catalog:8000", 30.0),
    }
    assert HostedAt.parse_all("") == {} and HostedAt.parse_all("  ,") == {}


def test_a_misspelt_entry_of_the_conf_file_is_refused_when_it_is_loaded():
    with pytest.raises(ValidationError) as refused:
        FrameworkSettings.model_validate(
            {"context_map": [{"bounded_contxt": "catalog", "at": "grpc://c:2"}]}
        )

    where = {".".join(str(one) for one in error["loc"]) for error in refused.value.errors()}
    assert where == {
        "context_map.0.bounded_context",
        "context_map.0.bounded_contxt",
    }


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("grcp://b:1", r"'grcp://b:1': 'grcp' is not a scheme"),
        ("grpc://[::1:50051", r"'grpc://\[::1:50051': Invalid IPv6 URL"),
    ],
)
def test_a_wrong_address_of_the_conf_file_is_refused_by_the_first_bus_naming_its_path(
    monkeypatch, written, said
):
    monkeypatch.delenv("SINCPRO_CONTEXT_MAP", raising=False)
    monkeypatch.setattr(
        framework_settings,
        "context_map",
        [
            BoundedContextAddress(bounded_context="catalog", at="grpc://c:2"),
            BoundedContextAddress(bounded_context="billing", at=written),
        ],
    )
    _configured.cache_clear()
    try:
        with pytest.raises(exceptions.InvalidAddress, match=f"context_map.1.at: {said}"):
            BoundedContext("planning")
    finally:
        _configured.cache_clear()


def test_the_environment_wins_per_context_over_the_conf_file(monkeypatch):
    monkeypatch.delenv("SINCPRO_CONTEXT_MAP", raising=False)
    monkeypatch.setattr(
        framework_settings,
        "context_map",
        [
            BoundedContextAddress(bounded_context="billing", at="grpc://from-the-file:1"),
            BoundedContextAddress(bounded_context="catalog", at="grpc://from-the-file:2"),
        ],
    )
    monkeypatch.setattr(
        framework_settings, "context_map_override", "billing=http://from-env:3"
    )
    _configured.cache_clear()
    try:
        assert configured_host("billing") == HostedAt(Scheme.HTTP, "from-env:3")
        assert configured_host("catalog") == HostedAt(Scheme.GRPC, "from-the-file:2")
        assert configured_host("planning") is None
    finally:
        _configured.cache_clear()


def test_a_wrong_environment_names_the_variable(monkeypatch):
    monkeypatch.setenv("SINCPRO_CONTEXT_MAP", "billing=grpc://billing-svc")
    _configured.cache_clear()
    try:
        with pytest.raises(
            exceptions.InvalidAddress,
            match="SINCPRO_CONTEXT_MAP: billing: 'grpc://billing-svc'",
        ):
            configured_host("billing")
    finally:
        _configured.cache_clear()


def test_an_unknown_option_is_a_warning_and_the_address_still_serves(caplog):
    with caplog.at_level("WARNING", logger="sincpro_framework"):
        hosted = HostedAt.parse("grpc://b:1?timeout=2&retries=3")

    assert hosted == HostedAt(Scheme.GRPC, "b:1", 2.0)
    assert "retries is not an option" in caplog.text


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("billing-svc:50051", "names no scheme — write grpc://billing-svc:50051"),
        ("ftp://b:1", "'ftp' is not a scheme a bounded context is reached by"),
        ("grpc://b", "'grpc://b': 'b' is not <host>:<port>"),
        ("grpc://:1", "':1' is not <host>:<port>"),
        (
            "grpc://b:1/billing",
            "a path (/billing) is not part of a bounded context's address",
        ),
        ("http://b:1?timeout=abc", "timeout=abc is not a number of seconds"),
        ("grpc://b:1?timeout=0", "a timeout of 0s never answers"),
        (
            "grpc://[::1:50051",
            "'grpc://[::1:50051': Invalid IPv6 URL — write grpc://<host>:<port>",
        ),
    ],
)
def test_an_address_no_wire_reaches_is_refused_saying_what_to_write(written, said):
    with pytest.raises(exceptions.InvalidAddress) as refused:
        HostedAt.parse(written)

    assert said in str(refused.value)


def test_an_environment_entry_that_names_no_context_is_refused():
    with pytest.raises(exceptions.InvalidAddress, match="is not <bounded_context>=<address>"):
        HostedAt.parse_all("billing")
    with pytest.raises(exceptions.InvalidAddress, match="is not <bounded_context>=<address>"):
        HostedAt.parse_all("=grpc://b:1")


def test_an_address_built_in_code_is_checked_as_one_read():
    with pytest.raises(exceptions.InvalidAddress, match="'smtp' is not a scheme"):
        HostedAt("smtp", "b:1")  # type: ignore[arg-type]
    with pytest.raises(exceptions.InvalidAddress, match="is not <host>:<port>"):
        HostedAt(Scheme.GRPC, "no-port")
