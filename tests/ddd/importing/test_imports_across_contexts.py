"""Records naming a record of another bounded context — a key to a `Reference` — imported and
exported as demo data is loaded: the members' context first, the payments naming them after,
each record named by the identity the other context gave it, carried and never looked up.

Both contexts share one store, as a project of several contexts over one database does: the
payments' import could read the members, and does not.
"""

import csv
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from sincpro_framework import Preview, UseFramework
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Entity,
    EntityID,
    EntityImports,
    EntityKey,
    Export,
    ExportFormat,
    Import,
    ImportFormat,
    Reference,
    ResponseImport,
    Streamed,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.entity import new_entity_id


@dataclass
class RegisteredMember(Entity):
    """The members' context's own entity."""

    document: str
    name: str = ""

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "document"


class Member(Reference, bounded_context="members"):
    """The members' member, as the payments' context names it."""


@dataclass
class Payment(Entity):
    member_id: "EntityID[Member] | None" = None
    witnesses: "list[EntityID[Member]]" = field(default_factory=list)
    badge: "EntityKey[Member]" = ""
    amount: Decimal = Decimal("0")


class CommandImportMembers(Import[RegisteredMember, ResponseImport]):
    pass


class CommandImportPayments(Import[Payment, ResponseImport]):
    pass


class QueryExportPayments(Export[Payment, Streamed]):
    pass


ANA = new_entity_id()
LUIS = new_entity_id()


def contexts(repository: MemoryRepository) -> tuple[UseFramework, UseFramework]:
    members = UseFramework("members", log_after_execution=False)
    members.add_dependency("repository", repository)
    payments = UseFramework("payments", log_after_execution=False)
    payments.add_dependency("repository", repository)

    @members.feature(CommandImportMembers)
    class MemberImports(EntityImports[RegisteredMember]):
        pass

    @payments.feature([CommandImportPayments, QueryExportPayments])
    class PaymentImports(EntityImports[Payment]):
        pass

    return members, payments


def by_amount(repository: MemoryRepository) -> list[Payment]:
    return sorted(repository.fetch_all(Payment), key=lambda one: one.amount)


def test_demo_data_names_another_contexts_records_by_their_identity_and_exports_back():
    repository = MemoryRepository()
    members, payments = contexts(repository)
    members(
        CommandImportMembers(
            content=f"id,document,name\n{ANA},100,Ana\n{LUIS},200,Luis\n".encode(),
            format=ImportFormat.CSV,
        ),
        ResponseImport,
    )
    content = json.dumps(
        [
            {"member_id": ANA, "witnesses": f"{LUIS},{ANA}", "badge": "A-7", "amount": "150"},
            {"member_id": {"id": LUIS}, "witnesses": [{"id": ANA}], "amount": "300"},
        ]
    ).encode()

    rehearsed = payments(
        CommandImportPayments(content=content, format=ImportFormat.JSON, dry_run=True),
        Preview,
    )
    done = payments(
        CommandImportPayments(content=content, format=ImportFormat.JSON), ResponseImport
    )
    exported = b"".join(payments(QueryExportPayments(format=ExportFormat.CSV), Streamed))
    again = payments(
        CommandImportPayments(content=exported, format=ImportFormat.CSV), ResponseImport
    )

    assert rehearsed.data["created"] == 2
    assert (done.created, done.skipped) == (2, [])
    first, second = by_amount(repository)
    assert (first.member_id, first.witnesses, first.badge) == (ANA, [LUIS, ANA], "A-7")
    assert (second.member_id, second.witnesses, second.badge) == (LUIS, [ANA], "")
    written = list(csv.reader(io.StringIO(exported.decode("utf-8-sig"))))
    assert written[0] == ["id", "member_id", "witnesses", "badge", "amount"]
    assert sorted(row[1:3] for row in written[1:]) == sorted(
        [[ANA, f"{LUIS},{ANA}"], [LUIS, ANA]]
    )
    assert (again.created, again.updated, again.unchanged) == (0, 0, 2)


@pytest.mark.parametrize(
    "named, pointer",
    [
        ({"member_id": {"@key": "base.ana"}}, "#/content/0/member_id"),
        ({"member_id": {"document": "100"}}, "#/content/0/member_id"),
        ({"witnesses": [ANA, {"@key": "base.ana"}]}, "#/content/0/witnesses/1"),
    ],
)
def test_a_key_that_needs_a_lookup_in_another_context_is_refused_at_its_cell(named, pointer):
    repository = MemoryRepository()
    _, payments = contexts(repository)
    content = json.dumps([named, {"member_id": ANA, "amount": "50"}]).encode()

    done = payments(
        CommandImportPayments(content=content, format=ImportFormat.JSON, skip_invalid=True),
        ResponseImport,
    )

    assert done.created == 1
    (skipped,) = done.skipped
    assert skipped.pointer == pointer
    assert "members bounded context" in skipped.detail
    assert by_amount(repository)[0].member_id == ANA


def test_an_identity_that_is_not_one_is_refused_by_its_field():
    _, payments = contexts(MemoryRepository())

    with pytest.raises(ddd_exceptions.ImportRefused) as refused:
        payments(
            CommandImportPayments(
                content=b"member_id,amount\n100,50\n", format=ImportFormat.CSV
            ),
            ResponseImport,
        )

    assert "member_id" in str(refused.value)
