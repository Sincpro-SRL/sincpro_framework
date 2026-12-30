"""Where a class or a function is defined, as one text: what a message, a cache tag, a policy and a
stored row name it by."""

from sincpro_framework.common.naming import qualified_name


class Invoice:
    class Line:
        pass

    def total(self) -> int:
        return 0


def notify_owner() -> None:
    pass


def test_a_class_and_a_function_are_named_by_their_module_and_their_place_in_it():
    assert qualified_name(Invoice) == f"{__name__}.Invoice"
    assert qualified_name(Invoice.Line) == f"{__name__}.Invoice.Line"
    assert qualified_name(Invoice.total) == f"{__name__}.Invoice.total"
    assert qualified_name(notify_owner) == f"{__name__}.notify_owner"


def test_an_instance_is_named_by_its_class():
    assert qualified_name(Invoice()) == f"{__name__}.Invoice"
