"""What `apply_values` answers changed is what changed: a line edited in place is a change of
the record that holds it, and a value sent as it is held is no assignment at all."""

from dataclasses import dataclass, field

from sincpro_framework.ddd import apply_values
from sincpro_framework.ddd.entity import Entity


@dataclass
class Line(Entity):
    product: str = ""
    qty: int = 0


@dataclass
class Order(Entity):
    number: str = ""
    lines: list[Line] = field(default_factory=list)


class Watched(Order):
    """An order that counts the assignments it takes, as an ORM marks a record it must write."""

    assigned: list[str]

    def __setattr__(self, name: str, value: object) -> None:
        if hasattr(self, "assigned"):
            self.assigned.append(name)
        super().__setattr__(name, value)


def test_a_line_edited_in_place_is_a_change_of_its_order():
    first, second = Line(product="pan", qty=2), Line(product="leche", qty=1)
    order = Order(number="O-1", lines=[first, second])

    changed = apply_values(order, {"lines": [{"id": second.id, "qty": 5}, {"id": first.id}]})

    assert changed == ("lines",)
    assert second.qty == 5


def test_the_same_lines_in_another_order_are_no_change():
    first, second = Line(product="pan", qty=2), Line(product="leche", qty=1)
    order = Order(number="O-1", lines=[first, second])

    changed = apply_values(order, {"lines": [{"id": second.id}, {"id": first.id}]})

    assert changed == ()


def test_a_value_sent_as_it_is_held_is_not_assigned():
    order = Watched(number="O-1")
    object.__setattr__(order, "assigned", [])

    changed = apply_values(order, {"number": "O-1"})

    assert (changed, order.assigned) == ((), [])
