"""How a result set is split and counted: levels, measures, the groups and the pivot they make."""

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Annotated, Any

from pydantic import WithJsonSchema, field_validator, model_validator

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria.domain.expression import Expression
from sincpro_framework.ddd.criteria.domain.pagination import Pagination
from sincpro_framework.ddd.criteria.domain.sort import Sort
from sincpro_framework.ddd.criteria.domain.strict import Strict
from sincpro_framework.ddd.criteria.domain.values import Grain, Part
from sincpro_framework.sincpro_abstractions import DataTransferObject

GROUP_COUNT = "count"
"""What `where_measures` and `order` call the number of rows in a group — `bucket.count`. A name
no measure may take, or «count» would read two different numbers."""


class MeasureFunction(StrEnum):
    """The functions a measure may ask for — and a list adds a column up with
    (`Presentation.totals`). A closed set, because the name reaches SQL: anything outside it is
    refused before a statement exists. Adding one is a change here, not a string a caller can
    invent."""

    SUM = "sum"
    AVG = "avg"
    MIN = "min"
    MAX = "max"
    COUNT = "count"
    COUNT_DISTINCT = "count_distinct"
    PERCENTILE = "percentile"
    """Cut at a fraction the measure carries (`argument`): `0.95` for a P95."""
    MEDIAN = "median"
    BOOL_AND = "bool_and"
    BOOL_OR = "bool_or"


class Measure(Strict):
    """One number a group answers: a function over a field, under a name the caller chose.

        in      {"function": "sum", "field": "row_count"}
        out     Measure(function='sum', field='row_count')       → sum(row_count) AS <name>

    **Named parts and not `"sum:row_count"`**, so nobody has to split a string in whatever
    language is reading this — the same reason a condition travels as `{field, operator,
    value}`. The pair `["sum", "row_count"]` is read as well, because writing one by hand in
    Python is a pair; what a caller sends over a wire is the object.

    It is called a measure and not an aggregate on purpose: in this codebase an *aggregate* is
    the DDD root — what `Meta.aggregate` names — and two meanings for one word in the same
    sentence is how a reader loses an afternoon.
    """

    # Published as the plain list of words, as it always was: the criteria's JSON contract —
    # what `@sincpro/criteria` is generated from — never sees the enum's name.
    function: Annotated[
        MeasureFunction,
        WithJsonSchema(
            {
                "enum": [one.value for one in MeasureFunction],
                "title": "Function",
                "type": "string",
            }
        ),
    ]
    field: str

    argument: float | None = None
    """What the function needs besides a column, when it needs anything.

    Only `percentile` does: the fraction it cuts at, `0.95` for a P95. `median` is the 0.5 one
    and takes none. Every other measure refuses one rather than ignoring it, because a number
    that is quietly dropped is a report that is quietly wrong."""

    @field_validator("function", mode="before")
    @classmethod
    def _one_of_the_known_aggregates(cls, function: Any) -> MeasureFunction:
        """Refuses a function outside `MeasureFunction` before it can reach a statement — as
        the criteria's own refusal, not a validation error, so every wire answers it the same.

        "sum"     ->  MeasureFunction.SUM
        "stddev"  ->  InvalidCriteria: 'stddev' is not a measure; use one of sum, avg, …
        """
        if function not in tuple(MeasureFunction):
            raise exceptions.InvalidCriteria(
                f"'{function}' is not a measure; use one of {', '.join(MeasureFunction)}"
            )
        return MeasureFunction(function)

    @model_validator(mode="after")
    def _the_argument_belongs_to_the_function(self) -> "Measure":
        """`percentile` needs its fraction; nothing else takes one.

        >>> Measure(function="percentile", field="debit", argument=0.95)
        Measure(function='percentile', field='debit', argument=0.95)
        >>> Measure(function="sum", field="debit", argument=0.95)
        InvalidCriteria: 'sum' takes no argument
        """
        if self.function is MeasureFunction.PERCENTILE:
            if self.argument is None or not 0 < self.argument < 1:
                raise exceptions.InvalidCriteria(
                    "a percentile is cut at a fraction between 0 and 1, e.g. 0.5 for the "
                    f"median; got {self.argument!r}"
                )
        elif self.argument is not None:
            raise exceptions.InvalidCriteria(f"'{self.function}' takes no argument")
        return self

    @classmethod
    def read(cls, written: Any, tolerant: bool = False) -> "Measure":
        """A measure as it comes in: the object on the wire, or the pair written by hand.

            Measure.read({"function": "sum", "field": "row_count"})
                ->  Measure(function='sum', field='row_count')
            Measure.read(["sum", "row_count"])   ->  the same measure
            Measure.read(("sum", "row_count"))   ->  the same — a tuple is the pair too
            Measure.read(["sum"])
                ->  InvalidCriteria: a measure is written {'function': …, 'field': …}, …

        Context: a measure already built comes back as it is; an object's unknown keys are
        refused, or dropped when `tolerant`.
        """
        if isinstance(written, Measure):
            return written
        if isinstance(written, dict):
            return cls(**cls.known_keys_of(written, tolerant))
        # A tuple as much as a list: a pair written in Python is `("sum", "row_count")` and
        # the same pair read from JSON is a list. They mean the same measure.
        if not isinstance(written, (list, tuple)) or len(written) != 2 or not all(written):
            raise exceptions.InvalidCriteria(
                "a measure is written {'function': …, 'field': …}, or as the pair "
                f"['sum', 'row_count']; got {written!r}"
            )
        return cls(function=written[0], field=written[1])

    def over_no_rows(self) -> Any:
        """What this function folds over no rows: a count is 0, anything else has no value.

        in      Measure(count, id)        →  out  0
        in      Measure(sum, total)       →  out  None
        """
        return (
            0
            if self.function in (MeasureFunction.COUNT, MeasureFunction.COUNT_DISTINCT)
            else None
        )


class GroupingLevel(Strict):
    """One level of grouping: the field it splits by, and how.

    in      {"field": "produced_by"}                       →  by its value
    in      {"field": "registered_at", "grain": "month"}   →  each month of each year: 2026-03
    in      {"field": "registered_at", "part": "month"}    →  every March, whatever the year
    in      {"field": "customer.country"}                  →  by the country of each customer

    **A field, or a path to one.** `customer.country` splits by a field of the record the
    aggregate reaches through its to-one relations, one name per relation crossed. A path that
    ends at a relation splits by the record it refers to — its key is the group's value, its
    display the group's `display`. A record the path cannot reach — no customer, or a customer
    with no country — is the empty group, whose value is `None`. Only a store that holds the
    relations answers a path; a to-many relation is never crossed, because a record would fall in
    as many groups as it has related records.

    A **grain** cuts a date into ranges of time (`2026-03`); a **part** extracts a number from it
    (`3`). One level takes one or the other, never both. Both read an instant on the clock of the
    call's `timezone`, so an order placed at 02:00 UTC on 1 December is November's in La Paz.

    `fill` lists every value the level can take, including the ones with no rows, as groups with
    a count of 0: all the choices of an enum, both values of a boolean, every number a part can
    be, every grain of a date range that `where` bounds. An axis that is complete is what a chart
    needs, and what a group that happened to be empty would otherwise silently leave out.
    """

    field: str
    grain: Grain | None = None
    part: Part | None = None
    fill: bool = False

    @field_validator("field")
    @classmethod
    def _a_path_of_names(cls, field: str) -> str:
        """Refuses a path with an empty step: `customer..country` names nothing in between.

        >>> GroupingLevel(field="customer.")
        InvalidCriteria: 'customer.' is not a path of fields; write it as `customer.country`
        """
        if not all(field.split(".")):
            raise exceptions.InvalidCriteria(
                f"{field!r} is not a path of fields; write it as `customer.country`"
            )
        return field

    @field_validator("grain", mode="before")
    @classmethod
    def _a_granularity_that_exists(cls, grain: Any) -> Any:
        """Refuses a grain that is not one of `Grain`, listing the ones there are — a clearer
        message than the enum's own, for a value that came from a URL."""
        if grain is not None and grain not in {one.value for one in Grain}:
            raise exceptions.InvalidCriteria(
                f"{grain!r} is not a granularity; use one of {sorted(one.value for one in Grain)}"
            )
        return grain

    @field_validator("part", mode="before")
    @classmethod
    def _a_part_that_exists(cls, part: Any) -> Any:
        """Refuses a part of a date that is not one of `Part`, listing the ones there are."""
        if part is not None and part not in {one.value for one in Part}:
            raise exceptions.InvalidCriteria(
                f"{part!r} is not a part of a date; use one of {sorted(one.value for one in Part)}"
            )
        return part

    @model_validator(mode="after")
    def _a_grain_or_a_part(self) -> "GroupingLevel":
        """A level cuts a date or extracts a number from it, not both.

        >>> GroupingLevel(field="made_at", grain="month", part="month")
        InvalidCriteria: a level takes a grain (a range of time) or a part (a number), not both
        """
        if self.grain is not None and self.part is not None:
            raise exceptions.InvalidCriteria(
                "a level takes a grain (a range of time) or a part (a number), not both"
            )
        return self

    @property
    def path(self) -> tuple[str, ...]:
        """The names the level's field is reached by, the aggregate's own first.

        >>> GroupingLevel(field="customer.country").path
        ('customer', 'country')
        >>> GroupingLevel(field="state").path
        ('state',)
        """
        return tuple(self.field.split("."))

    @property
    def opens(self) -> bool:
        """Whether a group of this level can be opened as a filter. A part cannot: «the third
        month of any year» is not a condition on the date, so its groups say so instead of
        pointing at rows that are not theirs."""
        return self.part is None

    @classmethod
    def read(cls, written: Any, tolerant: bool = False) -> "GroupingLevel":
        """A level as it comes in JSON: the object — `{"field": "registered_at", "grain": "month"}`.

            GroupingLevel.read({"field": "registered_at", "grain": "month"})
                ->  GroupingLevel(field='registered_at', grain=<Grain.MONTH: 'month'>, part=None,
                          fill=False)
            GroupingLevel.read("registered_at:month")
                ->  InvalidCriteria: a level is written {'field': …, 'grain': …}; got …

        Context: a level already built comes back as it is; an object's unknown keys are
        refused, or dropped when `tolerant`.
        """
        if isinstance(written, GroupingLevel):
            return written
        if isinstance(written, dict):
            return cls(**cls.known_keys_of(written, tolerant))
        raise exceptions.InvalidCriteria(
            f"a level is written {{'field': …, 'grain': …}}; got {written!r}"
        )


class Grouping(Strict):
    """How a result set is split: the levels, and the numbers folded out of every group.

        in      {"group_by": [{"field": "produced_by"}, {"field": "registered_at", "grain": "month"}],
                 "measures": {"rows": ["sum", "row_count"]}}
        out     every level `group_by` names, each group counted and folded, carrying how to open it

    All the levels named are answered, one statement each: grouping by three fields is three
    statements whatever the number of rows. A screen that drills down one click at a time asks
    for one level and, on the click, reads `bucket.criteria` with a grouping of its own; it never
    has to know how deep the whole tree is.
    """

    group_by: tuple[GroupingLevel, ...] = ()
    """The levels the set is split by, one statement each."""

    measures: dict[str, Measure] = {}
    """The numbers every group answers, each under a name the caller chose."""

    where_measures: Expression | None = None
    """A filter over what the groups measured, not over the rows: `count > 10`, `debit > 1000`.

    The names it may use are the ones in `measures` plus `count`. `where` filters the rows that
    make the groups; this filters the groups those rows made — which is why it is not called
    `where`: it reads measures, not fields."""

    order: tuple[Sort, ...] = ()
    """How the groups of each level come back: by a level's field, by a name in `measures` or
    by `count`. A level's field orders that level's groups and leaves the levels above it as
    they were. The groups' own value always breaks what is left tied — ascending — so a page of
    groups is the same page every time it is asked. A field with choices places its groups in the
    order it declares them, not by the letters of what is stored. A group with no number — a sum
    over rows that hold none — comes first ascending and last descending. It orders the GROUPS;
    `Criteria.order` orders the rows, and with a page asked for it decides which rows each group
    shows first."""

    pagination: Pagination | None = None
    """How many groups of the FIRST level come back, and from where. `None`, the default, is
    every group: a grouping is a set of counts and a client asked for all of them. When a page
    is asked, the deeper levels answer whole, and only for the groups that survived it.

    The level below is paged by opening a group: `bucket.criteria` with that level as a grouping
    of its own, where it is the first level. A screen draws one level at a time, so that is the
    page it needs, and it is the same on every store.

    A page and not a keyset: ordering by an aggregate has no stable key to resume from, so
    `Offset` is the honest strategy here and a cursor is not minted."""

    @model_validator(mode="after")
    def _names_a_group_answers(self) -> "Grouping":
        """What `where_measures` and `order` may name, the same on every store: the measures and
        `count` — and, for an order, a level too. A name outside them is refused rather than
        dropped: a filter or an order that vanished would answer groups nobody asked for.

        >>> Grouping(group_by=(state,), measures={"count": Measure(sum, total)})
        InvalidCriteria: 'count' is how many rows a group holds; name the measure otherwise
        >>> Grouping(group_by=(state,), where_measures=Condition(size > 1))
        InvalidCriteria: 'size' is not something a group folded; `where_measures` reads count
        >>> Grouping(group_by=(state,), order=Sort.parse("name"))
        InvalidCriteria: a grouping is ordered by a level, by a total or by count; 'name' is …
        """
        if GROUP_COUNT in self.measures:
            raise exceptions.InvalidCriteria(
                f"'{GROUP_COUNT}' is how many rows a group holds; name the measure otherwise"
            )
        folded = {GROUP_COUNT, *self.measures}
        filtered = self.where_measures.conditions() if self.where_measures else []
        for condition in filtered:
            if condition.field not in folded:
                raise exceptions.InvalidCriteria(
                    f"'{condition.field}' is not something a group folded; `where_measures` "
                    f"reads {', '.join(sorted(folded))} — a filter over the rows is `where`"
                )
        orderable = folded | {level.field for level in self.group_by}
        for sort in self.order:
            if sort.field not in orderable:
                raise exceptions.InvalidCriteria(
                    "a grouping is ordered by a level, by a total or by count; "
                    f"'{sort.field}' is none of those"
                )
        return self

    @property
    def paged(self) -> bool:
        """Whether only some of the groups were asked for.

        >>> Grouping(group_by=(GroupingLevel(field="a"),)).paged
        False
        """
        return self.pagination is not None

    @property
    def narrowed(self) -> bool:
        """Whether it answers fewer groups than the rows make: a page of them, or the ones a filter
        over the groups leaves. The rows beside the groups are then of those alone.

        >>> Grouping(group_by=(GroupingLevel(field="a"),), pagination=Pagination(limit=5)).narrowed
        True
        """
        return self.paged or self.where_measures is not None

    @property
    def asked(self) -> bool:
        """Whether anything is being grouped at all.

        >>> Grouping().asked
        False
        """
        return bool(self.group_by)

    def first_level(self) -> "Grouping":
        """The first level alone, in no order and unpaged: the groups a count of groups counts.

        >>> Grouping(group_by=(state, city), order=Sort.parse("-count"), pagination=…).first_level()
        Grouping(group_by=(state,), measures=…, where_measures=…)
        """
        return self.model_copy(
            update={"group_by": self.group_by[:1], "order": (), "pagination": None}
        )

    def groups_count_from(self, answered: int) -> int | None:
        """How many groups the first level makes, when the page it answered already says so.

            no page, 7 groups answered                     ->  7
            page limit=5 from 5, 2 answered (it ran out)   ->  7
            page limit=5 from 0, nothing answered          ->  0
            page limit=5 from 0, 5 answered                ->  None — maybe more
            page limit=5 from 20, nothing answered         ->  None — past the end

        Context: `None` is «only the store can count them» (`Analyzes.count_groups`). Most pages
        a screen asks for are short or the first one empty, so most never pay that statement.
        """
        if self.pagination is None:
            return answered
        start = self.pagination.skipped()
        if answered < self.pagination.limit and (answered or not start):
            return start + answered
        return None

    def check_levels(self, rows_page: Pagination) -> None:
        """Refuses a grouping its levels cannot answer over rows paged by `rows_page` — the
        criteria's own pagination, not this grouping's page of groups — naming why.

        - A **part** level cannot give a group its ids or a cursor: «every March» is not a
          condition on the date, so a page per group would list rows that are not the group's.
        - A **fill** level lists the groups with no rows, which a `where_measures` filter or a
          page of groups cannot place: both decide over the groups the rows made.

            GroupingLevel(made_at, part=month), a page of rows asked
                ->  InvalidCriteria: 'made_at' is grouped by a part of the date (month); …
            GroupingLevel(status, fill=True), with `where_measures` or a page of groups
                ->  InvalidCriteria: 'status' is filled, and a filter or a page over the groups …
            GroupingLevel(made_at, grain=month), anything   ->  None — answered as asked

        The levels are checked in order; the first that cannot be answered is refused.
        """
        for level in self.group_by:
            if level.part is not None and rows_page.asked:
                raise exceptions.InvalidCriteria(
                    f"'{level.field}' is grouped by a part of the date ({level.part.value}); a "
                    "group of a part has no rows to page, because «every "
                    f"{level.part.value}» is not a condition on the date"
                )
            if level.fill and self.narrowed:
                raise exceptions.InvalidCriteria(
                    f"'{level.field}' is filled, and a filter or a page over the groups cannot "
                    "place the groups that have no rows: drop `fill`, or the filter and the page"
                )

    def check_measures(self, folds: Mapping[str, Sequence[MeasureFunction]]) -> None:
        """Refuses a fold the field's type does not take — `folds` is, per field, what its type
        folds: the `aggregates` its definition publishes, the list a client is offered.

        in      Measure(sum, total),       {'total': (sum, avg, …)}          →  accepted
        in      Measure(bool_and, total),  {'total': (sum, avg, …)}          →  InvalidCriteria
        in      Measure(sum, price),       {'price': ()}  # a Money          →  InvalidCriteria

        **This is what keeps two currencies out of one sum.** A `Money` is an amount with its
        currency, held as one value; its type folds nothing, so `sum` over it is refused instead
        of adding bolivianos to dollars. A total in money is summed over a column that holds the
        amount of one currency (docs/core/money.md).
        """
        for measure in self.measures.values():
            if measure.field not in folds:
                raise exceptions.InvalidCriteria(f"'{measure.field}': no such field to fold")
            taken = folds[measure.field]
            if measure.function not in taken:
                raise exceptions.InvalidCriteria(
                    f"'{measure.function}' does not fold '{measure.field}': its type folds "
                    f"{', '.join(taken) or 'nothing'}"
                )


class PivotCell(DataTransferObject):
    """One cell of a pivot: what its rows share on both axes, how many there are, and the
    numbers folded out of them.

        out     PivotCell(row=['SAL'], column=['2026-01'], count=412, measures={'debit': …})

    A margin is a cell with one axis empty: `column=[]` is the whole row, `row=[]` the whole
    column, and both empty is the grand total.
    """

    row: list[Any] = []
    column: list[Any] = []
    count: int = 0
    measures: dict[str, Any] = {}


class Pivot(Strict):
    """A table of groups crossed by groups: rows down one axis, columns across the other, a
    folded cell where they meet.

        in      rows=[journal_id], columns=[posted_at:month], measures={'debit': sum debit}
        out     Pivot(rows=[['SAL'], ['PUR']], columns=[['2026-01'], ['2026-02']], cells=[…])

    `rows` and `columns` are every key that appeared, in order, so a client renders the grid
    without scanning the cells; `cells` holds only the crossings that have rows, because a
    pivot is mostly holes. The margins are folded in the database and not added up here: an
    average of averages is not an average.
    """

    rows: list[list[Any]] = []
    columns: list[list[Any]] = []
    cells: list[PivotCell] = []
    row_margin: list[PivotCell] = []
    """One cell per row key, folded over its whole row."""
    column_margin: list[PivotCell] = []
    """One cell per column key, folded over its whole column."""
    total: PivotCell = PivotCell()
    """Everything the criteria matched, folded once."""

    def cell(self, row: Sequence[Any], column: Sequence[Any]) -> PivotCell | None:
        """The cell where one row key crosses one column key, or `None` when it is empty.

            pivot.cell(["SAL"], ["2026-01"])
                ->  PivotCell(row=['SAL'], column=['2026-01'], count=412, measures={…})
            pivot.cell(("SAL",), ("2026-01",))   ->  the same — keys compared as lists
            pivot.cell(["PUR"], ["2026-03"])     ->  None    # no rows at that crossing

        Context: only the crossings with rows are in `cells`; a margin is read from
        `row_margin`, `column_margin` or `total`, not here.
        """
        wanted = (list(row), list(column))
        for one in self.cells:
            if (one.row, one.column) == wanted:
                return one
        return None
