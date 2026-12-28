"""What is mapped in this process: the relations declared or inferred per aggregate, and the
aggregates each table holds. Filled by `map_aggregates`, read by everything that needs to know.

    mapping_registry.relations_of(Dataset)       ->  {"runs": TableRelation(...)}
    mapping_registry.aggregates_of(dataset)      ->  [Dataset]
"""

from sqlalchemy import Table

from sincpro_framework.ddd.entity import relations


class MappingRegistry:
    """The process's record of what `map_aggregates` mapped — one instance,
    `mapping_registry`, because a class is mapped once per process and every repository on
    every database reads the same mapping."""

    def __init__(self) -> None:
        self._relations: dict[type, dict[str, relations.Relation]] = {}
        self._with_inherited: dict[type, dict[str, relations.Relation]] = {}
        """What `relations_of` answered since the last declaration."""
        self._aggregates_by_table: dict[Table, list[type]] = {}

    def relations_of(self, aggregate: type) -> dict[str, relations.Relation]:
        """What was declared for this aggregate and for the ones it extends, by relation name —
        the nearest class's when two declare one; empty when nothing was.

            relations_of(Order)         ->  {"lines": …, "customer": …}
            relations_of(OrderFiscal)   ->  {"withholdings": …, "lines": …, "customer": …}
        """
        answered = self._with_inherited
        found = answered.get(aggregate)
        if found is None:
            found = {}
            for level in aggregate.__mro__:
                found = {**self._relations.get(level, {}), **found}
            answered[aggregate] = found
        return found

    def with_relations(self) -> tuple[type, ...]:
        """Every aggregate a relation was declared or inferred for, in the order first met."""
        return tuple(self._relations)

    def add_relation(self, aggregate: type, name: str, relation: relations.Relation) -> bool:
        """Registers `relation` under `name` unless one is registered there already: the first
        declaration wins.

            add_relation(Dataset, "runs", declared)   ->  True     registered
            add_relation(Dataset, "runs", another)    ->  False    the first one stands
        """
        known = self._relations.setdefault(aggregate, {})
        if name in known:
            return False
        known[name] = relation
        self._with_inherited = {}
        return True

    def record_mapping(self, table: Table, aggregate: type) -> None:
        """Notes that `aggregate` is mapped onto `table`."""
        self._aggregates_by_table.setdefault(table, []).append(aggregate)

    def aggregates_of(self, table: Table) -> list[type]:
        """The aggregates mapped onto `table` — what a statement over it reads."""
        return self._aggregates_by_table.get(table, [])


mapping_registry: MappingRegistry = MappingRegistry()
"""The one registry of the process."""
