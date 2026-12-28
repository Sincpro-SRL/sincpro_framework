"""The criteria an entity's `DEFAULT_*` class methods turn into. They build a question; they
never run it.

    accounts.search(matching(Account, "1.2.3"))          a short page: identity and display
    accounts.get(account_id)                             the stored record: every scalar
    accounts.get(account_id, detail=detail_of(Account))  that record, with its DEFAULT_READING

A select must not load the detail, and a get is one record, never a page.
"""

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import (
    Condition,
    Criteria,
    Expression,
    Node,
    Operator,
    Pagination,
    Specification,
    Through,
)
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.entity.entity_meta import (
    OPERATORS_BY_TYPE,
    logical_type,
    related_class,
)
from sincpro_framework.ddd.metamodel import model_of

NAME_SEARCH_LIMIT = 8
"""How many a select lists: what fits under a field without scrolling."""


def _for_a_word(model: type, searched: Expression, word: str) -> Expression | None:
    """A template's filter for one typed word: a condition over a field that could not hold it
    finds nobody.

        Invoice, Any([number = TEXT, Through("customer", name like TEXT)]), "ana"
            ->  Any([id in [], Through("customer", name like "ana")])   no number is written so
        Invoice, number = TEXT, "7"
            ->  number = "7"

    Context: a store drops a condition it cannot read and answers the rest, which for a word
    nobody has would be every record.
    """
    annotations = model_of(model).annotations

    def leaf(condition: Condition) -> Condition:
        """One condition: as it is, or nobody when it asks for a word its field never holds."""
        if not condition.holds_text() or condition.field not in annotations:
            return condition
        kind = logical_type(annotations[condition.field])
        try:
            if condition.operator in OPERATORS_BY_TYPE[kind]:
                kind.read(word)
                return condition
        except exceptions.Unreadable:
            pass
        return Condition(field=identity_name(model), operator=Operator.IN, value=[])

    def crossed(node: Through) -> Through:
        """A crossing: its conditions judged by the fields of the records it crosses to."""
        related, _ = related_class(annotations.get(node.through))
        if related is None:
            return node
        inner = _for_a_word(related, node.selection, word)
        return node.model_copy(update={"selection": inner})

    judged = searched.mapped(leaf, crossed)
    return judged.with_text(word) if judged is not None else None


def literal_criteria(model: type, template: Criteria | None, text: str) -> Criteria:
    """A search template of `model` filled with a literal — what `matching` does with the
    entity's own, and `LiteralSearch` with the part of it the caller may read.

    1. A blank literal drops every condition holding `TEXT`; what the template asks besides the
       text (an `active = true`) still applies.
    2. Each word of the text has to appear in some field the template searches: the template
       filled once per word (`_for_a_word`), joined by `and`.
    3. With no template, or none of its fields left to search, a literal finds nobody: never
       every record.
    Final: the page is in the entity's list order, which the store applies when the criteria
    names none. Each record comes back as a reference: its identity and its display field.
    """
    searched = template.selection if template is not None else None
    selection = searched.with_text("") if searched is not None else None
    if words := text.split():
        if searched is None or searched == selection:
            selection = Condition(field=identity_name(model), operator=Operator.IN, value=[])
        else:
            filled = (_for_a_word(model, searched, word) for word in words)
            selection = Node.combined(*filled)
    return Criteria(
        selection=selection,
        pagination=Pagination(limit=NAME_SEARCH_LIMIT),
        specification=Specification({}),
    )


def matching(model: type, text: str) -> Criteria:
    """The select for a literal: the entity's `DEFAULT_LITERAL_SEARCH` filled with it, a short
    page of references (`literal_criteria`).

        in      Account (code starts with TEXT or name like TEXT), "1.2.3"
        out     code starts with 1.2.3 OR name contains 1.2.3, first 8, {id, display}
        in      Account, "factura 2026"
        out     (code starts with factura OR name contains factura)
                AND (code starts with 2026 OR name contains 2026)   each word, in some field
        in      Account, "   "      →  out  no filter on the text, first 8 in the list order
        in      Line, "x"           →  out  nothing: Line has no template to search by
        in      Page (number = TEXT), "x"  →  out  nothing: no number is written "x"
    """
    return literal_criteria(model, model_of(model).presented.search, text)


def detail_of(model: type) -> Criteria | None:
    """What one record brings: the entity's `DEFAULT_READING` as the criteria a read starts
    from, for `get(identity, detail=...)`. `None` when it is every scalar and no relation.

        in      Move (DEFAULT_READING = {"number": {}, "lines": {}})
        out     Criteria(specification={"number": {}, "lines": {}})
    """
    return model_of(model).presented.detail
