"""A program packed without its source reads its conditions and its formulas all the same."""

import sys
from types import ModuleType

import pytest

from sincpro_framework.ddd.criteria import All, Condition, Operator, Through
from sincpro_framework.ddd.criteria.domain.written import WrittenModule
from sincpro_framework.ddd.criteria.services import written
from sincpro_framework.ddd.criteria.services.formulas import formula_of
from sincpro_framework.ddd.criteria.services.predicates import expression_of, lambda_of
from sincpro_framework.ddd.entity.declarations import presentation_of
from sincpro_framework.exceptions import ProgrammingError

SOURCE = '''\
"""What a shop sells: «café» first."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sincpro_framework.ddd import Entity, Presentation, When
from sincpro_framework.ddd import compute as computed_by

# A page of this file ends here, and it is not a line: \f
LIMIT = 100


def over(limit):
    return lambda sale: sale.total > limit


@dataclass
class Line(Entity):
    qty: int = 0
    price: Decimal = Decimal("0")
    amount: Decimal = Decimal("0")

    @computed_by(lambda line: line.amount, depends=lambda line: [line.qty, line.price])
    def amount_of(self) -> Decimal:
        """What it adds to the sale."""
        return self.qty * self.price


@dataclass
class Sale(Entity):
    total: int = 0
    paid: int = 0
    note: str = ""
    lines: list[Line] = field(default_factory=list)

    presentation = Presentation["Sale"](
        readonly_when=lambda sale: [
            When(sale.paid > 0, sale.total),
            When(
                sale.total >= LIMIT,  # a comment, with a )
                sale.note,
            ),
        ],
    )


BIG = lambda sale: sale.total > LIMIT and sale.note != "ñandú"
PAIR = (lambda sale: sale.total > 1), (lambda sale: sale.total > 2)
MANY = lambda sale: (
    any(line.qty > 10 for line in sale.lines)
)
OVER_SEVEN = over(7)
NAMED = lambda sale: sale.note == "é"; ALSO = lambda sale: sale.paid == 0
'''


def more(field: str, than: int) -> Condition:
    return Condition(field=field, operator=Operator.GT, value=than)


@pytest.fixture
def packed(monkeypatch):
    """The module as PyInstaller leaves it: compiled, under a name that is no file, with the text of
    its functions apart. The text is a JSON's, as it travels."""
    module = ModuleType("shop_of_the_customer.sales")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(written, "_carried", {})
    travelled = WrittenModule.model_validate_json(WrittenModule.of(SOURCE).model_dump_json())
    written.carry({module.__name__: travelled})
    exec(compile(SOURCE, "shop_of_the_customer/sales.py", "exec"), module.__dict__)
    return module


def test_an_entity_with_a_condition_says_when_each_field_is_read_only(packed):
    """Without the text it was refused as soon as it was declared, and the program did not start."""
    assert presentation_of(packed.Sale).readonly_when == {
        "total": more("paid", 0),
        "note": Condition(field="total", operator=Operator.GTE, value=100),
    }


@pytest.mark.parametrize(
    ("name", "said"),
    [
        (
            "BIG",
            All(
                all=[
                    more("total", 100),
                    Condition(field="note", operator=Operator.NE, value="ñandú"),
                ]
            ),
        ),
        ("OVER_SEVEN", more("total", 7)),
        ("NAMED", Condition(field="note", value="é")),
        ("MANY", Through(through="lines", selection=more("qty", 10))),
        ("ALSO", Condition(field="paid", value=0)),
    ],
)
def test_a_condition_says_what_it_said_in_its_file(packed, name, said):
    assert expression_of(packed.Sale, getattr(packed, name)) == said


def test_two_on_one_line_are_told_apart(packed):
    first, second = packed.PAIR

    assert expression_of(packed.Sale, first) == more("total", 1)
    assert expression_of(packed.Sale, second) == more("total", 2)


def test_a_computation_keeps_its_formula(packed):
    """Lost in silence, a form stopped adding up while it was typed."""
    assert formula_of(packed.Line.amount_of) == {
        "op": "*",
        "args": [{"$": "field", "name": "qty"}, {"$": "field", "name": "price"}],
    }


def test_only_the_text_of_those_functions_travels():
    text = WrittenModule.of(SOURCE).model_dump_json()

    assert "sale.total >= LIMIT" in text
    assert "What a shop sells" not in text and "class Sale" not in text


def test_a_program_that_carries_nothing_says_what_is_missing(packed, monkeypatch):
    monkeypatch.setattr(written, "_carried", {})

    with pytest.raises(ProgrammingError, match="the source of this lambda is not there"):
        lambda_of(packed.BIG)
    assert formula_of(packed.Line.amount_of) is None
