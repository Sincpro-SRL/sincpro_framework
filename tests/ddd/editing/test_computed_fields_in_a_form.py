"""A field computed on every read is the record's, never a form's: what a form reads back —
the values a draft keeps, the values a save applies — leaves it out, so a record read with its
computed field unresolved (`None`) is saved without writing `None` over it."""

from dataclasses import dataclass
from decimal import Decimal

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import computed
from sincpro_framework.ddd.editing.editing import form_values
from sincpro_framework.ddd.entity import Entity


@dataclass
class Account(Entity):
    total: Decimal = Decimal("0")
    paid: Decimal = Decimal("0")
    up_to_date: bool = computed(
        python=lambda account: account.paid >= account.total, default=False
    )


def test_a_form_reads_back_a_record_without_its_computed_fields():
    written = form_values(
        Account, {"id": "a1", "version": 2, "total": "10", "paid": "4", "up_to_date": None}
    )

    assert written == {"total": "10", "paid": "4"}


def test_a_computed_field_says_its_words_as_any_other():
    """A client groups by it and filters by it, so it needs a label there too."""

    @dataclass
    class Issue(Entity):
        closed: bool = computed(
            python=lambda issue: False,
            default=False,
            metadata={
                "label": {"default": "Closed", "es": "Cerrado"},
                "help": {"default": "Whether anything is left to do"},
            },
        )

    declared = MemoryRepository(Issue()).definition(Issue).fields["closed"]

    assert declared.label == {"default": "Closed", "es": "Cerrado"}
    assert declared.help == {"default": "Whether anything is left to do"}
