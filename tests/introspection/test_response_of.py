"""`response_of`: what a handler answers to a Command, read off its declarations."""

from sincpro_framework import DataTransferObject, Feature
from sincpro_framework.introspection.inspector import response_of


class CommandMarkPaid(DataTransferObject):
    invoice_id: str


class ResponseMarkPaid(DataTransferObject):
    paid: bool


class CommandNothingSaid(DataTransferObject):
    pass


class MarksPaid(Feature):
    def execute(self, dto: CommandMarkPaid) -> ResponseMarkPaid:
        return ResponseMarkPaid(paid=True)


class InvoiceOperations:
    """A handler answering each Command by a method of its own, as `EntityReads` does."""

    def mark_paid(self, dto: CommandMarkPaid) -> ResponseMarkPaid:
        return ResponseMarkPaid(paid=True)


def test_the_execute_annotation_says_it():
    assert response_of(MarksPaid, CommandMarkPaid) is ResponseMarkPaid


def test_the_method_that_takes_the_command_says_it():
    assert response_of(InvoiceOperations, CommandMarkPaid) is ResponseMarkPaid


def test_nothing_said_is_none():
    assert response_of(InvoiceOperations, CommandNothingSaid) is None
