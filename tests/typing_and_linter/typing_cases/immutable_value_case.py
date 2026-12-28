"""An `ImmutableDataTransferObject` is a dictionary's key and a member of a set for a type checker
too, whatever is declared on it — a subclass, a generic, one with pydantic's options."""

from sincpro_framework import ImmutableDataTransferObject


class DeliverySlot(ImmutableDataTransferObject):
    warehouse: str
    hours: int = 1


class NumberedSlot(DeliverySlot, extra="forbid"):
    number: int = 0


class Wrapped[Value](ImmutableDataTransferObject):
    value: Value


booked: dict[DeliverySlot, str] = {DeliverySlot(warehouse="north"): "ana"}
numbered: set[NumberedSlot] = {NumberedSlot(warehouse="north", number=2)}
wrapped = {Wrapped(value=3), Wrapped(value=4)}
longer: DeliverySlot = DeliverySlot(warehouse="north").model_copy(update={"hours": 2})
