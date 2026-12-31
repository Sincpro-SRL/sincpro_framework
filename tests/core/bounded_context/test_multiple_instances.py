"""Test multiple instances of a container."""

from sincpro_framework import BoundedContext, DataTransferObject, Feature


class Command1(DataTransferObject):
    pass


class Command2(DataTransferObject):
    pass


f1 = BoundedContext("app-1")
f2 = BoundedContext("app-2")


@f1.feature(Command1)
class FeatApp1(Feature):
    def execute(self, dto):
        pass


@f2.feature(Command2)
class FeatApp2(Feature):
    def execute(self, dto):
        pass


def test_multiple_instances():
    """Multiples"""

    f1.build_root_bus()
    f2.build_root_bus()

    assert f1.bus is not None
    assert f2.bus is not None
    assert (
        f1.bus.feature_bus.feature_registry.keys()
        != f2.bus.feature_bus.feature_registry.keys()
    )
