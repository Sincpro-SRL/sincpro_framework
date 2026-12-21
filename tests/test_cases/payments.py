"""A payments context guarded by an `AccessControl`, published on every wire a test case has a
client for — what the test cases of the clients run through.

    collect     a Command, refused past the dues owed — published on REST, JSON-RPC and MCP
    dues        a Query, read with `GET`, a field of its path and a list — REST and JSON-RPC
    reverse     a Command published on no wire — the bus alone answers it
"""

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.auth import AccessControl, Credentials, Identity, Permission, security
from sincpro_framework.auth.server import StaticProvider
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.query import Query
from sincpro_framework.entrypoints import (
    FastApiGateway,
    McpBinding,
    McpGateway,
    RpcBinding,
    RpcGateway,
)
from sincpro_framework.entrypoints.domain.surface import Exposure


class PaymentsPermission(Permission):
    COLLECT = "payments.dues.collect"


class CommandCollect(DataTransferObject):
    member_id: str
    dues: int


class ResponseCollect(DataTransferObject):
    covered: int
    by: str


class QueryDues(Query):
    member_id: str
    months: list[int] = []


class ResponseDues(DataTransferObject):
    member_id: str
    months: list[int]


class CommandReverse(DataTransferObject):
    receipt_id: str


class ResponseReverse(DataTransferObject):
    reversed: str


OWED = 3
COUNTER = Credentials(transport="http", headers={"authorization": "Bearer counter-token"})
"""The counter of the college: may collect."""
VISITOR = Credentials(transport="http", headers={"authorization": "Bearer visitor-token"})
"""Signed in, and may collect nothing."""

auth = AccessControl[PaymentsPermission](
    providers=StaticProvider(
        {
            "counter-token": Identity.user(
                "user:counter", permissions={PaymentsPermission.COLLECT}
            ),
            "visitor-token": Identity.user("user:visitor"),
        }
    )
)
payments = UseFramework("payments", log_after_execution=False)


@payments.feature(CommandCollect)
@auth.requires(PaymentsPermission.COLLECT)
class Collect(Feature):
    def execute(self, dto: CommandCollect) -> ResponseCollect:
        if dto.dues > OWED:
            raise exceptions.DomainError(f"only {OWED} dues are owed")
        return ResponseCollect(covered=dto.dues, by=security.identity.subject)


@payments.feature(QueryDues)
@auth.authenticated
class Dues(Feature):
    def execute(self, dto: QueryDues) -> ResponseDues:
        return ResponseDues(member_id=dto.member_id, months=dto.months)


@payments.feature(CommandReverse)
@auth.authenticated
class Reverse(Feature):
    def execute(self, dto: CommandReverse) -> ResponseReverse:
        return ResponseReverse(reversed=dto.receipt_id)


auth.on(payments)


def gateways() -> list:
    """FastAPI and JSON-RPC publish `collect` and `dues`, MCP only `collect`, and none of them
    `reverse` — a gateway for each client a test case can run through."""
    api = FastApiGateway([payments], exposure=Exposure.DECLARED)
    api.route(CommandCollect, "POST /dues/collect")
    api.route(QueryDues, "GET /members/{member_id}/dues")
    rpc = (
        RpcGateway([payments])
        .bind(CommandCollect, RpcBinding())
        .bind(QueryDues, RpcBinding())
    )
    mcp = McpGateway([payments]).bind(CommandCollect, McpBinding())
    return [api, rpc, mcp]
