"""What tenancy decided, published beside every operation the way auth's access is — the OpenAPI
operation and the OpenRPC method (`x-sincpro-tenancy`), the gateway's manifest and the MCP tool's
`_meta` — in `tenancy.describe()`'s words: a frontend reads whether it must name a tenant, an agent
whether a tool works in one. A bus with no `Tenancy` publishes nothing of it.
"""

import asyncio
from typing import Any

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.entrypoints import (
    Exposure,
    McpGateway,
    Profile,
    RestGateway,
    RpcGateway,
)
from sincpro_framework.plugins.tenancy import Tenancy


class CommandIssueInvoice(DataTransferObject):
    total: int = 0


class QueryConsolidated(DataTransferObject):
    pass


class QueryHealth(DataTransferObject):
    pass


class ResponseDone(DataTransferObject):
    done: bool = True


def billing(name: str, tenancy: Tenancy | None) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)
    if tenancy is not None:
        tenancy.on(bus)
    declared = tenancy or Tenancy()

    @bus.feature(CommandIssueInvoice)
    @declared.isolated
    class IssueInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> ResponseDone:
            return ResponseDone()

    @bus.feature(QueryConsolidated)
    @declared.without_tenant(reason="a consolidated report")
    class Consolidated(Feature):
        def execute(self, dto: QueryConsolidated) -> ResponseDone:
            return ResponseDone()

    @bus.feature(QueryHealth)
    class Health(Feature):
        def execute(self, dto: QueryHealth) -> ResponseDone:
            return ResponseDone()

    return bus


EXPECTED = {
    "CommandIssueInvoice": "isolated",
    "QueryConsolidated": "across tenants: a consolidated report",
    "QueryHealth": "undeclared: isolated by the bus",
}


@pytest.fixture
def bus() -> BoundedContext:
    return billing("published-billing", Tenancy())


def test_the_openapi_operation_says_what_tenancy_does_with_it(bus):
    document = RestGateway([bus], profile=Profile.RPC).app().openapi()

    published = {
        operation["x-sincpro-dto"]: operation.get("x-sincpro-tenancy")
        for path in document["paths"].values()
        for operation in path.values()
    }
    assert published == EXPECTED


def test_the_openrpc_method_and_the_manifest_say_it_too(bus):
    gateway = RpcGateway({"billing": bus}, exposure=Exposure.CATALOG)

    methods = gateway.discover()["methods"]
    assert {
        one["x-sincpro-dto"]: one["x-sincpro-tenancy"]
        for one in methods
        if "x-sincpro-dto" in one
    } == EXPECTED
    assert {
        one.command.rsplit(".", 1)[1]: one.tenancy for one in gateway.manifest()
    } == EXPECTED


def test_the_mcp_tool_carries_it_in_its_meta(bus):
    fastmcp = pytest.importorskip("fastmcp")
    server = McpGateway([bus], exposure=Exposure.CATALOG).server()

    async def listed() -> list[Any]:
        async with fastmcp.Client(server) as client:
            return await client.list_tools()

    published = {
        tool.name: (tool.meta or {}).get("x-sincpro-tenancy")
        for tool in asyncio.run(listed())
    }
    assert sorted(value for value in published.values() if value) == sorted(EXPECTED.values())


def test_a_bus_with_no_tenancy_publishes_nothing_of_it():
    bus = billing("published-no-tenancy", None)

    document = RestGateway([bus], profile=Profile.RPC).app().openapi()
    operations = [one for path in document["paths"].values() for one in path.values()]

    assert operations and all("x-sincpro-tenancy" not in one for one in operations)
    assert Tenancy.of(bus) is None
