from dataclasses import dataclass
from typing import assert_type

from sincpro_framework.ddd import DomainEvent, Entity


@dataclass(kw_only=True)
class InvoiceIssued(DomainEvent):
    number: str = ""


@dataclass(kw_only=True)
class Invoice(Entity):
    number: str = ""

    def issue(self) -> InvoiceIssued:
        return self.record(InvoiceIssued(number=self.number))


def verify_what_is_recorded_answers_with_its_own_type() -> None:
    """The event comes back stamped with its record, and it is still the one that was given."""
    assert_type(Invoice(number="A-1").record(InvoiceIssued()), InvoiceIssued)
