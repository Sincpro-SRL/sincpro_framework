"""What a caller sends: the filter, the ordering, the page and the grouping.

**One form for each thing.** No abbreviated spelling, no positional form, no mapping the engine
has to guess: what the type declares is what is accepted, and what travels as JSON is that same
object. These tests are the specification — what is not here is not supported.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Grain, Measure, MeasureFunction


def test_a_fold_only_takes_a_known_aggregate():
    """The function name reaches SQL: anything outside the closed list is refused here."""
    assert Measure(function=MeasureFunction.SUM, field="row_count").function == "sum"
    with pytest.raises(exceptions.InvalidCriteria, match="not a measure"):
        # Text from outside, as a caller's JSON sends it: what the closed list refuses.
        Measure(function="pg_sleep", field="row_count")  # type: ignore[arg-type]


from sincpro_framework import ddd
from sincpro_framework.ddd import Criteria, Cursor, Pagination
from sincpro_framework.ddd import criteria as criteria_package
from sincpro_framework.ddd.criteria import (
    All,
    Any,
    Condition,
    Grouping,
    GroupingLevel,
    Measure,
    Node,
    Not,
    Offset,
    Operator,
    Sort,
)
from sincpro_framework.ddd.criteria.domain.pagination import DEFAULT_LIMIT

# ── the filter ─────────────────────────────────────────────────────────────────

OVER_A_THOUSAND = Condition(field="row_count", operator=Operator.GT, value=1000)
NAMED_LABS = Condition(field="name", operator=Operator.LIKE, value="labs%")


def test_a_condition_is_field_operator_and_value():
    """The one form. No `{"row_count__gt": 1000}` and no `["row_count", ">", 1000]`."""
    asked = Criteria(selection=OVER_A_THOUSAND)

    assert asked.expression == OVER_A_THOUSAND


def test_the_operator_is_written_as_the_definition_publishes_it():
    """One vocabulary: the enum's value IS the symbol, so the definition's `ops` and what a
    condition accepts are the same thing. The definition used to say `gt` while the filter
    took `>`."""
    assert Operator.GT == ">"
    assert Operator.IS_NULL == "is null"
    assert Condition(field="a", operator=Operator.GT, value=1).operator is Operator.GT


def test_a_group_is_an_object_with_all_any_or_negate():
    conjunction = Criteria.model_validate(
        {"selection": {"all": [OVER_A_THOUSAND, NAMED_LABS]}}
    ).expression
    disjunction = Criteria.model_validate(
        {"selection": {"any": [OVER_A_THOUSAND, NAMED_LABS]}}
    ).expression
    negation = Criteria.model_validate({"selection": {"negate": OVER_A_THOUSAND}}).expression

    assert conjunction == All(all=[OVER_A_THOUSAND, NAMED_LABS])
    assert disjunction == Any(any=[OVER_A_THOUSAND, NAMED_LABS])
    assert negation == Not(negate=OVER_A_THOUSAND)


def test_groups_nest_without_limit():
    """Context: the first version looked only at the top level, so the branches of an `any`
    stayed raw and pydantic dropped the whole filter — a listing that asked for two origins
    showed all of them."""
    tree = Criteria.model_validate(
        {
            "selection": {
                "all": [
                    OVER_A_THOUSAND,
                    {"any": [NAMED_LABS, {"negate": OVER_A_THOUSAND}]},
                ]
            }
        }
    ).expression

    assert isinstance(tree, All)
    assert isinstance(tree.all[1], Any)
    assert isinstance(tree.all[1].any[1], Not)


def test_a_filter_that_is_neither_form_is_refused():
    """An API that accepts anything and guesses is one that fails in silence."""
    with pytest.raises(
        exceptions.InvalidCriteria, match="'all', 'any', 'negate' or 'through'"
    ):
        Criteria.model_validate({"selection": {"row_count__gt": 1000}})


def test_the_filter_travels_in_a_url_as_its_own_json():
    """Not another form: the same one inside a parameter."""
    from_url = Criteria.model_validate(
        {"selection": '{"field": "row_count", "operator": ">", "value": 1000}'}
    )

    assert from_url.expression == OVER_A_THOUSAND


def test_unreadable_json_is_refused_naming_the_problem():
    with pytest.raises(exceptions.InvalidCriteria, match="does not read as JSON"):
        Criteria.model_validate({"selection": "this is not json"})


# ── the page ───────────────────────────────────────────────────────────────────


def test_a_page_has_how_many_and_from_where_as_separate_things():
    """How many belongs to the page; from where is a STRATEGY. The cursor is one of them, not
    the object."""
    first = Pagination(limit=80)
    following = Pagination(limit=80, strategy=Cursor(token="eyJ"))
    counting = Pagination(limit=80, strategy=Offset(rows=160))

    assert first.strategy == Cursor(token=None)
    assert following.cursor == "eyJ"
    assert counting.cursor is None and counting.strategy.skipped() == 160


def test_the_page_has_a_default_and_no_ceiling():
    """A framework says what happens when nobody chooses; it does not decide for the
    application how much it may ask for. There used to be a cap of 500 answering 422."""
    assert Criteria().limit == DEFAULT_LIMIT
    assert Criteria(pagination=Pagination(limit=5000)).limit == 5000


def test_resuming_a_reading_keeps_everything_but_where_it_starts():
    """`model_copy(update={"cursor": …})` does nothing — `cursor` is a read-through property —
    and a loop that paged that way never ended."""
    asked = Criteria(selection=OVER_A_THOUSAND, pagination=Pagination(limit=2))

    resumed = asked.resuming_from("eyJ")

    assert resumed.cursor == "eyJ"
    assert resumed.limit == 2
    assert resumed.expression == asked.expression


# ── the grouping ───────────────────────────────────────────────────────────────


def test_the_grouping_declares_its_levels_and_its_folds():
    asked = Criteria.model_validate(
        {
            "grouping": {
                "group_by": [
                    {"field": "produced_by"},
                    {"field": "registered_at", "grain": "month"},
                ],
                "measures": {"rows": ["sum", "row_count"]},
            }
        }
    )

    assert asked.grouping.group_by == (
        GroupingLevel(field="produced_by"),
        GroupingLevel(field="registered_at", grain=Grain.MONTH),
    )
    assert asked.grouping.measures == {
        "rows": Measure(function=MeasureFunction.SUM, field="row_count")
    }


def test_what_groups_are_filtered_and_ordered_by_is_refused_before_any_store_reads_it():
    """One rule for every store: `count` is the rows of a group, never a measure's name, and a
    filter or an order over groups names what a group answers — or the criteria is refused."""
    by_state = {"group_by": [{"field": "state"}]}

    with pytest.raises(exceptions.InvalidCriteria, match="how many rows a group holds"):
        Criteria.model_validate(
            {"grouping": by_state | {"measures": {"count": ["sum", "total"]}}}
        )
    with pytest.raises(exceptions.InvalidCriteria, match="is not something a group folded"):
        Criteria.model_validate(
            {"grouping": by_state | {"where_measures": {"field": "total", "value": 1}}}
        )
    with pytest.raises(exceptions.InvalidCriteria, match="ordered by a level"):
        Criteria.model_validate({"grouping": by_state | {"order": [{"field": "total"}]}})


def test_a_misspelt_level_or_fold_is_refused():
    with pytest.raises(exceptions.InvalidCriteria, match="a level is written"):
        Criteria.model_validate({"grouping": {"group_by": ["produced_by"]}})
    with pytest.raises(exceptions.InvalidCriteria, match="a measure is written"):
        Criteria.model_validate(
            {"grouping": {"group_by": [{"field": "a"}], "measures": {"n": "sum:row_count"}}}
        )


# ── merging two readings ───────────────────────────────────────────────────────


def test_filters_accumulate_with_and():
    merged = Criteria(selection=OVER_A_THOUSAND).merged_with(Criteria(selection=NAMED_LABS))

    assert merged.expression == All(all=[OVER_A_THOUSAND, NAMED_LABS])


def test_merging_does_not_nest_what_is_one_where():
    """Criteria get merged repeatedly — a saved reading, what the user typed, what the
    interface always adds — and wrapping each merge would nest as deep as the merges."""
    flat = Node.combined(All(all=[OVER_A_THOUSAND]), NAMED_LABS)

    assert flat == All(all=[OVER_A_THOUSAND, NAMED_LABS])


def test_the_page_is_scalar_and_the_explicit_one_wins():
    """ "Twenty per page" and "fifty per page" have no combination."""
    asked = Criteria(pagination=Pagination(limit=20))

    assert asked.merged_with(Criteria(pagination=Pagination(limit=5))).limit == 5
    assert asked.merged_with(Criteria()).limit == 20


def test_the_cursor_never_survives_a_merge_that_did_not_bring_it():
    """It belongs to one reading, and this is another."""
    holding = Criteria(pagination=Pagination(strategy=Cursor(token="eyJ")))

    assert holding.merged_with(Criteria()).cursor is None


# ── reading the tree ───────────────────────────────────────────────────────────


def test_every_leaf_is_reachable_whatever_the_shape():
    tree = All(all=[Any(any=[OVER_A_THOUSAND, NAMED_LABS]), Not(negate=OVER_A_THOUSAND)])

    assert tree.conditions() == [OVER_A_THOUSAND, NAMED_LABS, OVER_A_THOUSAND]


def test_a_criteria_survives_its_own_json():
    """That is how one travels to a queue, to another service or in the body of a POST."""
    asked = Criteria(
        selection=All(all=[OVER_A_THOUSAND, NAMED_LABS]),
        order=(Sort(field="registered_at", descending=True),),
        pagination=Pagination(limit=80, strategy=Cursor(token="eyJ")),
        grouping=Grouping(group_by=(GroupingLevel(field="produced_by"),)),
    )

    assert Criteria.model_validate_json(asked.model_dump_json()) == asked


def test_a_condition_built_from_python_takes_dates_and_decimals():
    """A Feature need not serialise a date to text for the model to read it back; in the JSON
    it comes out as text all the same, and a text stays a text."""
    moment = datetime(2026, 3, 14, 15, 9, 26)
    with_date = Condition(field="made_at", operator=Operator.GT, value=moment)
    with_amount = Condition(field="total", operator=Operator.GTE, value=Decimal("10.50"))
    with_text = Condition(field="made_at", operator=Operator.GT, value="2026-03-14")

    assert with_date.value == moment
    assert isinstance(with_amount.value, Decimal)
    assert with_text.value == "2026-03-14"
    assert Criteria(selection=with_date).model_dump(mode="json")["selection"]["value"] == (
        "2026-03-14T15:09:26"
    )
    assert Condition(field="n", value=5).value == 5
    assert type(Condition(field="n", value=5).value) is int


def test_the_filter_nodes_are_written_in_code_by_the_names_json_uses():
    written = ddd.All(
        all=[ddd.Any(any=[OVER_A_THOUSAND, NAMED_LABS]), ddd.Not(negate=OVER_A_THOUSAND)]
    )

    assert (
        written
        == Criteria.model_validate(
            {
                "selection": {
                    "all": [
                        {"any": [OVER_A_THOUSAND, NAMED_LABS]},
                        {"negate": OVER_A_THOUSAND},
                    ]
                }
            }
        ).expression
    )
    assert (
        criteria_package.All,
        criteria_package.Any,
        criteria_package.Not,
        criteria_package.Condition,
    ) == (
        ddd.All,
        ddd.Any,
        ddd.Not,
        ddd.Condition,
    )


def test_the_archived_option_the_caller_names_replaces_the_entitys_default():
    """An entity's default reading is a default: the caller's `archived` takes its place, and a
    caller that names none keeps it."""
    default = Criteria(archived=ddd.Archived.INCLUDED)

    assert default.replaced_by(Criteria(archived=ddd.Archived.ONLY)).archived == "only"
    assert default.replaced_by(Criteria()).archived == "included"


def test_a_scope_that_declares_archived_holds_it_and_one_that_does_not_takes_the_nodes():
    """A relation's scope is what the relation is: a node cannot widen the `archived` it
    declares, and sets it when the scope says nothing of it."""
    live_only = Criteria(archived=ddd.Archived.EXCLUDED)
    silent = Criteria()

    assert (
        live_only.merged_with(Criteria(archived=ddd.Archived.INCLUDED)).archived == "excluded"
    )
    assert silent.merged_with(Criteria(archived=ddd.Archived.ONLY)).archived == "only"
    assert "archived" not in silent.merged_with(Criteria()).model_fields_set
