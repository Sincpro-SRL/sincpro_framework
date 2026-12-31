"""A record rule that applies only while a use case runs — `record_rule(..., within=(UseCase,))`:

- it exists only while that use case — by its Command or its handler — or one nested in it runs,
  and grants or restricts there like any rule; outside it, it does not exist;
- it never applies because of what a caller wrote in the context;
- a cached read inside the use case is keyed apart from the same caller's outside it;
- `describe()` lists where it applies; `verify()` names a rule within a use case no guarded bus
  runs.
"""

from dataclasses import dataclass

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Entity,
    EntityReads,
    Operator,
    ResponsePaginatedQuery,
    Search,
    Sort,
)
from sincpro_framework.plugins.auth import AccessControl, Permission
from sincpro_framework.plugins.auth.access_control.services.data_access import (
    RecordRules,
    RunningUseCases,
)
from sincpro_framework.plugins.auth.access_control.services.decisions import Decisions
from sincpro_framework.test_environment.unit import granting

PAYING = ["ACTIVE", "LATE"]


class MemberPermission(Permission):
    BROWSE = "members.browse"
    PAYMENTS = "members.payments"


@dataclass
class Member(Entity):
    name: str = ""
    ci: str = ""
    status: str = "ACTIVE"


class ResponseMembers(ResponsePaginatedQuery):
    members: list[Member]


class QueryListMembers(Search[Member, ResponseMembers]):
    pass


class CommandGenerateDues(DataTransferObject):
    pass


class CommandCountPayers(DataTransferObject):
    pass


class CommandNobodyRuns(DataTransferObject):
    """A use case no bus of these tests registers."""


class ResponseNames(DataTransferObject):
    names: list[str]


def members() -> list[Member]:
    return [
        Member(name="Ana", ci="12345678", status="ACTIVE"),
        Member(name="Bea", ci="87654321", status="LATE"),
        Member(name="Cid", ci="11112222", status="RETIRED"),
    ]


def guarded(auth: AccessControl[MemberPermission]) -> BoundedContext:
    bus = BoundedContext("members-dues", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository().add(*members()))

    @bus.feature(QueryListMembers)
    class Members(EntityReads[Member]):
        pass

    @bus.feature(CommandCountPayers)
    class CountPayers(Feature):
        def execute(self, dto: CommandCountPayers) -> ResponseNames:
            found = self.repository.search(Member, Criteria(order=(Sort(field="name"),)))
            return ResponseNames(names=[one.name for one in found.items])

    @bus.app_service(CommandGenerateDues)
    @auth.requires(MemberPermission.PAYMENTS)
    class GenerateDues(ApplicationService):
        def execute(self, dto: CommandGenerateDues) -> ResponseNames | None:
            return self.feature_bus.execute(CommandCountPayers(), ResponseNames)

    auth.on(bus)
    return bus


def cashier():
    return granting(MemberPermission.PAYMENTS, subject="user:cashier")


# --- record rules within a use case -----------------------------------------------------------


def within_dues() -> AccessControl[MemberPermission]:
    auth = AccessControl[MemberPermission]()
    auth.record_rule(Member, granted_by=MemberPermission.BROWSE, name="every member")
    auth.record_rule(
        Member,
        Condition(field="status", value=PAYING, operator=Operator.IN),
        granted_by=MemberPermission.PAYMENTS,
        within=(CommandGenerateDues,),
        name="who pays",
    )
    return auth


def test_a_rule_within_a_use_case_grants_only_while_it_runs_and_in_what_it_calls():
    bus = guarded(within_dues())

    with cashier():
        inside = bus(CommandGenerateDues(), ResponseNames)
        outside = bus(CommandCountPayers(), ResponseNames)
        browsed = bus(QueryListMembers(), ResponseMembers)

    assert inside is not None and inside.names == ["Ana", "Bea"]
    assert outside is not None and outside.names == []
    assert browsed is not None and browsed.members == []


def test_a_use_case_is_named_by_its_command_or_by_its_handler():
    auth = AccessControl[MemberPermission]()
    bus = guarded(auth)
    handler = bus.handler_of(CommandGenerateDues)
    assert handler is not None
    auth.record_rule(
        Member,
        Condition(field="status", value=PAYING, operator=Operator.IN),
        granted_by=MemberPermission.PAYMENTS,
        within=(handler,),
        name="who pays",
    )

    with cashier():
        inside = bus(CommandGenerateDues(), ResponseNames)

    assert inside is not None and inside.names == ["Ana", "Bea"]


def test_a_rule_that_restricts_within_a_use_case_holds_only_there():
    auth = AccessControl[MemberPermission]()
    auth.record_rule(
        Member, granted_by=MemberPermission.PAYMENTS, name="every member, for payments"
    )
    auth.record_rule(
        Member,
        Condition(field="status", value=PAYING, operator=Operator.IN),
        within=(CommandGenerateDues,),
        name="dues only for who pays",
    )
    bus = guarded(auth)

    with cashier():
        inside = bus(CommandGenerateDues(), ResponseNames)
        outside = bus(CommandCountPayers(), ResponseNames)

    assert inside is not None and inside.names == ["Ana", "Bea"]
    assert outside is not None and outside.names == ["Ana", "Bea", "Cid"]


def test_what_a_caller_writes_in_the_context_never_puts_a_use_case_in_play():
    bus = guarded(within_dues())

    said = {"RunningUseCases": "CommandGenerateDues", "use_case": "GenerateDues"}
    with bus.context(said), cashier():
        answer = bus(CommandCountPayers(), ResponseNames)

    assert answer is not None and answer.names == []


def test_a_read_inside_a_use_case_is_keyed_apart_from_the_same_caller_outside_it():
    auth = within_dues()
    rules = RecordRules(auth, Decisions(auth))

    with cashier():
        outside = rules.caller_key()
        with RunningUseCases.entered(CommandGenerateDues):
            inside = rules.caller_key()
        with RunningUseCases.entered(CommandCountPayers):
            elsewhere = rules.caller_key()

    assert outside is not None and inside is not None
    assert inside != outside
    assert elsewhere == outside


def test_describe_lists_where_a_rule_applies_and_verify_names_a_use_case_no_bus_runs():
    auth = within_dues()
    guarded(auth)

    auth.record_rule(
        Member,
        granted_by=MemberPermission.PAYMENTS,
        within=(CommandNobodyRuns,),
        name="ghost",
    )

    assert auth.describe().record_rules["Member"] == [
        "every member — granted by members.browse",
        "who pays — granted by members.payments — within " f"{__name__}.CommandGenerateDues",
        f"ghost — granted by members.payments — within {__name__}.CommandNobodyRuns",
    ]
    assert [one for one in auth.verify() if "ghost" in one] == [
        f"the record rule ghost is within {__name__}.CommandNobodyRuns, which runs on no bus "
        "this AccessControl guards: it never applies"
    ]
