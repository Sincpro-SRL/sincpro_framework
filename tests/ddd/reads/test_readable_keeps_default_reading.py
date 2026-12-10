"""A field rule holds what a caller may read; it never decides which relations an answer brings.

Context: `_held` rebuilt every criteria with `specification` in its update, so a criteria that
never named one came back naming `None` — and `Criteria.replaced_by` took that as asked, dropping
the entity's default reading. With any field rule in play, every answer lost its relations.
"""

from sincpro_framework.ddd import Condition, Criteria, Specification
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.reads.readable import readable_criteria


class Producto:
    pass


class SinCosto(FieldAccess):
    def unreadable(self, aggregate: type) -> frozenset[str]:
        return frozenset({"costo"}) if aggregate is Producto else frozenset()


DEFAULT = Criteria(specification=Specification.model_validate({"variantes": {}}))


def test_a_criteria_that_names_no_specification_keeps_the_entity_s_default_reading():
    pedida = Criteria(selection=Condition(field="nombre", value="Polo"))
    with FieldAccess.applied(SinCosto()):
        held, _ = readable_criteria(Producto, pedida)

    assert "specification" not in held.model_fields_set
    assert DEFAULT.replaced_by(held).specification == DEFAULT.specification


def test_a_specification_the_caller_named_is_still_the_one_held():
    propia = Specification.model_validate({"nombre": {}})
    with FieldAccess.applied(SinCosto()):
        held, _ = readable_criteria(Producto, Criteria(specification=propia))

    assert DEFAULT.replaced_by(held).specification == propia
