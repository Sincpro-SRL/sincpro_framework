"""The contract a project runs before moving a context out, proved on the `billing` of these tests —
and shown to catch a context that does not answer the same hosted elsewhere."""

from decimal import Decimal

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.test_environment.unit import HostedBoundedContextContract
from tests.remote_execution.test_across_services import (
    CommandEcho,
    CommandFail,
    CommandIssueInvoice,
    ResponseEcho,
    ResponseIssueInvoice,
    ServedHere,
    _billing,
)


class TestBillingHostedElsewhere(HostedBoundedContextContract):
    def make_context(self) -> BoundedContext:
        return _billing("same", ServedHere([]))

    def calls(self):
        return [
            (
                CommandIssueInvoice(total=Decimal("10.50"), pdf=b"%PDF-1.7"),
                ResponseIssueInvoice,
            ),
            (CommandEcho(data=bytes(range(256))), ResponseEcho),
        ]

    def refusals(self):
        return [CommandFail(how=how) for how in ("domain", "project", "builtin", "custom")]


class CommandWhere(DataTransferObject):
    pass


class ResponseWhere(DataTransferObject):
    place: str


class PlaceDependent(HostedBoundedContextContract):
    """A context whose answer depends on the bus that runs it — what the contract must catch."""

    built = 0

    def make_context(self) -> BoundedContext:
        PlaceDependent.built += 1
        bus = BoundedContext("contract-where", log_after_execution=False)
        bus.add_dependency("place", f"bus-{PlaceDependent.built}")

        @bus.feature(CommandWhere)
        class Where(Feature):
            place: str

            def execute(self, dto: CommandWhere) -> ResponseWhere:
                return ResponseWhere(place=self.place)

        return bus

    def calls(self):
        return [(CommandWhere(), ResponseWhere)]


def test_the_contract_says_which_call_answered_otherwise_hosted():
    with pytest.raises(AssertionError, match="CommandWhere answered"):
        PlaceDependent().test_every_call_is_answered_the_same_hosted_elsewhere()
