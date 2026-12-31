"""Where a form is told that a line is wrong: by the line's identity when the form named it by one,
by its place in the form when it did not.

A screen draws the message in the cell the pointer names. A line that was just typed has no identity
on the screen: the one it was given here is news to it.
"""

from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from sincpro_framework import BoundedContext, problem_of
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Edit,
    EditAction,
    Entity,
    EntityCollection,
    EntityEdits,
    ResponseEdit,
    check,
    exceptions,
)


@dataclass
class Tax(Entity):
    rate: Decimal = Decimal("0")

    @check(lambda tax: tax.rate)
    def rate_is_a_part(self) -> None:
        if self.rate > 1:
            raise exceptions.InvalidValue("a rate is a part of one")


@dataclass
class OrderLine(Entity):
    product: str = ""
    quantity: int = 0
    taxes: EntityCollection[Tax] = field(default_factory=EntityCollection)

    @check(lambda line: line.quantity)
    def quantity_is_positive(self) -> None:
        if self.quantity <= 0:
            raise exceptions.InvalidValue("the quantity must be greater than zero")


@dataclass
class Order(Entity):
    customer: str = ""
    lines: EntityCollection[OrderLine] = field(default_factory=EntityCollection)


class ResponseEditOrder(ResponseEdit):
    order: Order


class CommandEditOrder(Edit[Order, ResponseEditOrder]):
    pass


@pytest.fixture
def sales() -> BoundedContext:
    sales = BoundedContext("sales", log_after_execution=False)
    sales.add_dependency("repository", MemoryRepository())
    sales.feature(CommandEditOrder)(EntityEdits[Order])
    return sales


def pointers(sales: BoundedContext, command: CommandEditOrder) -> list[str]:
    """Where the refusal of a save points."""
    with pytest.raises(exceptions.InvalidValue) as refused:
        sales(command)
    return [one.pointer for one in problem_of(refused.value).errors]


def test_a_line_just_typed_is_named_by_its_place_in_the_form(sales: BoundedContext):
    typed = CommandEditOrder(
        values={
            "customer": "Ana",
            "lines": [
                {"product": "pen", "quantity": 2},
                {"product": "paper", "quantity": 0},
            ],
        },
        action=EditAction.SAVE,
    )

    assert pointers(sales, typed) == ["#/values/lines/1/quantity"]


def test_what_is_inside_of_it_is_named_by_its_place_too(sales: BoundedContext):
    typed = CommandEditOrder(
        values={
            "lines": [
                {"product": "pen", "quantity": 2, "taxes": [{"rate": "0.13"}, {"rate": "13"}]}
            ]
        },
        action=EditAction.SAVE,
    )

    assert pointers(sales, typed) == ["#/values/lines/0/taxes/1/rate"]


def test_a_line_the_form_knows_is_named_by_its_identity(sales: BoundedContext):
    stored = sales(
        CommandEditOrder(
            values={"lines": [{"product": "pen", "quantity": 2}]}, action=EditAction.SAVE
        ),
        ResponseEditOrder,
    ).order
    [pen] = stored.lines
    changed = CommandEditOrder(
        id=stored.id,
        values={
            "lines": [
                {"id": pen.id, "product": "pen", "quantity": 0},
                {"product": "paper", "quantity": 0},
            ]
        },
        action=EditAction.SAVE,
    )

    assert pointers(sales, changed) == [
        f"#/values/lines/{pen.id}/quantity",
        "#/values/lines/1/quantity",
    ]


def test_a_line_of_a_draft_is_named_by_the_identity_its_answer_gave(sales: BoundedContext):
    draft = sales(
        CommandEditOrder(
            values={"lines": [{"product": "pen", "quantity": 0}]}, changed=["lines"]
        ),
        ResponseEditOrder,
    )
    assert draft.draft is not None
    [pen] = draft.order.lines
    saved = CommandEditOrder(
        id=draft.order.id, version=draft.draft.version, action=EditAction.SAVE
    )

    assert pointers(sales, saved) == [f"#/values/lines/{pen.id}/quantity"]
