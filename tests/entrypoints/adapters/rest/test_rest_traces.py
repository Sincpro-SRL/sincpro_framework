"""What a request leaves in the traces: the framework's span and its use case's, and never its
query — whichever version of FastAPI is installed."""

import pytest
from fastapi.testclient import TestClient

from sincpro_framework import BoundedContext, DataTransferObject, Feature, ReadOnly
from sincpro_framework.entrypoints import RestGateway, rest
from sincpro_framework.observability.http import http_middleware


class QueryPrice(ReadOnly):
    token: str = ""


class ResponsePrice(DataTransferObject):
    price: int


@pytest.fixture
def client() -> TestClient:
    shop = BoundedContext("shop")

    @rest.get("/price")
    @shop.feature(QueryPrice)
    class ReadPrice(Feature):
        def execute(self, dto: QueryPrice) -> ResponsePrice:
            return ResponsePrice(price=1)

    return TestClient(http_middleware(RestGateway({"shop": shop}).app()))


def test_a_request_is_traced_once_and_its_query_is_in_no_span(client, otel_setup):
    assert client.get("/shop/price", params={"token": "s3cr3t"}).json() == {"price": 1}

    spans = otel_setup.get_finished_spans()
    assert sorted(span.kind.name for span in spans) == ["INTERNAL", "SERVER"]
    assert "s3cr3t" not in str([span.attributes for span in spans])


def test_a_probe_leaves_no_span(client, otel_setup):
    assert client.get("/healthz").status_code == 200

    assert otel_setup.get_finished_spans() == ()
