"""What happened, said once by the aggregate; who hears it is somebody else's business.

    class DatasetRegistered(DomainEvent):
        dataset_id: str
        source: str

    dataset.record(DatasetRegistered(dataset_id=dataset.id, source=dataset.source))
    ...
    for event in dataset.pull_events():   # explicit: the Feature decides what to do with them
        self.publisher.publish(event)

**An event is a DTO, and that is the whole design.** The framework already routes a DTO to
the Feature registered for its class name, so a subscriber is nothing new: a Feature on some
bounded context's bus, registered for the event class — `@billing.feature([CommandX, EventY])`
takes both. There is no second registry to hold in step with the first.

The aggregate records; it never publishes. Publishing from `domain/` would put a bus there and
announce facts a rollback then undoes. What is recorded lives in memory and dies with the
object: nothing here stores an event. What stores them is the repository — an event is an
entity, saved in its bounded context's event table — and what carries them is
`sincpro_framework.event_driven`.

Names are past tense because an event is a fact that already happened; the imperative belongs
to commands.

**`name` is what a class is called on the wire — everywhere the framework routes, stores or
matches an event — and it defaults to the class's own Python name but is not tied to it.**
Every subclass gets its own `name` stamped the moment it is declared, so renaming the Python
class later never changes what was already routed or stored under the old one. Set it
explicitly, before the class ever ships, the same way `sincpro_mobile`'s event queue already
does (`common.queue_event.v2.start`) — `context.aggregate.vN.event`, so two contexts never
collide on one name and a breaking shape change gets its own revision instead of silently
reinterpreting old rows:

    class RunAdvanced(DomainEvent):
        name = "execution.run.v1.advanced"
        dataset_id: str
        stage: str

A further subclass that sets nothing gets its own default (its own class name), never the
parent's override — `RunAdvancedDebug(RunAdvanced)` is not secretly `"execution.run.v1.advanced"`
unless it says so itself.

**`name` is reserved.** A subclass overrides it as a plain assignment (`name = "..."`), never
a typed field (`name: str`) — a typed one would become a real, silently-defaulted dataclass
field instead of the wire name, which is refused at class-declaration time, loudly.
"""

import dataclasses
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.context import Chain
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.entity import Entity, utc_now
from sincpro_framework.ddd.entity.annotations import own_annotations
from sincpro_framework.ddd.entity.entity import json_serializer

NAME = "name"
"""The attribute of an event that is its identity on every wire."""


@dataclass(kw_only=True)
class DomainEvent(Entity):
    """The envelope every event carries; a subclass adds what happened.

    `id` is a UUID v7, so ordering by id is ordering by time. `correlation_id` names
    the original request behind all of this and `causation_id` the event that directly caused
    this one — the two lines a person follows through the logs of three services.
    """

    name: ClassVar[str] = ""
    """Set on every subclass by `__init_subclass__` below — declared here only so a type
    checker knows every `DomainEvent` has one."""

    id: str = field(
        default_factory=new_entity_id,
        metadata={"label": {"default": "ID", "es": "ID"}, "groupable": False},
    )
    label: dict[str, str] = field(
        default_factory=dict,
        metadata={"label": {"default": "What happened", "es": "Qué pasó"}},
    )
    """What a person reads when this occurrence is opened — `{"default": "Run advanced",
    "es": "Ejecución avanzada"}`. A subclass that means one fixed thing sets its own default,
    the way `EntityUpdated` does.

    Carried on the event rather than looked up later: an event that crossed to another service
    has no class there to ask, and **an audit says what a person saw at the time** — rename the
    wording next year and the old records have to preserve the old words.
    """
    created_at: datetime = field(
        default_factory=utc_now,
        metadata={"label": {"default": "When", "es": "Cuándo"}},
    )
    entity_type: str = field(
        default="", metadata={"label": {"default": "Record type", "es": "Tipo de registro"}}
    )
    entity_id: str = field(
        default="", metadata={"label": {"default": "Record ID", "es": "ID del registro"}}
    )
    correlation_id: str | None = field(
        default=None,
        metadata={
            "label": {"default": "Correlation", "es": "Correlación"},
            "groupable": False,
        },
    )
    causation_id: str | None = field(
        default=None,
        metadata={"label": {"default": "Caused by", "es": "Causado por"}, "groupable": False},
    )
    entity_version: int | None = field(
        default=None,
        metadata={
            "label": {"default": "Record version", "es": "Versión del registro"},
            "groupable": False,
        },
    )
    """Its place in the history of the entity it is about — 1, 2, 3 — set when the entity's
    state is its events (`EventSourcedMixin`), so two writers of one entity cannot both append
    the same place. `None` for an event about an entity whose state is a row of its own."""
    entity_display: str = field(
        default="", metadata={"label": {"default": "Record", "es": "Registro"}}
    )
    """The record as a person names it when this happened — its `DEFAULT_DISPLAY`, the field
    called `name` by default —, carried so the history still says who after the record changed
    or is gone. Empty when the entity shows nothing beside its identity: a screen shows the id."""
    actor: str | None = field(
        default=None, metadata={"label": {"default": "By", "es": "Por"}}
    )
    """Who did it: the context's `user_id` when it happened — the id `created_by` is stamped
    with. `None` when nobody was named: a cron, a migration, a script."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Gives every event class its wire name, and refuses the ways of getting it wrong.

            class InvoicePaid(BillingDomainEvent): ...     name == "InvoicePaid"
            class Paid(...): name = "billing.invoice.v1.paid"     the name declared wins

        1. `name: str` declared as a typed field is refused — the name is reserved for the
           wire, and a field would make it a per-instance value.
        2. A class that does not set `name` itself is named after the class — never inheriting
           its parent's name, which would make two events one on the wire.
        Final: a name that is not text or is blank is refused.
        """
        super().__init_subclass__(**kwargs)
        if NAME in own_annotations(cls):
            raise exceptions.ProgrammingError(
                f"{cls.__name__} declares 'name' as a typed field — 'name' is reserved for "
                "the wire name every DomainEvent subclass gets (see this module's docstring). "
                "Rename the field, or drop the annotation to override the wire name instead: "
                f'name = "{cls.__name__}"'
            )
        if NAME not in cls.__dict__:
            cls.name = cls.__name__
        if not isinstance(cls.name, str) or not cls.name.strip():
            raise exceptions.ProgrammingError(
                f"{cls.__name__} is named {cls.name!r}: a name is what the event is known by on "
                "the wire and in its table, so it cannot be blank"
            )

    def execution_cause(self) -> tuple[str, str | None]:
        """What an execution of this event is caused by: this event, in its flow — read by the
        context without knowing what an event is."""
        return self.id, self.correlation_id

    @classmethod
    def identity_in(cls, bounded_context: str) -> str:
        """An event is known by its `name` in every context: the name is what crosses contexts."""
        return cls.name

    def partition_key(self) -> str:
        """What keeps this event in order with others on a broker — Kafka's message key, a FIFO
        queue's group: its entity, unless the event says what it belongs to (a message's
        conversation). Empty for an event of no entity: no order to keep."""
        return self.entity_id

    def as_json(self) -> str:
        """The event as JSON text, its `name` included: a body read alone — in a dead-letter
        queue, a log line, another service — says which event it is.

            >>> Posted(amount=5).as_json()
            '{"name":"Posted","id":"…","created_at":"…",…,"amount":5}'
        """
        written = json_serializer(type(self)).dump_python(self, mode="json")
        return json.dumps({NAME: self.name, **written}, separators=(",", ":"))

    @classmethod
    def from_json(cls, data: "str | dict[str, Any]") -> Any:
        """Rebuilds the event from JSON text or a dict; the `name` it carries says which event
        it was, and the class rebuilding it is already that event."""
        written = json.loads(data) if isinstance(data, str) else dict(data)
        written.pop(NAME, None)
        return json_serializer(cls).validate_python(written)

    def caused_by(self, cause: "DomainEvent") -> "DomainEvent":
        """This event's place in the chain the other one started.

            for event in invoice.pull_events():
                self.publisher.publish(event.caused_by(incoming))

        `causation_id` becomes the cause's own id — what directly led here — and
        `correlation_id` the one the cause already carried, or the cause's id when it carried
        none, because an event nobody correlated *is* the head of its chain. Three services
        later, one `correlation_id` names the whole thing and the `causation_id`s put it in
        order.

        **For an event that caused another.** An event recorded, published or saved inside an
        execution already joins that execution's chain on its own (`chain_for`); `caused_by` is
        for the cause the framework cannot see — an event in hand, from another flow — and what it
        sets is preserved.

        A new event comes back; the one handed in is untouched, the way a fact should be. The rule
        is `Chain.after`, the one an execution follows too (`sincpro_framework.context.domain.execution`).
        """
        chain = Chain.after(cause.id, cause.correlation_id, self.id)
        return dataclasses.replace(
            self, causation_id=chain.causation_id, correlation_id=chain.correlation_id
        )

    def __repr__(self) -> str:
        """Who the event is and what it is about, never its payload — it is logged."""
        return f"{self.name}(id={self.id}, label={self.label}, entity_type={self.entity_type}, entity_id={self.entity_id}, created_at={self.created_at.isoformat()})"
