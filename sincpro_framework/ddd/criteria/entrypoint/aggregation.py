"""`Aggregation`: what an engine that groups rows asks besides the grouping itself."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, tzinfo
from typing import Any

from sincpro_framework.ddd.criteria.domain.expression import Expression
from sincpro_framework.ddd.criteria.domain.grouping import Grouping, GroupingLevel
from sincpro_framework.ddd.criteria.services import axes


class Aggregation:
    """The pieces both engines — SQL and memory — share to answer a grouping the same way.

        every_month = GroupingLevel(field="made_at", part=Part.MONTH, fill=True)
        Aggregation.axis_values(every_month, (), False, None)    ->  [1, 2, …, 12]
        Aggregation.in_order(groups, grouping, every_month, read)
            ->  each month in its place, the ones with no rows too
        Aggregation.opening("made_at", GroupingLevel(field="made_at", grain="year"), "2026")
            ->  made_at >= 2026-01-01 and made_at < 2027-01-01

    What a grouping checks of itself is its own (`Grouping.check_levels`, `check_measures`), what
    a measure is over no rows is the measure's (`Measure.over_no_rows`), and what a date is cut
    to, the grain's and the part's (`Grain.of`, `Part.of`).
    """

    @staticmethod
    def axis_values(
        level: GroupingLevel,
        choices: Sequence[Any],
        boolean: bool,
        where: Expression | None,
        timezone: tzinfo = UTC,
    ) -> list[Any]:
        """Every value a level can take, in ascending order — what `fill` completes an axis
        with, so a group with no rows is still a group. A date range the filter bounds is read
        on the clock of `timezone`, the one the groups are cut on."""
        return axes.axis_values(level, choices, boolean, where, timezone)

    @staticmethod
    def opening(
        field: str,
        level: GroupingLevel,
        value: Any,
        timezone: tzinfo = UTC,
        days: bool = False,
        text: bool = False,
    ) -> Expression:
        """The condition on `field` that opens a group of `level` holding `value`: its value, or
        the unit of time it names — a range of days when the field holds `days`, the days it is
        written with when it holds `text`, a range of instants on the clock of `timezone`
        otherwise."""
        return axes.opening(field, level, value, timezone, days, text)

    @staticmethod
    def in_order[Group](
        groups: Iterable[Group],
        grouping: Grouping,
        level: GroupingLevel,
        read: Callable[[Group], tuple[Any, Mapping[str, Any]]],
        choices: Sequence[Any] = (),
    ) -> list[Group]:
        """The groups of one level in the grouping's order, `read` answering a group's own value
        and its numbers, `count` among them — what an engine that groups in Python orders with,
        and any engine once `fill` added groups its own `ORDER BY` never saw. `choices` are the
        ones the level's field declares: its groups come in that order."""
        return axes.in_order(groups, grouping, level, read, choices)
