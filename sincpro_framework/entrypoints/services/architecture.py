"""The architecture map of a composition: what each bounded context is made of and how the
contexts meet — one document, for a review, a CI artifact or an agent that has to judge a design.

    architecture_of([billing, payments])
        ->  {"version": "4f0a…",
             "contexts": {
                 "billing": {
                     "use_cases": {"billing.CommandIssueInvoice": {
                         "kind": "feature", "role": "command", "entities": ["Invoice"],
                         "access": "billing.invoice.issue", "uses": ["payments", "repository"],
                         "reads": ["active_record"], "as_system": 0, …}},
                     "entities": {"Invoice": {"active_record": True, "hooks": ["StampTotals"],
                                              "record_rules": […], "field_rules": {…},
                                              "records": ["billing.invoice.v1.issued"], …}},
                     "events": {"billing.invoice.v1.issued": {"deliverable": True,
                                                               "recorded_by": ["Invoice"],
                                                               "handled_by": ["payments.…"]}},
                     "dependencies": {"repository": {"kind": "repository", "transacts": True,
                                                     "publishes_on_commit": True, …},
                                      "payments": {"kind": "bounded_context",
                                                   "context": "payments"}}}},
             "integrations": [{"from": "billing", "to": "payments", "by": "bus", …}],
             "patterns": {"reads": {"mechanisms": {"active_record": 3, "repository": 1},
                                    "effective": 1.75}, …},
             "problems": ["billing.CommandIssueInvoice reads payments's Payment through …"]}
    export_architecture([billing, payments], "architecture.json")    the same, written

Context: `metamodel_of` is a context's contract — what a client calls and the shapes it trades;
the service map (`entrypoints map`) is the deployment — where each operation runs. Neither says
how a context is built: which use cases it has and of which kind, which aggregates read
themselves (Active Record), which hooks and rules sit on each, which facts it records and who
hears them, which other contexts it calls. That is what a design review reads, and what two
people reading the source by hand count differently.

Read off the registries the runtime keeps — the bus's handlers and dependencies, the models bound
to a repository, a repository's hooks and publication, the `AccessControl` and the `Tenancy`
guarding a bus — and, for what only the code says, off each handler's and each aggregate's own
source, parsed and never run: the dependencies it names (`self.payments`), the models it reads
(`Invoice.get`), `as_system`, and the events it records (`record(InvoiceIssued(…))`).

Deterministic: everything is ordered by name and nothing depends on memory addresses, so the same
code writes the same bytes; the version is the fingerprint of the content, and two maps diff line
by line between releases.
"""

import ast
import hashlib
import inspect
import json
import math
import re
import sys
import textwrap
import threading
import types
import typing
from collections import ChainMap, Counter
from collections.abc import Iterable
from collections.abc import Iterable as CollectionsIterable
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

from sincpro_framework import exceptions
from sincpro_framework.auth.access_control.entrypoint.access_control import AccessControl
from sincpro_framework.common.naming import registered_name
from sincpro_framework.conversations.entrypoint.entity_conversation import (
    ChangeMessage,
    EditMessage,
    PostMessage,
    ReactToMessage,
    ReceiveMessage,
)
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.entity.entity_collection import EntityCollection
from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.events.mixins.deliverable import DeliverableEventMixin
from sincpro_framework.ddd.importing.imports import EntityImports
from sincpro_framework.ddd.reads.reads import EntityReads, named_in_type
from sincpro_framework.ddd.repositories.active_record import ActiveRecordMixin
from sincpro_framework.ddd.repositories.capabilities import (
    Analyzes,
    Extends,
    Transacts,
    WritesInBulk,
)
from sincpro_framework.ddd.repositories.repository import IRepository
from sincpro_framework.entrypoints.services.architecture_view import (
    architecture_markdown,
    architecture_view,
)
from sincpro_framework.entrypoints.services.gateway import Gateway
from sincpro_framework.interactions import Interaction
from sincpro_framework.interactions.entrypoint.problems import (
    find_problems as interaction_problems,
)
from sincpro_framework.introspection.entity_tags import Role, entities_of, role_of
from sincpro_framework.introspection.inspector import response_of
from sincpro_framework.sincpro_abstractions import DataTransferObject
from sincpro_framework.tenancy.entrypoint.tenancy import Tenancy
from sincpro_framework.use_bus import UseFramework

"""The class-level calls of `ActiveRecordMixin`: `Invoice.get(…)` is a read through the model."""
REPOSITORY_READS = frozenset(
    {
        "get",
        "get_by",
        "one",
        "first",
        "search",
        "browse",
        "fetch_all",
        "stream",
        "count",
        "exists",
        "pluck",
        "fingerprint",
        "measures",
        "group_by",
        "group_by_levels",
        "count_groups",
        "distinct",
    }
)
"""What `ReadsAggregates` and `Analyzes` answer: `self.repository.exists(…)` reads through the
repository."""
WRITES = frozenset({"save", "remove", "archive"})
"""The calls a use case writes with — on a repository or on a record."""


class UseCaseKind(StrEnum):
    """What a handler is, as a design reads it — one word per class, most specific first."""

    INTERACTION = "interaction"
    """An `Interaction`: state driven by a client over several calls."""
    RECORD_OPERATIONS = "record_operations"
    """`EntityReads` and what extends it — reads, edits, imports, a conversation."""
    EVENT_HANDLER = "event_handler"
    """A Feature or ApplicationService registered for a domain event."""
    FEATURE = "feature"
    APP_SERVICE = "app_service"


class DependencyKind(StrEnum):
    """What a bus's dependency is to the design."""

    BOUNDED_CONTEXT = "bounded_context"
    """Another context's bus, called as `self.<name>(Command, Response)`."""
    REPOSITORY = "repository"
    COMPONENT = "component"
    """An adapter, a setting, a client — anything else."""


class IntegrationKind(StrEnum):
    """How one context reaches another."""

    BUS = "bus"
    """A use case calls the other context's bus."""
    ACTIVE_RECORD = "active_record"
    """A use case reads a model bound to the other context's repository."""
    EVENT = "event"
    """A use case of the other context handles an event this one records."""


@dataclass
class SourceFacts:
    """What a class's own source says that no registry knows — parsed, never run; unknown
    (`readable=False`) when the source cannot be read (a class built at runtime, a module
    without a file).

        SourceFacts.of(IssueInvoice)
            ->  SourceFacts(attributes={"payments", "repository"},
                            model_calls={("Invoice", "fetch_all")},
                            writes_through={"repository": 1},
                            calls={"payments": {"QueryPaidAmount"}}, …)
    """

    attributes: set[str] = field(default_factory=set)
    """Every `self.<name>` it reads."""
    read_through: set[str] = field(default_factory=set)
    """Every `self.<name>` it reads records through — `self.repository.get(…)`, or the unit of
    work it opened (`with self.repository.context() as repository: repository.get(…)`)."""
    model_calls: set[tuple[str, str]] = field(default_factory=set)
    """Every `<Name>.<method>(…)` but a write, as `(name, method)` — resolved later against the
    models: a read when the method is Active Record's own or a classmethod of the model
    (`Invoice.overdue()` as much as `Invoice.fetch_all()`), never a staticmethod that only
    builds a criteria."""
    saved_through: set[str | type] = field(default_factory=set)
    """The class each record a repository writes was made from (`repository.save(invoice)`,
    `invoice = Invoice(…)`, `repository.save(pago.cuotas)`) — a name resolved later against
    the models, or the class itself when the annotations said it."""
    read_models: set[type] = field(default_factory=set)
    """The entities read without naming them: through a relation (`pago.cuotas`) or a helper
    of another class whose annotation answers them (`seleccion.pendientes() -> tuple[Cuota]`)."""
    calls: dict[str, set[str | type]] = field(default_factory=dict)
    """By `self.<name>`, the class of each message built in a call to it —
    `self.payments(QueryPaidAmount(…))` → `{"payments": {"QueryPaidAmount"}}`."""
    writes_through: Counter[str] = field(default_factory=Counter)
    """Calls to `save`, `remove` or `archive` on a `self.<name>` — or on the unit of work it
    opened —, by that name: a write when the name is a repository."""
    writes_on: Counter[str | type] = field(default_factory=Counter)
    """Calls to `save`, `remove` or `archive` on a class name, or on a local made from one
    (`record = Model.get(…)`, `record = Model(…)`, `for record in Model.fetch_all()`), by that
    class name: a write when the name is an Active Record model."""
    as_system: int = 0
    """Calls to `as_system(…)`."""
    records: list[type[DomainEvent]] = field(default_factory=list)
    """The domain events built inside a `record(…)` call, resolved in the class's module."""
    emits_through: list[type[DomainEvent]] = field(default_factory=list)
    written_with: set[tuple[str | type, str]] = field(default_factory=set)
    """Each thing written with the way it is written — `(Invoice, "save")`,
    `("receipt", "remove")` —: which event an entity that tracks its changes records for it."""
    recorded_on: dict[type, list[type[DomainEvent]]] = field(default_factory=dict)
    """The events recorded on an entity the scope holds (`cobro.record(QrCambiado(…))`), by
    that entity — its own too, though its class never says so."""
    """The domain events the entity methods it calls record (`cuota.marcar_pagada(…)`)."""
    readable: bool = True
    """Whether the source could be read: `False` means the facts are unknown, not empty."""
    location: str | None = None
    """`path:line` of the class, relative to the working directory when under it."""
    purpose: str | None = None
    """The first line of its docstring."""
    read_from: tuple[type, ...] = ()
    """The classes whose source was read — the one that defines the member first, then each
    that defines a helper it reaches: their modules are where the names it uses resolve."""

    def _read_scope(
        self,
        scope: ast.AST,
        returns: Mapping[str, str | type | None],
        names: Mapping[str, Any],
        function: Any = None,
        self_type: type | None = None,
        state: type | None = None,
    ) -> None:
        """Add what one method — or the class, when it has none — says: its locals and the
        unit-of-work aliases it opens are its own, so another method's `record` or
        `repository` never stands for it.

        1. What each local is: the class it is made from by name (`Model(…)`, `Model.get(…)`),
           and the class the annotations say it holds — of the method's parameters, of a
           relation (`pago.cuotas`), of a helper's return —, read until nothing changes.
        2. Each `self.<name>`; each write — through a repository, or on a record —, with what
           it saves; each read through a repository, a model, a relation or a helper.
        3. Each message sent: built in the call, answered by a method of the Command's own
           (`self.feature_bus(self.state.generacion(…))`), or a Command handed the bus
           (`CommandList(…).pages(self.colegiados)`).
        4. Each event recorded — by name, or by a local bound to one (`hecho = A if x else B`)
           —, and each an entity's method records when the scope calls it
           (`cuota.marcar_pagada(…)`).
        Final: the facts added to this one.
        """
        walked = list(ast.walk(scope))
        aliases: dict[str, str] = {}
        made_from: dict[str, str | type] = {}
        known: dict[str, type] = {} if self_type is None else {"self": self_type}
        if state is not None:
            known["self.state"] = state
        for name, hinted in _hints(function).items():
            if name != "return" and (found := _element(hinted)) is not None:
                known[name] = found
        for _ in range(3):  # a local made from another read later in the walk
            for node in walked:
                made = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
                made = node.iter if isinstance(node, ast.For) else made
                targets = (
                    node.targets
                    if isinstance(node, ast.Assign)
                    else [node.target] if isinstance(node, (ast.AnnAssign, ast.For)) else []
                )
                origin = _made_from(made, returns) if made is not None else None
                if isinstance(origin, str) and not isinstance(names.get(origin), type):
                    origin = (
                        None  # `pendientes.filtered(…)` is made from no class of that name
                    )
                held = _type_of(made, known, names)
                for target in targets:
                    if isinstance(target, ast.Tuple):
                        for name, one in zip(target.elts, _unpacked(made, known, names)):
                            if isinstance(name, ast.Name) and one is not None:
                                known[name.id] = one
                if held is None and isinstance(origin, type):
                    held = origin
                elif held is None and isinstance(origin, str):
                    named = names.get(origin)
                    held = named if isinstance(named, type) else None
                for target in targets:
                    if isinstance(target, ast.Name):
                        if origin is not None:
                            made_from[target.id] = origin
                        if held is not None:
                            known[target.id] = held
                if isinstance(node, ast.With):
                    for item in node.items:
                        opened = item.context_expr
                        if (
                            isinstance(opened, ast.Call)
                            and isinstance(opened.func, ast.Attribute)
                            and _held_by_self(opened.func.value) is not None
                            and isinstance(item.optional_vars, ast.Name)
                        ):
                            aliases[item.optional_vars.id] = (
                                _held_by_self(opened.func.value) or ""
                            )
        events = _event_aliases(scope, names)
        for node in walked:
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
            ):
                self.attributes.add(node.attr)
            if isinstance(node, ast.Attribute) and _held_by_self(node) is None:
                holder = _type_of(node.value, known, names)
                related = _element(_hints(holder).get(node.attr)) if holder else None
                if (
                    holder is not None
                    and issubclass(holder, Entity)
                    and related is not None
                    and issubclass(related, Entity)
                ):
                    self.read_models.add(related)
            if not isinstance(node, ast.Call):
                continue
            called = node.func
            if isinstance(called, ast.Attribute):
                receiver_type = _type_of(called.value, known, names) or (
                    names.get(called.value.id)
                    if isinstance(called.value, ast.Name)
                    and isinstance(names.get(called.value.id), type)
                    else None
                )
                if called.attr in WRITES:
                    receiver = called.value
                    through = _held_by_self(receiver)
                    if through is None and isinstance(receiver, ast.Name):
                        through = aliases.get(receiver.id)
                    if through is not None:
                        self.writes_through[through] += 1
                        given = node.args[:1] or [
                            one.value for one in node.keywords if one.arg == "record"
                        ]
                        for argument in given:
                            saved = (
                                argument.elts
                                if isinstance(argument, (ast.List, ast.Tuple, ast.Set))
                                else [argument]
                            )
                            for one in saved:
                                target = _saved_as(one, made_from, returns, known, names)
                                if target is not None:
                                    self.saved_through.add(target)
                                    self.written_with.add((target, called.attr))
                    elif isinstance(receiver, ast.Name):
                        target = (
                            made_from.get(receiver.id)
                            or known.get(receiver.id)
                            or receiver.id
                        )
                        self.writes_on[target] += 1
                        self.written_with.add((target, called.attr))
                elif receiver_type is not None and _projects(receiver_type):
                    for event in _method_emits(receiver_type, called.attr):
                        if event not in self.emits_through:
                            self.emits_through.append(event)
                    answered = _returned(receiver_type, called.attr)
                    on_the_class = isinstance(called.value, ast.Name) and isinstance(
                        names.get(called.value.id), type
                    )  # `Model.build(…)` answers a record it makes, or one Active Record reads
                    if (
                        _held_by_self(called.value) is None
                        and not on_the_class
                        and answered is not None
                        and issubclass(answered, Entity)
                    ):
                        self.read_models.add(answered)
                if called.attr not in WRITES and isinstance(called.value, ast.Name):
                    self.model_calls.add((called.value.id, called.attr))
                if called.attr in REPOSITORY_READS:
                    held = _held_by_self(called.value)
                    if held is None and isinstance(called.value, ast.Name):
                        held = aliases.get(called.value.id)
                    if held is not None:
                        self.read_through.add(held)
                handed = (
                    _class_called(called.value)
                    if isinstance(called.value, ast.Call)
                    else None
                )
                handed_type = names.get(handed) if handed else None
                if isinstance(handed_type, type) and issubclass(
                    handed_type, DataTransferObject
                ):
                    for argument in [*node.args, *(one.value for one in node.keywords)]:
                        bus = _held_by_self(argument)
                        if bus is not None:
                            self.calls.setdefault(bus, set()).add(handed or "")
            target = _held_by_self(called) or (
                _held_by_self(called.value)
                if isinstance(called, ast.Attribute) and called.attr == "execute"
                else None
            )
            if target is not None:
                for argument in node.args[:1]:
                    built = _class_called(argument)
                    if built is not None and isinstance(argument, ast.Call):
                        if isinstance(argument.func, ast.Name):
                            self.calls.setdefault(target, set()).add(built)
                            continue
                    typed = _type_of(argument, known, names)
                    if typed is not None and issubclass(typed, DataTransferObject):
                        self.calls.setdefault(target, set()).add(typed)
            if _called_name(called) == "as_system":
                self.as_system += 1
            if _called_name(called) == "record":
                holder = (
                    _type_of(called.value, known, names)
                    if isinstance(called, ast.Attribute)
                    else None
                )
                for argument in node.args:
                    if isinstance(argument, ast.Call) and isinstance(argument.func, ast.Name):
                        named = names.get(argument.func.id)
                        for event in (
                            [named] if isinstance(named, type) else []
                        ) + events.get(argument.func.id, []):
                            if not issubclass(event, DomainEvent):
                                continue
                            if event not in self.records:
                                self.records.append(event)
                            if holder is not None and issubclass(holder, Entity):
                                on = self.recorded_on.setdefault(holder, [])
                                if event not in on:
                                    on.append(event)

    @classmethod
    def of(cls, owner: type, member: str | None = None) -> "SourceFacts":
        """The facts of `owner`'s own body — never of the classes it inherits. With `member`,
        those of that method alone — read on the class that defines it, which may be a base —
        and of the methods of that class it calls, at any depth (`self._payment(…)`): one
        operation of an interaction, not the whole class.

        1. Its source, parsed; an unreadable one — or a member its class's source does not
           define — answers no facts.
        2. Each method on its own: the names a `with self.<name>.context() as <alias>` binds,
           so a read through the alias counts as a read through `self.<name>`; and the class
           each local is made from — `Model(…)`, `Model.get(…)`, `repository.get(Model, …)`,
           or a method of the class whose return is annotated with it
           (`def _payment(self, id) -> Payment`).
        3. Each `self.<name>`, each read through one, each `<Name>.<active record call>(…)`,
           each write, each `as_system(…)`.
        4. Each `record(<Event>(…))`: `<Event>` looked up in the module's globals, kept when it
           is a DomainEvent.
        Final: the facts, events in the order they first appear.
        """
        if member is None:
            purpose = _purpose_of(owner, member)
            tree = _class_tree(owner)
            if tree is None:
                return cls(readable=False, purpose=purpose, read_from=(owner,))
            own = _methods(tree)
            facts = cls(location=_location(owner), purpose=purpose, read_from=(owner,))
            returns = {name: _return_class(owner, one) for name, one in own.items()}
            for scope in [*own.values()] or [tree]:
                facts._read_scope(
                    scope,
                    returns,
                    _module_names([owner]),
                    (
                        inspect.getattr_static(owner, scope.name, None)
                        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef))
                        else None
                    ),
                    owner if issubclass(owner, Entity) else None,
                )
            return facts
        definer = next((base for base in owner.__mro__ if member in vars(base)), owner)
        purpose = _purpose_of(definer, member)
        start = _dispatched(owner, member)
        if start is None or start[0] is not definer:
            return cls(readable=False, purpose=purpose, read_from=(definer,))
        reached = _reached(owner, start)
        facts = cls(
            location=_location(vars(definer)[member]),
            purpose=purpose,
            read_from=tuple(dict.fromkeys(one[0] for one in reached)),
        )
        returns = {
            name: _return_class(found[0], found[2])
            for name in {one[1] for one in reached}
            if (found := _dispatched(owner, name)) is not None
        }
        declaration = getattr(owner, "declaration", None)
        state = getattr(declaration, "state", None)
        for scope_class, name, method in reached:
            facts._read_scope(
                method,
                returns,
                _module_names([scope_class]),
                inspect.getattr_static(scope_class, name, None),
                state=state if isinstance(state, type) else None,
            )
        return facts


def _held_by_self(node: ast.expr) -> str | None:
    """`repository` of `self.repository` — `None` for anything else."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return node.attr
    return None


class _ClassIndex(ast.NodeVisitor):
    """Every class a module's source defines, by its qualified name as Python writes it —
    `Outer.Inner`, `composed.<locals>.Invoice` —; more than one when a name is defined again.
    """

    def __init__(self, module: ast.Module) -> None:
        self.classes: dict[str, list[ast.ClassDef]] = {}
        self._path: list[str] = []
        self.visit(module)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._path += [node.name, "<locals>"]
        self.generic_visit(node)
        del self._path[-2:]

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._path.append(node.name)
        self.classes.setdefault(".".join(self._path), []).append(node)
        self.generic_visit(node)
        self._path.pop()


@lru_cache(maxsize=256)
def _classes_in(source: str) -> Mapping[str, list[ast.ClassDef]]:
    """The classes of a module's source, parsed once however many of them a map reads —
    `architecture_of` lets go of them when its map is written."""
    return _ClassIndex(ast.parse(source)).classes


def _first_line(node: ast.ClassDef) -> int:
    """The line a class starts on, its first decorator's when it has one — as `inspect` counts."""
    return node.decorator_list[0].lineno if node.decorator_list else node.lineno


def _class_definition(owner: type) -> ast.ClassDef | None:
    """The `ClassDef` of `owner` in its module's source; `None` when there is no source, or it
    defines no class of that name.

    1. The one class of that qualified name.
    2. Several — a class defined again, or once per branch —: the one `inspect` says is running.
    """
    try:
        source = inspect.getsource(sys.modules[owner.__module__])
        candidates = _classes_in(source).get(owner.__qualname__, [])
        if len(candidates) < 2:
            return candidates[0] if candidates else None
        line = inspect.getsourcelines(owner)[1]
    except (KeyError, OSError, TypeError, SyntaxError):
        return None
    return next((one for one in candidates if _first_line(one) == line), None)


def _class_tree(owner: type) -> ast.AST | None:
    """The `ClassDef` of `owner`, from its module parsed whole so indentation never trips it —
    or its own source alone when the module does not name it; `None` with no source to read.
    """
    definition = _class_definition(owner)
    if definition is not None:
        return definition
    try:
        return ast.parse(textwrap.dedent(inspect.getsource(owner)))
    except (OSError, TypeError, SyntaxError):
        return None


def _relative(path: Path, line: int) -> str:
    """`path:line`, the path relative to the working directory when under it."""
    try:
        path = path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        pass
    return f"{path.as_posix()}:{line}"


def _location(owner: type) -> str | None:
    """`path:line` of `owner`, relative to the working directory when under it."""
    definition = _class_definition(owner) if isinstance(owner, type) else None
    try:
        path = Path(inspect.getsourcefile(owner) or "")
        line = _first_line(definition) if definition else inspect.getsourcelines(owner)[1]
    except (OSError, TypeError):
        return None
    return _relative(path, line)


def _declared(at: str) -> str | None:
    """Where a rule was declared (`/abs/path.py:12`), relative to the working directory when
    under it; `None` when nothing says."""
    path, _, line = at.rpartition(":")
    return _relative(Path(path), int(line)) if path and line.isdigit() else None


def _class_called(node: ast.expr) -> str | None:
    """`Model` of `Model(…)`, `Model.get(…)` or `Model.fetch_all()` — the class a value is made
    from; `None` for anything else."""
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            return node.func.id
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            return node.func.value.id
    return None


def _type_name(annotation: Any) -> str:
    """How a field's type reads without its modules: `str`, `int | None`, `list[Line]`,
    `EntityID[Project]`."""
    if isinstance(annotation, type) and not getattr(annotation, "__args__", None):
        return annotation.__name__
    written = str(annotation).replace("typing.", "").replace("NoneType", "None")
    return re.sub(r"\b(?:[A-Za-z_]\w*\.)+([A-Za-z_]\w*)", r"\1", written)


def _shape(model: Any) -> dict[str, Any] | None:
    """A DTO's class name and its fields with their types — `None` for no class; a class with
    no fields is `{"class": "None"}` when it is `NoneType`."""
    if model is None:
        return None
    if model is type(None):
        return {"class": "None", "fields": {}}
    fields = getattr(model, "model_fields", None)
    return {
        "class": getattr(model, "__name__", str(model)),
        "fields": (
            {name: _type_name(one.annotation) for name, one in fields.items()}
            if isinstance(fields, Mapping)
            else {}
        ),
    }


def _called_name(called: ast.expr) -> str | None:
    """`as_system` of `as_system(…)`, `security.as_system(…)` or `self.x.as_system(…)`."""
    if isinstance(called, ast.Name):
        return called.id
    if isinstance(called, ast.Attribute):
        return called.attr
    return None


def _first_sentence(doc: str) -> str:
    """The first sentence of a docstring's first paragraph, its lines joined — what a reader
    takes the class to be for."""
    paragraph = " ".join(doc.strip().split("\n\n")[0].split())
    found = re.search(r"^(.+?[.!?])(?:\s|$)", paragraph)
    return found.group(1) if found else paragraph


def _documents_fields(purpose: str | None) -> bool:
    """Whether a docstring's first sentence documents a field (``id``: the due's.) rather than
    saying what the class is for."""
    return bool(purpose) and re.match(r"^`{1,2}\w+`{1,2}\s*:", purpose or "") is not None


def _purpose_of(owner: type, member: str | None = None) -> str | None:
    """The first sentence of `owner`'s own docstring — or, with `member`, of that method's —;
    `None` for an inherited one, one a dataclass wrote (`Invoice(id, total)`), one that opens
    with its steps (`1. Who reviews …`: how, not what for), or one that documents a field."""
    if member is not None:
        method = inspect.unwrap(vars(owner).get(member, None) or (lambda: None))
        doc = getattr(method, "__doc__", None)
    else:
        doc = vars(owner).get("__doc__")
        if any(doc == vars(base).get("__doc__") for base in owner.__mro__[1:]):
            doc = None
    doc = inspect.cleandoc(doc) if isinstance(doc, str) else None
    if not doc or not doc.strip() or doc.startswith(f"{owner.__name__}("):
        return None
    if re.match(r"^(?:\d+(?:\.\d+)*\.|[-*•])\s", doc.strip()):
        return None
    purpose = _first_sentence(doc)
    return None if _documents_fields(purpose) else purpose


def _methods(tree: ast.AST) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """The methods a class's own body defines, by name."""
    body = tree if isinstance(tree, ast.ClassDef) else None
    if body is None:
        body = next((one for one in ast.walk(tree) if isinstance(one, ast.ClassDef)), None)
    if body is None:
        return {}
    return {
        one.name: one
        for one in body.body
        if isinstance(one, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _module_names(classes: Iterable[type]) -> Mapping[str, Any]:
    """The globals of the modules `classes` are defined in, the first class's first — where
    the names their source uses resolve."""
    return ChainMap(
        *(
            vars(sys.modules[one.__module__])
            for one in dict.fromkeys(classes)
            if one.__module__ in sys.modules
        )
    )


Method = tuple[type, str, ast.FunctionDef | ast.AsyncFunctionDef]
"""A method as read: the class whose source defines it, its name, its parsed body."""


def _dispatched(owner: type, name: str, after: type | None = None) -> Method | None:
    """The method `self.<name>` runs on `owner` — or `super().<name>` from a method of
    `after`: the first class past it in the MRO —, read from the class that defines it;
    `None` when that is the framework's own, or has no source to read."""
    order = owner.__mro__
    if after is not None and after in order:
        order = order[order.index(after) + 1 :]
    definer = next((base for base in order if name in vars(base)), None)
    if (
        definer is None
        or definer is object
        or definer.__module__.startswith(("sincpro_framework", "typing"))
    ):
        return None
    tree = _class_tree(definer)
    method = _methods(tree).get(name) if tree is not None else None
    return None if method is None else (definer, name, method)


def _reached(owner: type, start: Method) -> list[Method]:
    """`start` and every method it calls, at any depth, in the order first reached — each as
    Python dispatches it on `owner`: `self.<name>(…)` from the top of the MRO, so a subclass's
    override; `super().<name>(…)` from past the class of the method that calls it;
    `super(Named, self).<name>(…)` from past `Named`."""
    reached = [start]
    for definer, _, method in reached:
        module = _module_names([definer])
        for node in ast.walk(method):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            called = node.func
            above = (
                isinstance(called.value, ast.Call)
                and isinstance(called.value.func, ast.Name)
                and called.value.func.id == "super"
            )
            if _held_by_self(called) is None and not above:
                continue
            past: type | None = None
            if above and isinstance(called.value, ast.Call):
                named = called.value.args[0] if called.value.args else None
                past = (
                    definer
                    if named is None
                    else module.get(named.id) if isinstance(named, ast.Name) else None
                )
                if not isinstance(past, type):
                    continue  # a super() the source cannot place is no edge
            found = _dispatched(owner, called.attr, past)
            if found is not None and all(
                (one[0], one[1]) != (found[0], found[1]) for one in reached
            ):
                reached.append(found)
    return reached


def _annotated_class(annotation: ast.expr | None) -> str | None:
    """`Payment` of `-> Payment`, `-> "Payment"`, `-> Payment | None` or
    `-> Optional[Payment]`; `None` for anything else."""
    if isinstance(annotation, ast.Name):
        return annotation.id
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        return annotation.value.split("|")[0].strip().strip("\"'").rsplit(".", 1)[-1] or None
    if isinstance(annotation, ast.BinOp):
        return _annotated_class(annotation.left)
    if isinstance(annotation, ast.Subscript) and isinstance(annotation.value, ast.Name):
        if annotation.value.id == "Optional":
            return _annotated_class(annotation.slice)
    return None


def _return_class(
    definer: type, method: ast.FunctionDef | ast.AsyncFunctionDef
) -> str | type | None:
    """The class a helper is annotated to return, resolved in the module of the class that
    defines it — a subclass's override answers its own module's class —; the bare name when
    that module does not hold it."""
    name = _annotated_class(method.returns)
    found = _module_names([definer]).get(name) if name is not None else None
    return found if isinstance(found, type) else name


def _made_from(made: ast.expr, returns: Mapping[str, str | type | None]) -> str | type | None:
    """The class a local is made from: `Model(…)`, `Model.get(…)`, a read that names the class
    (`repository.get(Model, …)`), or a method of the class annotated to return it."""
    if isinstance(made, ast.Call) and isinstance(made.func, ast.Attribute):
        if made.func.attr in REPOSITORY_READS and made.args:
            first = made.args[0]
            if isinstance(first, ast.Name) and first.id[:1].isupper():
                return first.id
        helper = _held_by_self(made.func)
        if helper is not None:
            return returns.get(helper)
    return _class_called(made)


def _hints(owner: Any) -> dict[str, Any]:
    """The resolved annotations of a class — its bases' too — or of a function or a method,
    each on its own: one name the module only imports for a type checker leaves the others
    resolved; `{}` for anything else."""
    function = getattr(owner, "__func__", owner)
    fields_of_model = {
        name: one.annotation
        for name, one in (getattr(function, "model_fields", None) or {}).items()
    }  # a generic model's fields, each as its subclass resolved it (`message: MensajeDelPago`)
    try:
        return {**typing.get_type_hints(function), **fields_of_model}
    except Exception:  # noqa: BLE001 — resolved one by one below
        pass
    layers = (
        [one for one in reversed(function.__mro__) if one is not object]
        if isinstance(function, type)
        else [function]
    )
    found: dict[str, Any] = {}
    for layer in layers:
        module = sys.modules.get(getattr(layer, "__module__", ""), None)
        scope = dict(vars(module)) if module is not None else {}
        if isinstance(layer, type):
            scope.update(vars(layer))
        for name, annotation in (getattr(layer, "__annotations__", None) or {}).items():
            if isinstance(annotation, str):
                try:
                    annotation = eval(
                        annotation, scope
                    )  # noqa: S307 — an annotation, as typing does
                except Exception:  # noqa: BLE001 — this one says nothing
                    continue
            found[name] = annotation
    return {**found, **fields_of_model}


def _element(annotation: Any) -> type | None:
    """The class an annotation holds, a collection's element when it is one: `Cuota`,
    `Cuota | None`, `list[Cuota]`, `tuple[Cuota, ...]`, `EntityCollection[Cuota]` → `Cuota`;
    `EntityKey[Cuota]`, `str`, `None` → `None`."""
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType, typing.Annotated):
        found = [
            _element(one) for one in typing.get_args(annotation) if one is not type(None)
        ]
        return next((one for one in found if one is not None), None)
    if origin is not None:
        arguments = typing.get_args(annotation)
        iterable = isinstance(origin, type) and issubclass(origin, (CollectionsIterable,))
        if (iterable or origin is EntityCollection) and arguments:
            return _element(arguments[0])
        return None
    if isinstance(annotation, type) and annotation.__module__ != "builtins":
        return annotation
    return None


def _returned(owner: type, member: str) -> type | None:
    """The class `owner.member(…)` answers, as its return annotation says."""
    found = inspect.getattr_static(owner, member, None)
    answer = _hints(found).get("return") if found is not None else None
    return owner if answer is typing.Self else _element(answer)


def _type_of(
    expression: ast.expr | None, known: Mapping[str, type], names: Mapping[str, Any]
) -> type | None:
    """The class a value holds — or holds many of —, as far as the source and the annotations
    say, never running anything:

        Cuota(…), Cuota.get(…), repository.get(Cuota, …)     ->  Cuota
        pago.cuotas         (cuotas: EntityCollection[Cuota])  ->  Cuota
        seleccion.pendientes()       (-> tuple[Cuota, ...])    ->  Cuota
        cuotas.filtered(…), cuotas[0], [c for c in cuotas]     ->  Cuota
        A if ok else B                                         ->  A
    """
    if expression is None:
        return None
    if isinstance(expression, ast.Name):
        return known.get(expression.id)
    if isinstance(expression, ast.IfExp):
        return _type_of(expression.body, known, names) or _type_of(
            expression.orelse, known, names
        )
    if isinstance(expression, ast.Subscript):
        return _type_of(expression.value, known, names)
    if isinstance(expression, (ast.List, ast.Tuple, ast.Set)):
        return next(
            (
                found
                for one in expression.elts
                if (found := _type_of(one, known, names)) is not None
            ),
            None,
        )
    if isinstance(expression, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        inner = dict(known)
        for generator in expression.generators:
            if isinstance(generator.target, ast.Name):
                found = _type_of(generator.iter, inner, names)
                if found is not None:
                    inner[generator.target.id] = found
        return _type_of(expression.elt, inner, names)
    if isinstance(expression, ast.Attribute):
        if _held_by_self(expression) is not None and "self" not in known:
            return known.get(f"self.{expression.attr}")
        holder = _type_of(expression.value, known, names)
        return _element(_hints(holder).get(expression.attr)) if holder is not None else None
    if not isinstance(expression, ast.Call):
        return None
    called = expression.func
    if isinstance(called, ast.Name):
        named = names.get(called.id)
        if isinstance(named, type):
            return named
        return _element(_hints(named).get("return")) if callable(named) else None
    if not isinstance(called, ast.Attribute):
        return None
    if called.attr in REPOSITORY_READS and expression.args:
        first = expression.args[0]
        if isinstance(first, ast.Name) and isinstance(names.get(first.id), type):
            return names[first.id]
    if isinstance(called.value, ast.Name) and isinstance(names.get(called.value.id), type):
        model = names[called.value.id]
        return _returned(model, called.attr) or model
    holder = _type_of(called.value, known, names)
    if holder is None:
        return None
    if hasattr(holder, called.attr):
        return _returned(holder, called.attr)
    # a collection of `holder` filtered, sorted or sliced keeps its element
    return holder if hasattr(EntityCollection, called.attr) else None


def _saved_as(
    saved: ast.expr,
    made_from: Mapping[str, str | type],
    returns: Mapping[str, str | type | None],
    known: Mapping[str, type],
    names: Mapping[str, Any],
) -> str | type | None:
    """What a record handed to a write is: the class a local was made from by name, the class
    a call builds, the class the annotations say it holds — else a name resolved later against
    the models (`None` when nothing names it)."""
    if isinstance(saved, ast.Name) and saved.id in made_from:
        return made_from[saved.id]
    made = _made_from(saved, returns) if isinstance(saved, ast.Call) else None
    if isinstance(made, type) or (made is not None and isinstance(names.get(made), type)):
        return made
    return _type_of(saved, known, names) or made


def _unpacked(
    expression: ast.expr | None, known: Mapping[str, type], names: Mapping[str, Any]
) -> list[type | None]:
    """The class at each position of a tuple a call answers —
    `pendientes, omitidas = seleccion.leer()` with `-> tuple[EntityCollection[Cuota], int]`
    gives `[Cuota, None]`; `[]` when nothing says."""
    if not (isinstance(expression, ast.Call) and isinstance(expression.func, ast.Attribute)):
        return []
    holder = _type_of(expression.func.value, known, names)
    if holder is None and isinstance(expression.func.value, ast.Name):
        named = names.get(expression.func.value.id)
        holder = named if isinstance(named, type) else None
    method = (
        inspect.getattr_static(holder, expression.func.attr, None)
        if holder is not None
        else None
    )
    answer = _hints(method).get("return") if method is not None else None
    arguments = typing.get_args(answer) if typing.get_origin(answer) is tuple else ()
    if not arguments or Ellipsis in arguments:
        return []
    return [_element(one) for one in arguments]


def _event_aliases(scope: ast.AST, names: Mapping[str, Any]) -> dict[str, list[type]]:
    """Locals bound to an event class — `hecho = PagoEnviado if online else PagoCobrado` —
    with every class they may hold."""
    found: dict[str, list[type]] = {}
    for node in ast.walk(scope):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        options = (
            [node.value.body, node.value.orelse]
            if isinstance(node.value, ast.IfExp)
            else [node.value]
        )
        events = [
            names[one.id]
            for one in options
            if isinstance(one, ast.Name)
            and isinstance(names.get(one.id), type)
            and issubclass(names[one.id], DomainEvent)
        ]
        if isinstance(target, ast.Name) and events:
            found[target.id] = events
    return found


def _declared_events(entity: type) -> list[type[DomainEvent]]:
    """The events an entity names as a class attribute for the framework to record — on each
    save that changes it (`change_event = TarifaCorregida`), on each change to a message
    (`event_class = EventoDeMensaje`) —; the project's own, never the framework's defaults.
    """
    found: list[type[DomainEvent]] = []
    for name in sorted(dir(entity)):
        definer = next((base for base in entity.__mro__ if name in vars(base)), None)
        if definer is None or definer.__module__.startswith("sincpro_framework"):
            continue
        value = vars(definer)[name]
        if (
            isinstance(value, type)
            and issubclass(value, DomainEvent)
            and not value.__module__.startswith("sincpro_framework")
            and value not in found
        ):
            found.append(value)
    return found


_FOLLOWED: dict[tuple[type, str], tuple[type[DomainEvent], ...]] = {}
"""The events each entity method was found to record, read once per process — only a whole
reading is kept, never one a cycle cut short."""

_FOLLOWING = threading.local()
"""The methods being read on this thread, outermost first: one met again is a cycle."""


def _projects(cls: type) -> bool:
    """Whether a class is the project's own — neither the framework's nor a library's."""
    module = cls.__module__.split(".")[0]
    return module not in {"sincpro_framework", "builtins", "typing", "pydantic"} and (
        module not in sys.stdlib_module_names
    )


def _method_emits(entity: type, member: str) -> tuple[type[DomainEvent], ...]:
    """The events `entity.member(…)` records — itself, or through the methods it calls on
    itself (`self._liberar()`), on the entities it holds (`for cuota in self.cuotas:
    cuota.marcar_pagada()`) and on the classes it builds (`Cuota.generar_para_el_mes(…)`); none
    for a method of the framework or one without source. `entity` is any class of the project —
    an entity, or a domain object that makes them (`GeneracionDeCuotas.cuotas()`).

        _method_emits(Cuota, "marcar_pagada")    ->  (CuotaPagada,)
    """
    key = (entity, member)
    if key in _FOLLOWED:
        return _FOLLOWED[key]
    following: list[tuple[type, str]] = getattr(_FOLLOWING, "stack", None) or []
    if key in following:
        return ()  # a cycle: the outermost reading adds what this one would
    found = _dispatched(entity, member)
    if found is None:
        return ()
    definer, _, method = found
    facts = SourceFacts()
    _FOLLOWING.stack = [*following, key]
    try:
        facts._read_scope(
            method,
            {},
            _module_names([definer]),
            inspect.getattr_static(definer, member, None),
            entity,
        )
    finally:
        _FOLLOWING.stack = following
    emitted = tuple(dict.fromkeys([*facts.records, *facts.emits_through]))
    if not following:
        _FOLLOWED[key] = emitted
    return emitted


def _dotted(cls: type) -> str:
    """`module.Qualname` — what names a class in the map, stable between runs."""
    return f"{cls.__module__}.{cls.__qualname__}"


def _every_subclass(base: type) -> list[type]:
    """Every subclass of `base`, at any depth, each once, ordered by its dotted name."""
    found: dict[type, None] = {}
    waiting = list(base.__subclasses__())
    while waiting:
        one = waiting.pop()
        if one not in found:
            found[one] = None
            waiting += one.__subclasses__()
    return sorted(found, key=_dotted)


def effective_patterns(mechanisms: Mapping[str, int]) -> float:
    """How many mechanisms answer one question, weighed by use: `exp(H)`, the Shannon entropy
    `H = −Σ pᵢ·ln pᵢ` of their shares (Hill number of order 1), to two decimals.

        effective_patterns({"repository": 10})                      ->  1.0
        effective_patterns({"repository": 5, "active_record": 5})   ->  2.0
        effective_patterns({"repository": 9, "active_record": 1})   ->  1.38
        effective_patterns({})                                      ->  0.0

    Context: a plain count says two patterns whether one is used once or half the time; this
    says how many the code really leans on — 1 means one pattern answers the question.
    """
    total = sum(mechanisms.values())
    if total == 0:
        return 0.0
    entropy = -sum(
        (count / total) * math.log(count / total) for count in mechanisms.values() if count
    )
    return round(math.exp(entropy), 2)


def _kind(handler: type, dto: type, app_service: bool) -> UseCaseKind:
    """What `handler` is for the design, the most specific word first."""
    if issubclass(handler, Interaction):
        return UseCaseKind.INTERACTION
    if issubclass(handler, EntityReads):
        return UseCaseKind.RECORD_OPERATIONS
    if issubclass(dto, DomainEvent):
        return UseCaseKind.EVENT_HANDLER
    return UseCaseKind.APP_SERVICE if app_service else UseCaseKind.FEATURE


def _repository(repository: IRepository) -> dict[str, Any]:
    """What a repository dependency offers: its capabilities by type and by engine, whether it
    publishes on commit, and the hooks it runs."""
    hooks = repository.hooks
    return {
        "kind": DependencyKind.REPOSITORY,
        "type": _dotted(type(repository)),
        "transacts": isinstance(repository, Transacts),
        "analyzes": isinstance(repository, Analyzes),
        "writes_in_bulk": isinstance(repository, WritesInBulk),
        "extends": isinstance(repository, Extends),
        "engine": asdict(repository.capabilities),
        "publishes_on_commit": repository.publishes_on_commit is not None,
        "hooks": (
            sorted(one.__name__ for one in hooks.in_force()) if hooks is not None else []
        ),
    }


def _dependencies(bus: UseFramework) -> dict[str, dict[str, Any]]:
    """Each dependency of `bus` by name, said as what it is to the design."""
    described: dict[str, dict[str, Any]] = {}
    for name, dependency in sorted(bus.dynamic_dep_registry.items()):
        if isinstance(dependency, UseFramework):
            described[name] = {
                "kind": DependencyKind.BOUNDED_CONTEXT,
                "context": dependency.name,
            }
        elif isinstance(dependency, IRepository):
            described[name] = _repository(dependency)
        else:
            described[name] = {
                "kind": DependencyKind.COMPONENT,
                "type": _dotted(type(dependency)),
            }
    return described


def _models_by_context(buses: Iterable[UseFramework]) -> dict[type, str]:
    """Every Active Record model, with the context whose repository it is bound to — a model
    bound to a repository no bus holds is left out."""
    buses = list(buses)
    configured: dict[type, str] = {
        mixin: bus.name for bus in buses for mixin in bus.active_record_mixins
    }
    owners: dict[int, str] = {}
    for bus in buses:
        for dependency in bus.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository):
                owners.setdefault(id(dependency), bus.name)
    models: dict[type, str] = {}
    for model in _every_subclass(ActiveRecordMixin):
        bound = getattr(model, "_bound_repository", None)
        if not issubclass(model, Entity) or bound is None:
            continue
        by = next((configured[one] for one in model.__mro__ if one in configured), None)
        if by is not None:
            models[model] = by
        elif id(bound) in owners:
            models[model] = owners[id(bound)]
    return models


def _routed_classes(node: ast.AST, module: Mapping[str, Any]) -> list[type]:
    """The classes a branch of an `execute` routes: a `case Get():` of a `match dto:`, or an
    `if isinstance(dto, ImportOptions):` — one class or a tuple of them."""
    named: list[ast.expr] = []
    if isinstance(node, ast.match_case) and isinstance(node.pattern, ast.MatchClass):
        named = [node.pattern.cls]
    elif (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Call)
        and isinstance(node.test.func, ast.Name)
        and node.test.func.id == "isinstance"
        and len(node.test.args) == 2
    ):
        second = node.test.args[1]
        named = list(second.elts) if isinstance(second, ast.Tuple) else [second]
    found = [module.get(one.id) for one in named if isinstance(one, ast.Name)]
    return [one for one in found if isinstance(one, type)]


def _operation_members(handler: type, dto: type) -> list[str] | None:
    """The member `dto` is routed to by the first `execute` of `handler`'s classes whose
    `match dto:` has a case for it, and every member that member calls on `self`, at any
    depth, through the framework's methods too; `None` when the handler routes by its own
    `execute`, or no `execute` routes `dto`.

        _operation_members(ConversacionPago, CommandEscribirPago)
            ->  ["post_message", …, "actor_display", …]
    """
    if "execute" in vars(handler):
        return None
    entry: str | None = None
    for base in handler.__mro__:
        tree = _class_tree(base) if "execute" in vars(base) else None
        method = _methods(tree).get("execute") if tree is not None else None
        if method is None:
            continue
        module = _module_names([base])
        for node in ast.walk(method):
            routed = _routed_classes(node, module)
            if any(issubclass(dto, pattern) for pattern in routed):
                entry = next(
                    (
                        one.func.attr
                        for statement in getattr(node, "body", ())
                        for one in ast.walk(statement)
                        if isinstance(one, ast.Call)
                        and isinstance(one.func, ast.Attribute)
                        and _held_by_self(one.func) is not None
                    ),
                    None,
                )
                break
        if entry is not None:
            break
    if entry is None:
        return None
    members = [entry]
    for name in members:
        definer = next((base for base in handler.__mro__ if name in vars(base)), None)
        tree = _class_tree(definer) if definer is not None else None
        method = _methods(tree).get(name) if tree is not None else None
        for node in ast.walk(method) if method is not None else ():
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and _held_by_self(node.func) is not None
                and node.func.attr not in members
            ):
                members.append(node.func.attr)
    return members


@dataclass
class _Composition:
    """What the whole composition knows before one context is written: every model bound,
    every event handled, and the source facts of every class read once."""

    buses: tuple[UseFramework, ...]
    models: dict[type, str]
    handled: dict[str, list[dict[str, str]]]
    """By wire name — what dispatch selects a receiving bus by, whatever class each side
    declares —, the use cases that handle each event: their context and handler."""
    identities: dict[type, list[str]]
    """Each Command, and each handler, with the identities of the use cases it is — what a
    rule's `within` names either way: one for a Command, every Command a handler answers."""
    tagged: dict[type, set[str]] = field(default_factory=dict)
    """Each entity a use case is tagged with, and the contexts whose use cases tag it."""
    facts: dict[tuple[type, str | None], SourceFacts] = field(default_factory=dict)
    of_use_case: dict[str, SourceFacts] = field(default_factory=dict)
    emitted: dict[str, list[type[DomainEvent]]] = field(default_factory=dict)
    """Each use case's events by its identity: what it records, what the entity methods it
    calls record, and what its writes record."""
    """Each use case's facts by its identity — one operation's, not its whole class's."""

    def facts_of(self, owner: type, member: str | None = None) -> SourceFacts:
        if (owner, member) not in self.facts:
            self.facts[(owner, member)] = SourceFacts.of(owner, member)
        return self.facts[(owner, member)]

    def operation_facts(self, handler: type, dto: type) -> SourceFacts:
        """The facts of the one operation a framework handler of an entity runs for `dto` —
        what its `execute` routes it to (`case PostMessage(): self.post_message(dto)`) and
        every method of the project's that path reaches (`actor_display`) —; the whole
        class's when the route cannot be read.

        1. The member `dto` is routed to, through every `execute` of the handler's classes.
        2. Each method of the project's reached from it, at any depth — the framework's in
           between read only to follow the path.
        Final: their facts, with the class's location and purpose.
        """
        whole = self.facts_of(handler)
        members = _operation_members(handler, dto)
        if members is None:
            return whole
        reached: list[Method] = []
        for name in members:
            start = _dispatched(handler, name)
            if start is None:
                continue
            for one in _reached(handler, start):
                if all((one[0], one[1]) != (other[0], other[1]) for other in reached):
                    reached.append(one)
        facts = SourceFacts(
            location=whole.location,
            purpose=whole.purpose,
            readable=whole.readable,
            read_from=tuple(dict.fromkeys([handler, *(one[0] for one in reached)])),
        )
        returns = {one[1]: _return_class(one[0], one[2]) for one in reached}
        for definer, name, method in reached:
            facts._read_scope(
                method,
                returns,
                _module_names([definer]),
                inspect.getattr_static(definer, name),
            )
        return facts

    def emits_of(self, entity: type, identities: Iterable[str]) -> list[type[DomainEvent]]:
        """The events an entity records: in its own methods, by a class attribute the
        framework records (`change_event`), and on it by the use cases `identities` name."""
        return list(
            dict.fromkeys(
                [
                    *self.facts_of(entity).records,
                    *_declared_events(entity),
                    *(
                        event
                        for identity in identities
                        if identity in self.of_use_case
                        for event in self.of_use_case[identity].recorded_on.get(entity, ())
                    ),
                ]
            )
        )

    def classmethod_reads(
        self, model: type, method: str, seen: frozenset[str] = frozenset()
    ) -> bool:
        """Whether a classmethod of a model reads: it calls one of Active Record's reads, or
        another classmethod of the model that does, on `cls`; one that only builds a record
        (`Pago.crear_por_mensualidades(…)`) reads nothing. One without source reads."""
        facts = self.facts_of(model, method)
        if not facts.readable:
            return True
        for holder, called in facts.model_calls:
            if holder not in ("cls", model.__name__) or called in seen | {method}:
                continue
            defined = next(
                (vars(one)[called] for one in model.__mro__ if called in vars(one)), None
            )
            if called in REPOSITORY_READS or (
                hasattr(ActiveRecordMixin, called)
                and called not in WRITES
                and not called.startswith("_")
            ):
                return True
            if isinstance(defined, classmethod) and self.classmethod_reads(
                model, called, seen | {method}
            ):
                return True
        return False

    def models_read(
        self, module: Mapping[str, Any], calls: Iterable[tuple[str, str]]
    ) -> list[type]:
        """The Active Record models a use case reads: each `(name, method)` whose name
        resolves to a model in `module` — the names its source sees — and whose method reads:
        Active Record's own, or a classmethod of the model; a staticmethod builds, it does not
        read."""
        found: set[type] = set()
        for name, method in calls:
            model = module.get(name)
            if not isinstance(model, type) or model not in self.models:
                continue
            defined = next(
                (vars(one)[method] for one in model.__mro__ if method in vars(one)), None
            )
            if hasattr(ActiveRecordMixin, method) or (
                isinstance(defined, classmethod) and self.classmethod_reads(model, method)
            ):
                found.add(model)
        return sorted(found, key=_dotted)

    def entities_named(
        self, module: Mapping[str, Any], names: Iterable[str | type]
    ) -> list[type]:
        """The entities `names` resolve to in `module`, bound to Active Record or not — what a
        repository a use case holds saves."""
        found = [name if isinstance(name, type) else module.get(name) for name in names]
        return sorted(
            {one for one in found if isinstance(one, type) and issubclass(one, Entity)},
            key=_dotted,
        )

    def models_named(
        self, module: Mapping[str, Any], names: Iterable[str | type]
    ) -> list[type]:
        """The Active Record models `names` resolve to in `module`."""
        found = [name if isinstance(name, type) else module.get(name) for name in names]
        return sorted(
            {one for one in found if isinstance(one, type) and one in self.models},
            key=_dotted,
        )


def _generated_entry(
    bus: UseFramework,
    dto: type,
    handler: type,
    step: Any,
    access: AccessControl[Any] | None,
) -> dict[str, Any]:
    """An operation the framework wrote for an interaction (start, read, list, presence,
    heartbeat, history): what it is, the shapes it trades, where its interaction is and who may
    call it — the interaction's own facts are told on the operations its class wrote."""
    entry: dict[str, Any] = {
        "kind": UseCaseKind.INTERACTION,
        "handler": _dotted(handler),
        "interaction": handler.__name__,
        "operation": {"member": step.member, "kind": str(step.kind), "generated": True},
        "command": _shape(dto),
        "response": _shape(step.answer),
        "location": _location(handler),
    }
    if access is not None:
        declared = access.requirements_of(dto, bus)
        entry["access"] = str(declared) if declared is not None else "open"
        entry["access_kind"] = str(declared.kind) if declared is not None else "open"
    return entry


def _calls(
    bus: UseFramework, module: Mapping[str, Any], facts: SourceFacts
) -> list[dict[str, str]]:
    """The messages a use case sends: to another context's bus or through `self.feature_bus` —
    each with the context it reaches and the Command's identity there, when the name resolves
    to a class in `module`, the names its source sees."""
    found: list[dict[str, str]] = []
    for through, names in facts.calls.items():
        reached = bus if through == "feature_bus" else bus.dynamic_dep_registry.get(through)
        if not isinstance(reached, UseFramework):
            continue
        for name in names:
            message = name if isinstance(name, type) else module.get(name)
            found.append(
                {
                    "through": through,
                    "context": reached.name,
                    "command": (
                        registered_name(message, reached.name)
                        if isinstance(message, type)
                        else str(name)
                    ),
                }
            )
    return sorted(found, key=lambda one: (one["through"], one["command"]))


WRITING_ROLES = {Role.EDIT, Role.DELETE, Role.ARCHIVE, Role.RESTORE, Role.PURGE}
"""The framework operations on one entity that write it."""

MESSAGE_WRITES = (PostMessage, EditMessage, ChangeMessage, ReactToMessage, ReceiveMessage)
"""The conversation operations that write a message."""


ON_WRITE = {
    "save": ("change_event", "event_class"),
    "remove": ("delete_event", "event_class"),
    "archive": ("archive_event",),
    "restore": ("restore_event",),
}
"""The class attribute naming the event an entity records for each way it is written: a save
that changes it, a removal, an archive, a restore; a message's `event_class` on any change."""


def _events_on_write(entity: type, verbs: Iterable[str]) -> list[type[DomainEvent]]:
    """The events `entity` names for the framework to record (`_declared_events`) that the
    ways it is written (`verbs`) record."""
    declared = _declared_events(entity)
    return list(
        dict.fromkeys(
            event
            for verb in verbs
            for attribute in ON_WRITE.get(verb, ())
            if (event := getattr(entity, attribute, None)) in declared
        )
    )


def _operated(handler: type, dto: type) -> type | None:
    """The entity a framework operation loads and saves — the one its DTO's type names
    (`Edit[Invoice, …]`), else the one its handler is written for (`EntityImports[Invoice]`) —,
    never the tags that only say what the use case concerns."""
    named = named_in_type(dto)
    if named is not None and isinstance(named[0], type) and issubclass(named[0], Entity):
        return named[0]
    for cls in handler.__mro__:
        for base in getattr(cls, "__orig_bases__", ()):
            origin, arguments = typing.get_origin(base), typing.get_args(base)
            if (
                isinstance(origin, type)
                and issubclass(origin, EntityReads)
                and arguments
                and isinstance(arguments[0], type)
                and issubclass(arguments[0], Entity)
            ):
                return arguments[0]
    return None


def _framework_reads(handler: type, dto: type) -> list[type]:
    """What a framework operation on an entity reads with no line of the project saying so:
    the entity a get, a list, a search, its history, an export, a preview or an edit names;
    the record a conversation is about.

        _framework_reads(Cuotas, QueryObtenerCuota)              ->  [Cuota]
        _framework_reads(Conversacion, CommandEscribirPago)      ->  [Pago]
    """
    if not issubclass(handler, EntityReads):
        return []
    conversation = any(
        base.__module__.startswith("sincpro_framework.conversations") for base in dto.__mro__
    )
    if role_of(dto) is Role.COMMAND and not conversation:
        return []
    operated = _operated(handler, dto)
    return [] if operated is None else [operated]


def _framework_writes(handler: type, dto: type) -> list[type]:
    """What a framework operation writes with no line of the project saying so: the entity an
    edit, a delete, an archive, a restore, a purge or an import names; the message a
    conversation's post, edit, change, reaction or receipt writes (the answer's `message`).

        _framework_writes(EditarCobro, CommandEditarCobro)    ->  [CobroPorSeccion]
        _framework_writes(Conversacion, CommandEscribirPago)  ->  [MensajeDelPago]
    """
    if not issubclass(handler, EntityReads):
        return []
    if issubclass(dto, MESSAGE_WRITES):
        message = _element(_hints(response_of(handler, dto)).get("message"))
        return [message] if message is not None and issubclass(message, Entity) else []
    if role_of(dto) in WRITING_ROLES or (
        issubclass(handler, EntityImports) and role_of(dto) is Role.COMMAND
    ):
        operated = _operated(handler, dto)
        return [] if operated is None else [operated]
    return []


def _framework_verbs(handler: type, dto: type) -> set[str]:
    """How a framework operation writes its entity: an edit or a message saves it, a delete or
    a purge removes it, an archive archives it, a restore restores it."""
    if not _framework_writes(handler, dto):
        return set()
    verbs: dict[StrEnum, set[str]] = {
        Role.DELETE: {"remove"},
        Role.PURGE: {"remove"},
        Role.ARCHIVE: {"archive"},
        Role.RESTORE: {"restore"},
    }
    return verbs.get(role_of(dto), {"save"})


def _use_cases(
    bus: UseFramework, composition: _Composition, access: AccessControl[Any] | None
) -> dict[str, dict[str, Any]]:
    """Every use case `bus` answers, by its Command's identity.

    1. Each DTO the bus answers, its handler and its kind; its role (`role_of`) and the
       entities it concerns (`entities_of`) — read off the registrations, never building the
       bus.
    2. What it declared to `access` — `open` for nothing —, when a guard holds the bus.
    3. From its own source: the dependencies it names, how it reads (through a repository it
       holds, through Active Record), how often it runs as the system; for an interaction,
       read per operation — the method and the helpers it calls, not the whole class —, and
       whether that operation hands its write to a Feature.
    Final: by identity.
    """
    app_services = bus.app_service_handlers()
    dependencies = bus.dynamic_dep_registry
    repositories = {
        name for name, one in dependencies.items() if isinstance(one, IRepository)
    }
    use_cases: dict[str, dict[str, Any]] = {}
    for dto, handler in bus.handlers().items():
        kind = _kind(handler, dto, dto in app_services)
        step = handler.declaration.steps.get(dto) if kind is UseCaseKind.INTERACTION else None
        if step is not None and step.method is None:
            use_cases[registered_name(dto, bus.name)] = _generated_entry(
                bus, dto, handler, step, access
            )
            continue
        facts = (
            composition.facts_of(handler, step.member)
            if step is not None
            else (
                composition.operation_facts(handler, dto)
                if issubclass(handler, EntityReads)
                else composition.facts_of(handler)
            )
        )
        composition.of_use_case[registered_name(dto, bus.name)] = facts
        source = _module_names(facts.read_from or (handler,))
        by_active_record = composition.models_read(source, facts.model_calls)
        models = sorted(
            {
                *by_active_record,
                *(one for one in facts.read_models if one in composition.models),
                *_framework_reads(handler, dto),
            },
            key=_dotted,
        )
        on_records = composition.models_named(source, facts.writes_on)
        by_framework = _framework_writes(handler, dto)
        written = sorted(
            {
                *on_records,
                *composition.entities_named(source, facts.saved_through),
                *by_framework,
            },
            key=_dotted,
        )
        writes = (
            sum(facts.writes_through[one] for one in repositories)
            + sum(
                facts.writes_on[model] + facts.writes_on[model.__name__]
                for model in on_records
            )
            + len(by_framework)
        )
        emitted = [
            *facts.records,
            *facts.emits_through,
            *(
                event
                for model in written
                for event in _events_on_write(
                    model,
                    {
                        verb
                        for target, verb in facts.written_with
                        if (target if isinstance(target, type) else source.get(target))
                        is model
                    }
                    | (_framework_verbs(handler, dto) if model in by_framework else set()),
                )
            ),
        ]
        composition.emitted[registered_name(dto, bus.name)] = list(dict.fromkeys(emitted))
        reads = sorted(
            ({"repository"} if facts.read_through & repositories else set())
            | ({"active_record"} if by_active_record else set())
        )
        entry: dict[str, Any] = {
            "kind": kind,
            "handler": _dotted(handler),
            "role": str(role_of(dto)),
            "entities": [one.__name__ for one in entities_of(handler, dto)],
            "uses": sorted(facts.attributes & (set(dependencies) | {"feature_bus"})),
            "reads": reads,
            "models": [
                {"context": composition.models.get(model, bus.name), "entity": model.__name__}
                for model in models
            ],
            "writes": writes,
            "writes_models": [
                {"context": composition.models.get(model, bus.name), "entity": model.__name__}
                for model in written
            ],
            "records": sorted({event.name for event in emitted}),
            "calls": _calls(bus, source, facts),
            "command": _shape(dto),
            "response": _shape(response_of(handler, dto)),
            "replaces": list(bus.replaced_for(dto)),
            "as_system": facts.as_system,
            "purpose": (
                facts.purpose or composition.facts_of(dto).purpose
                if step is not None
                else composition.facts_of(dto).purpose or facts.purpose
            )
            or (composition.facts_of(handler).purpose if step is not None else None),
            "location": facts.location,
            "source_read": facts.readable,
        }
        if access is not None:
            declared = access.requirements_of(dto, bus)
            entry["access"] = str(declared) if declared is not None else "open"
            entry["access_kind"] = str(declared.kind) if declared is not None else "open"
        if kind is UseCaseKind.EVENT_HANDLER:
            entry["reacts_to"] = dto.name
        if kind is UseCaseKind.INTERACTION:
            entry["interaction"] = handler.__name__
            entry["delegates_to_feature"] = "feature_bus" in facts.attributes
            entry["operation"] = {
                "member": step.member if step is not None else None,
                "kind": str(step.kind) if step is not None else None,
                "generated": False,
            }
        use_cases[registered_name(dto, bus.name)] = entry
    return dict(sorted(use_cases.items()))


def _fields_of(entity: type) -> dict[str, dict[str, str | None]]:
    """The fields an aggregate declares — its own and those of the application's mixins it
    inherits, the framework's aside —, each with its type, the first sentence of the
    docstring written under it and, for a mixin's, the mixin that declares it.

        {"total": {"type": "Decimal", "purpose": "What the customer owes, taxes included."}}
    """
    if not is_dataclass(entity):
        return {}
    framework = {
        one.name
        for base in entity.__mro__
        if base.__module__.startswith("sincpro_framework") and is_dataclass(base)
        for one in fields(base)
    }
    documented: dict[str, str] = {}
    declared: dict[str, str] = {}
    for base in reversed(entity.__mro__):
        if base is object or base.__module__.startswith("sincpro_framework"):
            continue
        tree = _class_tree(base)
        body = tree.body if isinstance(tree, ast.ClassDef) else []
        for at, statement in enumerate(body):
            if not (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
            ):
                continue
            name = statement.target.id
            declared[name] = base.__name__  # a redeclaration takes the field over
            documented.pop(name, None)
            after = body[at + 1] if at + 1 < len(body) else None
            if (
                isinstance(after, ast.Expr)
                and isinstance(after.value, ast.Constant)
                and isinstance(after.value.value, str)
            ):
                documented[name] = _first_sentence(inspect.cleandoc(after.value.value))
    told: dict[str, dict[str, str | None]] = {}
    for one in fields(entity):
        if one.name in framework or one.name.startswith("_"):
            continue
        told[one.name] = {"type": _type_name(one.type), "purpose": documented.get(one.name)}
        if declared.get(one.name, entity.__name__) != entity.__name__:
            told[one.name]["declared_in"] = declared[one.name]
    return told


def _hooked(
    bus: UseFramework, found: dict[str, type], composition: "_Composition"
) -> dict[str, set[str]]:
    """Each aggregate's hooks in force, by aggregate name — a hook runs on every record that is
    an instance of what it is registered on (`HookChain.fire`), so one registered on a base
    class, or on `object`, is told on each known aggregate it covers. A model bound to a
    repository through Active Record writes through that repository's chain alone, so only its
    hooks are told on it. A class a hook names directly, that no other aggregate or hook target
    descends from, joins `found` as an aggregate — whatever the order hooks registered in; a
    hook on a mixin that is no entity (`Audited`) brings the entities that inherit it, those of
    another context aside.

        @hooks.on(Invoice)  ->  {"Invoice": {"StampsTotal"}}
        @hooks.on(object)   ->  {"Invoice": {"Audit"}, "Payment": {"Audit"}}
    """
    placed: list[tuple[str, type, IRepository]] = []
    for dependency in bus.dynamic_dep_registry.values():
        hooks = dependency.hooks if isinstance(dependency, IRepository) else None
        if hooks is None:
            continue
        for hook in hooks.in_force():
            placed += [
                (hook.__name__, target, dependency) for target in hooks.entities_of(hook)
            ]
    targets = {target for _, target, _ in placed}
    known = list(found.values())
    for target in sorted(targets, key=_dotted):
        if target is object:
            continue
        if not issubclass(target, Entity):
            inheriting = [one for one in _every_subclass(target) if issubclass(one, Entity)]
            for one in inheriting:
                leaf = not any(
                    other is not one and issubclass(other, one) for other in inheriting
                )
                if leaf and composition.models.get(one, bus.name) == bus.name:
                    found.setdefault(one.__name__, one)
            continue
        covers_another = any(
            one is not target and issubclass(one, target) for one in (*known, *targets)
        )
        if not covers_another:
            found.setdefault(target.__name__, target)
    hooked: dict[str, set[str]] = {}
    for hook, target, repository in placed:
        for name, entity in found.items():
            bound = getattr(entity, "_bound_repository", None)
            if issubclass(entity, target) and (bound is None or bound is repository):
                hooked.setdefault(name, set()).add(hook)
    return hooked


def _rule_home(
    entity: type, access: AccessControl[Any] | None, composition: "_Composition"
) -> str | None:
    """The one context the rules a guard declares on `entity` are told in, however many buses
    share that guard: the context bound to the entity — else the first whose use cases tag it —
    when that context is guarded by it; else the first context it guards.

        rule on Payment, guard shared by billing and payments, Payment bound to payments
            ->  "payments"
    """
    guarded = [one.name for one in composition.buses if AccessControl.of(one) is access]
    owner = composition.models.get(entity)
    candidates = [owner] if owner is not None else sorted(composition.tagged.get(entity, ()))
    sharing = [name for name in candidates if name in guarded]
    return sharing[0] if sharing else (guarded[0] if guarded else None)


def _rules(
    entity: type,
    record_rules: Mapping[type, Any],
    field_rules: Mapping[type, Any],
    composition: "_Composition",
) -> dict[str, Any]:
    """The record rules (`name`, `granted_by`, the `within` Commands by identity) and the field
    rules (`read`, `change` per field) a guard declares on `entity`."""
    rules = field_rules.get(entity, ())
    return {
        "record_rules": [
            {
                "name": rule.name or None,
                "granted_by": None if rule.granted_by is None else str(rule.granted_by),
                "within": sorted(
                    {
                        identity
                        for one in rule.within
                        for identity in composition.identities.get(one, [_dotted(one)])
                    }
                ),
                "declared_at": _declared(rule.declared_at),
            }
            for rule in record_rules.get(entity, ())
        ],
        "field_rules": {
            one: {
                "read": [str(rule.read[one]) for rule in rules if one in rule.read],
                "change": [str(rule.write[one]) for rule in rules if one in rule.write],
                "declared_at": sorted(
                    {
                        at
                        for rule in rules
                        if one in rule.read or one in rule.write
                        for at in [_declared(rule.declared_at)]
                        if at is not None
                    }
                ),
            }
            for one in sorted({n for rule in rules for n in (*rule.read, *rule.write)})
        },
    }


def _entities(
    bus: UseFramework,
    use_cases: Mapping[str, Mapping[str, Any]],
    composition: _Composition,
    access: AccessControl[Any] | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, type]]:
    """Every aggregate of `bus`: the models bound to its repositories, the entities its use
    cases are tagged with, those its hooks run on and those its rules name — each with its
    fields, its Active Record binding, its hooks, its record and field rules and the events its
    source records —, and each class by name. A rule on another context's entity — one guard
    shared by every bus — is that context's, and is told there alone."""
    found: dict[str, type] = {
        model.__name__: model
        for model, owner in composition.models.items()
        if owner == bus.name
    }
    tagged: dict[str, list[str]] = {}
    for identity, entry in use_cases.items():
        for name in entry.get("entities", ()):
            tagged.setdefault(name, []).append(identity)
    for dto, handler in bus.handlers().items():
        for entity in [*entities_of(handler, dto), *_framework_writes(handler, dto)]:
            found.setdefault(entity.__name__, entity)
    record_rules = access.record_rules if access is not None else {}
    field_rules = access.field_rules if access is not None else {}
    ruled_here = {
        entity
        for entity in {*record_rules, *field_rules}
        if _rule_home(entity, access, composition) == bus.name
    }
    for entity in sorted(ruled_here, key=_dotted):
        found.setdefault(entity.__name__, entity)
    hooked = _hooked(bus, found, composition)
    entities: dict[str, dict[str, Any]] = {}
    own: dict[str, type] = {}
    for name, entity in sorted(found.items()):
        owner = composition.models.get(entity, bus.name)
        if owner != bus.name:
            entities[name] = {
                "foreign": True,
                "context": owner,
                "use_cases": sorted(tagged.get(name, ())),
                **(
                    _rules(entity, record_rules, field_rules, composition)
                    if entity in ruled_here
                    else {}
                ),
            }
            continue
        own[name] = entity
        facts = composition.facts_of(entity)
        entities[name] = {
            "purpose": facts.purpose,
            "location": facts.location,
            "module": entity.__module__,
            "event_log": issubclass(entity, DomainEvent),
            "mixins": [
                base.__name__
                for base in entity.__mro__[1:]
                if base is not object
                and not base.__module__.startswith("sincpro_framework")
                and base not in composition.models
                and not issubclass(base, ActiveRecordMixin)  # the binding, not the domain
            ],
            "fields": _fields_of(entity),
            "active_record": entity in composition.models,
            "hooks": sorted(hooked.get(name, ())),
            "use_cases": sorted(tagged.get(name, ())),
            "records": [event.name for event in composition.emits_of(entity, use_cases)],
            **(
                _rules(entity, record_rules, field_rules, composition)
                if entity in ruled_here
                else {"record_rules": [], "field_rules": {}}
            ),
        }
    return entities, own


def _events(
    bus: UseFramework, classes: Mapping[str, type], composition: _Composition
) -> dict[str, dict[str, Any]]:
    """The events this context records, by wire name: deliverable or not, the aggregates whose
    own methods record it (`recorded_by`), the use cases that record it on a record they hold
    (`recorded_in`: `invoice.record(InvoiceSent(…))`), and the use cases of the composition
    that handle it."""
    events: dict[str, dict[str, Any]] = {}

    def held(event: type[DomainEvent]) -> dict[str, Any]:
        return events.setdefault(
            event.name,
            {
                "class": _dotted(event),
                "purpose": composition.facts_of(event).purpose,
                "location": composition.facts_of(event).location,
                "deliverable": issubclass(event, DeliverableEventMixin),
                "recorded_by": [],
                "recorded_in": [],
                "handled_by": sorted(
                    composition.handled.get(event.name, ()),
                    key=lambda one: (one["context"], one["use_case"]),
                ),
            },
        )

    identities = [registered_name(dto, bus.name) for dto in bus.handlers()]
    for name, entity in classes.items():
        for event in composition.emits_of(entity, identities):
            held(event)["recorded_by"].append(name)
    for dto, handler in bus.handlers().items():
        identity = registered_name(dto, bus.name)
        emitted = composition.emitted.get(identity)
        for event in (
            emitted if emitted is not None else composition.facts_of(handler).records
        ):
            if identity not in held(event)["recorded_in"]:
                held(event)["recorded_in"].append(identity)
    for one in events.values():
        one["recorded_in"].sort()
    return dict(sorted(events.items()))


def _cycles(edges: Iterable[tuple[str, str]]) -> list[list[str]]:
    """The groups of contexts that reach one another through their calls — the strongly
    connected components of more than one context —, each sorted, ordered by name.

        _cycles([("a", "b"), ("b", "a"), ("b", "c")])    ->  [["a", "b"]]
        _cycles([("a", "b"), ("b", "c"), ("a", "c")])    ->  []

    Context: Tarjan's algorithm, one pass over the contexts and their edges — a layered
    composition costs the same whatever its depth, where enumerating every path would not.
    """
    graph: dict[str, set[str]] = {}
    for source, target in edges:
        if source != target:
            graph.setdefault(source, set()).add(target)
            graph.setdefault(target, set())
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    found: list[list[str]] = []

    def connect(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        for target in sorted(graph[node]):
            if target not in index:
                connect(target)
                low[node] = min(low[node], low[target])
            elif target in stack:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            group: list[str] = []
            while not group or group[-1] != node:
                group.append(stack.pop())
            if len(group) > 1:
                found.append(sorted(group))

    for node in sorted(graph):
        if node not in index:
            connect(node)
    return sorted(found)


def _listed(names: list[str]) -> str:
    """`a and b`, `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _generated(use_case: Mapping[str, Any]) -> bool:
    """Whether the framework generated this operation of an interaction (start, read, list,
    presence, heartbeat, history) — nobody wrote it, so nobody tags or guards it by hand."""
    return bool(use_case.get("operation", {}).get("generated"))


def _handlers(use_cases: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each handler class once, with what its written use cases say together — an interaction
    is read per operation, so it writes when any of them writes, hands a write to a Feature
    when any does, and reads what any reads.

        {"AdministerInvoice": {"kind": "interaction", "writes": 2, "delegates_to_feature": False,
                               "as_system": 0, "reads": ["active_record"]}}
    """
    handlers: dict[str, dict[str, Any]] = {}
    for use_case in use_cases:
        if _generated(use_case):
            continue
        one = handlers.setdefault(
            use_case["handler"],
            {
                "kind": use_case["kind"],
                "writes": 0,
                "delegates_to_feature": False,
                "as_system": 0,
                "reads": set(),
            },
        )
        one["writes"] += use_case["writes"]
        one["delegates_to_feature"] |= bool(use_case.get("delegates_to_feature"))
        one["as_system"] += use_case["as_system"]
        one["reads"] |= set(use_case["reads"])
    for one in handlers.values():
        one["reads"] = sorted(one["reads"])
    return dict(sorted(handlers.items()))


def _pattern(mechanisms: Counter[str]) -> dict[str, Any]:
    used = {name: count for name, count in sorted(mechanisms.items()) if count}
    return {"mechanisms": used, "effective": effective_patterns(used)}


def _patterns(contexts: Mapping[str, Mapping[str, Any]], integrations: list[dict]) -> dict:
    """Per design question, the mechanisms the composition answers it with and how many it
    really leans on (`effective_patterns`)."""
    kinds: Counter[str] = Counter()
    gates: Counter[str] = Counter()
    reads: Counter[str] = Counter()
    beyond: Counter[str] = Counter()
    materialized: Counter[str] = Counter()
    rules: Counter[str] = Counter()
    events: Counter[str] = Counter()
    for context in contexts.values():
        for handler in _handlers(context["use_cases"].values()).values():
            kinds[handler["kind"]] += 1
            if handler["kind"] == UseCaseKind.INTERACTION:
                delegated = handler["delegates_to_feature"]
                wrote = handler["writes"] > 0
                if delegated or wrote:
                    materialized[
                        (
                            "both"
                            if delegated and wrote
                            else "feature" if delegated else "operation"
                        )
                    ] += 1
            if handler["as_system"]:
                beyond["as_system"] += 1
            if handler["kind"] != UseCaseKind.RECORD_OPERATIONS and handler["reads"]:
                reads["+".join(handler["reads"])] += 1
        for use_case in context["use_cases"].values():
            if "access_kind" in use_case and not _generated(use_case):
                gates[use_case["access_kind"]] += 1
        for entity in context["entities"].values():
            if entity.get("foreign"):
                continue
            for rule in entity["record_rules"]:
                rules[
                    (
                        "within"
                        if rule["within"]
                        else "grant" if rule["granted_by"] else "every_caller"
                    )
                ] += 1
                if rule["within"]:
                    beyond["within"] += 1
            rules["field_rule"] += len(entity["field_rules"])
        for event in context["events"].values():
            events["deliverable" if event["deliverable"] else "recorded"] += 1
    return {
        "use_case_kinds": _pattern(kinds),
        "access": _pattern(gates),
        "reads": _pattern(reads),
        "data_rules": _pattern(rules),
        "reaching_past_the_caller": _pattern(beyond),
        "interaction_writes": _pattern(materialized),
        "events": _pattern(events),
        "integrations": _pattern(Counter(one["by"] for one in integrations)),
    }


def _complexity(
    contexts: Mapping[str, Mapping[str, Any]],
    integrations: list[dict],
    patterns: Mapping[str, Mapping[str, Any]],
    problems: list[str],
) -> dict[str, Any]:
    """How far the composition strays from one pattern per question, as numbers to compare
    between two versions of it: `dispersion = Σ (effective − 1)` over the questions a part
    answers at all — 0 when each question has one pattern —, for the whole and each context,
    the question that strays most, and how many problems the map found.

        {"use_case_kinds": 2.59, "access": 1.82, "events": 1.0}   ->  dispersion 2.41
    """

    def scored(by_question: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        effective = {
            question: one["effective"]
            for question, one in by_question.items()
            if one["effective"]
        }
        widest = max(
            sorted(effective), key=lambda question: effective[question], default=None
        )
        return {
            "dispersion": round(sum(value - 1 for value in effective.values()), 2),
            "widest": widest,
            "effective": dict(sorted(effective.items())),
        }

    by_context = {
        name: scored(
            _patterns({name: context}, [one for one in integrations if one["from"] == name])
        )
        for name, context in sorted(contexts.items())
    }
    return {**scored(patterns), "problems": len(problems), "by_context": by_context}


def _exposure_counts(contexts: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """How many written use cases a gateway serves and which none does — event handlers
    aside, which nobody calls —; `None` when the map was given no gateway."""
    served: list[str] = []
    internal: list[str] = []
    for context in contexts.values():
        for identity, use_case in context["use_cases"].items():
            if "exposed" not in use_case:
                return None
            if _generated(use_case) or use_case["kind"] == UseCaseKind.EVENT_HANDLER:
                continue
            (served if use_case["exposed"] else internal).append(identity)
    return {"served": len(served), "internal": sorted(internal)}


def _summary(
    contexts: Mapping[str, Mapping[str, Any]], integrations: list[dict]
) -> dict[str, Any]:
    """The map counted by category, for the whole composition: entities (Active Record, hooked,
    ruled), use cases by kind and by the entity they are tagged with, events with how many use
    cases handle each, the data rules and the Commands they are `within`, the access gates and
    the integrations — what a reader or an agent asks first.

        {"entities": {"total": 4, "active_record": 3, ...},
         "events": {"handlers": {"billing.invoice.v1.issued": 2}, "without_handler": [...]}}
    """
    entities: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    gates: Counter[str] = Counter()
    per_entity: dict[str, Counter[str]] = {}
    handlers: dict[str, int] = {}
    deliverable: set[str] = set()
    rules: Counter[str] = Counter()
    within: set[str] = set()
    untagged: list[str] = []
    generated = 0
    handler_kinds: dict[str, str] = {}
    for name, context in contexts.items():
        use_cases = context["use_cases"]
        for handler, one in _handlers(use_cases.values()).items():
            handler_kinds[handler] = one["kind"]
            rules["as_system"] += bool(one["as_system"])
        for identity, use_case in use_cases.items():
            if _generated(use_case):
                generated += 1
                continue
            kinds[use_case["kind"]] += 1
            if "access_kind" in use_case:
                gates[use_case["access_kind"]] += 1
            if not use_case["entities"]:
                untagged.append(identity)
        for entity_name, entity in context["entities"].items():
            if entity.get("foreign"):
                continue
            if entity.get("event_log"):
                entities["event_logs"] += 1
                continue
            entities["total"] += 1
            entities["active_record"] += bool(entity["active_record"])
            entities["with_hooks"] += bool(entity["hooks"])
            entities["with_record_rules"] += bool(entity["record_rules"])
            entities["with_field_rules"] += bool(entity["field_rules"])
            counted = per_entity.setdefault(f"{name}.{entity_name}", Counter())
            for identity in entity["use_cases"]:
                counted[use_cases[identity]["kind"]] += 1
            rules["record_rules"] += len(entity["record_rules"])
            rules["field_rules"] += len(entity["field_rules"])
            for rule in entity["record_rules"]:
                within.update(rule["within"])
        for wire, event in context["events"].items():
            handlers[wire] = len(event["handled_by"])
            if event["deliverable"]:
                deliverable.add(wire)
    return {
        "contexts": len(contexts),
        "entities": dict(sorted(entities.items())),
        "use_cases": {
            "total": sum(kinds.values()),
            "by_kind": dict(sorted(kinds.items())),
            "generated": generated,
            "handlers_by_kind": dict(sorted(Counter(handler_kinds.values()).items())),
            "untagged": len(untagged),
            "untagged_use_cases": sorted(untagged),
            "by_entity": {
                name: dict(sorted(counted.items()))
                for name, counted in sorted(per_entity.items())
            },
        },
        "access": dict(sorted(gates.items())),
        "exposure": _exposure_counts(contexts),
        "events": {
            "total": len(handlers),
            "deliverable": len(deliverable),
            "handlers": dict(sorted(handlers.items())),
            "without_handler": sorted(wire for wire, count in handlers.items() if not count),
        },
        "data_rules": {**dict(sorted(rules.items())), "within_commands": sorted(within)},
        "integrations": dict(sorted(Counter(one["by"] for one in integrations).items())),
    }


def _problems(
    contexts: Mapping[str, Mapping[str, Any]],
    integrations: list[dict],
    buses: tuple[UseFramework, ...],
) -> list[str]:
    """What the design declares that will hurt, one sentence each: the checks each guard and
    component already runs, and what only the whole map shows."""
    problems: list[str] = []
    guards: dict[int, AccessControl[Any]] = {}
    tenancies: dict[int, Tenancy] = {}
    for bus in buses:
        problems += interaction_problems(bus)
        guard = AccessControl.of(bus)
        if guard is not None:
            guards.setdefault(id(guard), guard)
        tenancy = Tenancy.of(bus)
        if tenancy is not None:
            tenancies.setdefault(id(tenancy), tenancy)
    for guard in guards.values():
        problems += guard.verify()
    for tenancy in tenancies.values():
        problems += tenancy.find_problems()
    for cycle in _cycles(
        (one["from"], one["to"]) for one in integrations if one["by"] != IntegrationKind.EVENT
    ):
        problems.append(
            f"the contexts {_listed(cycle)} call one another in a cycle: contexts form a "
            "layered graph, and in a cycle none of them can change or move alone"
        )
    for name, context in contexts.items():
        publishes = any(
            one.get("publishes_on_commit") for one in context["dependencies"].values()
        )
        for wire, event in context["events"].items():
            if event["deliverable"] and not publishes:
                problems.append(
                    f"{wire} is deliverable but no repository of {name} publishes on commit: "
                    "nobody hands it on"
                )
        for identity, use_case in context["use_cases"].items():
            if _generated(use_case):
                continue
            for model in use_case["models"]:
                if model["context"] != name:
                    problems.append(
                        f"{identity} reads {model['context']}'s {model['entity']} through "
                        "Active Record: another context's records, outside its bus"
                    )
    return sorted(dict.fromkeys(problems))


def composition_of(targets: Any) -> tuple[list[UseFramework], list[Gateway]]:
    """The buses and gateways `targets` names — a bus, a gateway, a registry (`.all()`), or
    any collection mixing them —, every bus a gateway was given included, each once, in order.

        composition_of([api, billing])   ->  ([billing, payments], [api])
    """
    buses: dict[int, UseFramework] = {}
    gateways: dict[int, Gateway] = {}
    waiting: list[Any] = [targets]
    while waiting:
        one = waiting.pop(0)
        if isinstance(one, UseFramework):
            buses.setdefault(id(one), one)
        elif isinstance(one, Gateway):
            gateways.setdefault(id(one), one)
            waiting[:0] = list(one.buses())
        elif callable(getattr(one, "all", None)):
            waiting[:0] = list(one.all())
        elif isinstance(one, Iterable) and not isinstance(one, (str, bytes, Mapping)):
            waiting[:0] = list(one)
        else:
            raise exceptions.ProgrammingError(
                f"{one!r} is no bus, gateway, registry or collection of them"
            )
    return list(buses.values()), list(gateways.values())


def _exposure(gateways: Iterable[Gateway]) -> dict[str, list[dict[str, Any]]]:
    """By Command identity, how a client outside reaches each use case: the gateway, and what
    its wire says (`addresses`: REST's method and path, another wire's name). A gateway that
    names no wire publishes no declared surface, and says nothing here."""
    exposed: dict[str, list[dict[str, Any]]] = {}
    for gateway in gateways:
        try:
            addresses = gateway.addresses()
        except exceptions.ProgrammingError:
            continue
        for identity, reached in addresses.items():
            exposed.setdefault(identity, []).append(
                {
                    "gateway": type(gateway).__name__,
                    **{
                        key: reached[key]
                        for key in ("method", "path", "name")
                        if key in reached
                    },
                }
            )
    return {
        identity: sorted(found, key=lambda one: json.dumps(one, sort_keys=True))
        for identity, found in exposed.items()
    }


def architecture_of(targets: Any) -> dict[str, Any]:
    """The architecture map of `targets` — one bus, every bus a process serves
    (`registry.all()`), or the gateways that serve them, which add how each use case is
    reached from outside.

        architecture_of(billing)                 one context
        architecture_of(registry.all())          the whole composition, and how it meets
        architecture_of(rest_gateway)            the same, with each use case's route

    1. The composition: every Active Record model and the context it is bound to, every event
       a use case handles and by whom, read once for every context.
    2. Each context: its use cases, its aggregates, the events they record and its
       dependencies; with the `AccessControl` and `Tenancy` that guard it, when any does.
    3. The integrations: a use case calling another context's bus, reading a model bound to
       another context, or another context handling an event this one records — each edge
       once, with the use cases that make it.
    4. The patterns: per design question, the mechanisms used and their effective number.
    5. The problems: the guards' and components' own checks, and what only the map shows.
    Final: the content, and its fingerprint as the version.
    """
    buses, gateways = composition_of(targets)
    chosen = tuple(sorted(buses, key=lambda bus: bus.name))
    exposed = _exposure(gateways)
    named = Counter(bus.name for bus in chosen)
    repeated = sorted(name for name, count in named.items() if count > 1)
    if repeated:
        raise exceptions.ProgrammingError(
            f"two buses are named {', '.join(repeated)}: a map names each bounded context "
            "once — pass one of them"
        )
    for bus in chosen:
        for dependency in bus.dynamic_dep_registry.values():
            if isinstance(dependency, IRepository) and dependency.hooks is not None:
                dependency.hooks.in_force()  # walks the hook package: what it imports counts
    handled: dict[str, list[dict[str, str]]] = {}
    identities: dict[type, list[str]] = {}
    tagged: dict[type, set[str]] = {}
    for bus in chosen:
        for dto, handler in bus.handlers().items():
            for entity in entities_of(handler, dto):
                tagged.setdefault(entity, set()).add(bus.name)
            identity = registered_name(dto, bus.name)
            identities.setdefault(dto, []).append(identity)
            identities.setdefault(handler, []).append(identity)
            if isinstance(dto, type) and issubclass(dto, DomainEvent):
                handled.setdefault(dto.name, []).append(
                    {"context": bus.name, "use_case": identity, "handler": _dotted(handler)}
                )
    composition = _Composition(
        chosen, _models_by_context(chosen), handled, identities, tagged
    )
    contexts: dict[str, dict[str, Any]] = {}
    for bus in chosen:
        access = AccessControl.of(bus)
        use_cases = _use_cases(bus, composition, access)
        if gateways:
            for identity, entry in use_cases.items():
                entry["exposed"] = exposed.get(identity, [])
        entities, classes = _entities(bus, use_cases, composition, access)
        tenancy = Tenancy.of(bus)
        contexts[bus.name] = {
            "use_cases": use_cases,
            "entities": entities,
            "events": _events(bus, classes, composition),
            "dependencies": _dependencies(bus),
            "guarded": access is not None,
            "tenancy": tenancy.describe().model_dump(mode="json") if tenancy else None,
        }
    integrations: dict[tuple[str, str, str], set[str]] = {}
    received: dict[tuple[str, str, str], set[str]] = {}
    for name, context in contexts.items():
        others = {
            dependency: one["context"]
            for dependency, one in context["dependencies"].items()
            if one["kind"] == DependencyKind.BOUNDED_CONTEXT
        }
        for identity, use_case in context["use_cases"].items():
            if _generated(use_case):
                continue
            for dependency in use_case["uses"]:
                if dependency in others:
                    key = (name, others[dependency], IntegrationKind.BUS)
                    integrations.setdefault(key, set()).add(identity)
            for call in use_case["calls"]:
                if call["context"] != name:
                    key = (name, call["context"], IntegrationKind.BUS)
                    received.setdefault(key, set()).add(call["command"])
            for model in use_case["models"]:
                if model["context"] != name:
                    key = (name, model["context"], IntegrationKind.ACTIVE_RECORD)
                    integrations.setdefault(key, set()).add(identity)
        for event in context["events"].values():
            for handler in event["handled_by"]:
                if handler["context"] != name:
                    key = (name, handler["context"], IntegrationKind.EVENT)
                    integrations.setdefault(key, set()).add(handler["use_case"])
    edges = [
        {
            "from": source,
            "to": target,
            "by": str(kind),
            "use_cases": sorted(identities),
            **(
                {"receives": sorted(received.get((source, target, kind), ()))}
                if kind == IntegrationKind.BUS
                else {}
            ),
        }
        for (source, target, kind), identities in sorted(integrations.items())
    ]
    content = {
        "contexts": contexts,
        "integrations": edges,
        "patterns": _patterns(contexts, edges),
        "problems": _problems(contexts, edges, chosen),
    }
    content["summary"] = _summary(contexts, edges)
    content["complexity"] = _complexity(
        contexts, edges, content["patterns"], content["problems"]
    )
    _classes_in.cache_clear()
    written = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return {"version": hashlib.sha256(written.encode()).hexdigest(), **content}


def export_architecture(targets: Any, path: str | Path) -> str:
    """Write the architecture map of `buses` to `path` as JSON — keys sorted, indented, ending in
    a newline, so the same code writes the same bytes and a diff shows only what changed — and
    answer its version.

        export_architecture(registry.all(), "docs/architecture.json")    ->  "4f0a…"
    """
    architecture = architecture_of(targets)
    Path(path).write_text(
        json.dumps(architecture, indent=2, sort_keys=True, ensure_ascii=False, default=str)
        + "\n",
        encoding="utf-8",
    )
    return architecture["version"]


ARCHITECTURE_REVIEW = """\
You review the architecture of an application built on sincpro_framework. The JSON below is its
architecture map, read off what the framework registered at runtime (not guessed from source):
`summary` counts each category, `contexts` holds every bounded context, `integrations` how they
meet, `patterns` how many mechanisms answer each design question, `complexity` how far each
part strays from one pattern per question, and `problems` what the framework already flags.
When `focus` names a context, `contexts` holds that one alone and `problems` what concern it;
`integrations` keeps every edge (bare where the context takes no part), and `summary`,
`patterns` and `complexity` describe the whole composition. A bus integration says the use
cases that call (`use_cases`) and the Commands the other context receives (`receives`).

Review it by category, citing the keys and names you rely on — and each class's `location`
(path:line) when you point at code —, and say nothing the map does not support. Each use case,
entity and event carries its `purpose` (its docstring's first line); one with `source_read`
false could not be read, so what its source would say is unknown, not absent:

1. Bounded contexts and integrations: the layering, cycles, which contexts call which and how
   (bus, Active Record read of another context's model, event). Are the dependencies the ones
   the domain implies?
2. Entities: which are Active Record, which carry hooks, which no use case is tagged with, and
   which use cases are tagged with none (`summary.use_cases.untagged`).
3. Use cases: features, app services, interactions, record operations and event handlers per
   entity (`summary.use_cases.by_entity`). Where one entity is served by several kinds, could
   one kind serve it?
4. Events: recorded by aggregates (`recorded_by`) or inside use cases (`recorded_in`),
   deliverable or not, handlers per event, events without a handler, deliverable events no
   repository publishes.
5. Access and data rules: requires / authenticated / open per Command, record rules (grant,
   every caller, `within` Commands), field rules, `as_system` reaches. Where one question is
   answered by many mechanisms, could a single one do?
6. Surface: when a gateway was mapped, the routes each use case is reached by (`exposed`) and
   the internal ones (`summary.exposure.internal`); the Command and response shapes
   (`command`, `response`) — fields that repeat across use cases, responses that say nothing.
7. Complexity: the contexts and questions with the highest dispersion, and what would lower it.

Finish with a short list of concrete changes, most valuable first, each naming the context and
the classes it touches.

Architecture map:
"""


def focused(architecture: Mapping[str, Any], context: str) -> dict[str, Any]:
    """The map seen from one context: that context alone in `contexts`, the problems that name
    it, every integration — whole where it takes part, the bare edge elsewhere, so cycles and
    layers still read — and `summary`, `patterns` and `complexity` the composition's, so the
    context is read against the whole.

        focused(architecture_of(registry.all()), "billing")["contexts"]  ->  {"billing": {…}}
    """
    if context not in architecture["contexts"]:
        raise exceptions.ProgrammingError(
            f"the map has no context {context!r}: it has "
            f"{', '.join(sorted(architecture['contexts']))}"
        )
    return {
        **architecture,
        "focus": context,
        "contexts": {context: architecture["contexts"][context]},
        "integrations": [
            (
                one
                if context in (one["from"], one["to"])
                else {"from": one["from"], "to": one["to"], "by": one["by"]}
            )
            for one in architecture["integrations"]
        ],
        "problems": [one for one in architecture["problems"] if context in one],
    }


ARCHITECTURE_VIEW_REVIEW = """\
You review the architecture of an application built on sincpro_framework. Below is its
architecture view, read off what the framework registered at runtime and off the source, never
run: first the whole composition, then each bounded context in priority order — 1. domain (each
entity, its fields with their docstrings, the events it emits, its row access and field access
rules, each with the `path:line` that declares it), 2. the use cases grouped under the entity
they serve (an interaction as one entry, each operation with its own permission), 3. events
(who emits them, who handles them, whether they are published outside the context),
4. integrations, 5. who may do what, 6. surface, 7. health (the problems the framework already
flags). Each page ends with the terms it uses.

Review in that same order, domain first: a design is judged by whether its entities say the
business before anything about mechanics.

1. Domain: is each entity's purpose and each field clear? Entities no use case serves; row or
   field access declared far from the context it guards.
2. Use cases per entity: several kinds serving one entity, a write two use cases repeat (an
   interaction writing itself what a Feature or another interaction also writes: put it in one
   Feature both call), use cases tagged with no entity, duplicate paths to the same change.
3. Events: which nobody handles, which should be published, which are only a log.
4. Integrations: are the dependencies the ones the domain implies; cycles; writes sent to
   another context.
5. Who may do what: permissions that disagree for one entity, use cases open to anyone, what
   runs as system (past row and field access).
6. Surface and 7. health: what stands out.

A docstring — the entity's, a field's, a use case's — states intent: read it before calling
something a flaw. Cite names and each `path:line` when you point at code, and say nothing the
view does not support; say what you would need to read to be sure. Finish with concrete
changes by priority, domain first, each naming the context and the classes it touches.

"""


def architecture_views(
    architecture: Mapping[str, Any], context: str | None = None
) -> dict[str, Any]:
    """The views of a map: the whole `composition`, and each of its `contexts` by name — or,
    with `context`, that one alone (an unknown one raises `ProgrammingError`).

        architecture_views(architecture_of(registry.all()))
            ->  {"composition": {"level": "composition", …},
                 "contexts": {"billing": {…}, "payments": {…}}}
    """
    names = list(architecture["contexts"]) if context is None else [context]
    return {
        "composition": architecture_view(architecture),
        "contexts": {name: architecture_view(architecture, name) for name in names},
    }


PAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
"""What a context's page may be named: one portable path segment."""

RESERVED_PAGE_NAMES = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")
"""Names Windows keeps for devices, whatever the extension: no file can carry them."""


def _page_names(contexts: Iterable[str]) -> dict[str, str]:
    """Each context's page name — its own name —, checked before anything is written: one
    portable path segment, never `index` (the composition's page), and no two equal on a
    filesystem that ignores case."""
    pages = {context: context for context in contexts}
    unfit = sorted(
        name
        for name in pages.values()
        if not PAGE_NAME.fullmatch(name) or RESERVED_PAGE_NAMES.fullmatch(name)
    )
    if unfit:
        raise exceptions.ProgrammingError(
            f"no page can be named {', '.join(map(repr, unfit))}: a context's page is one "
            "path segment of letters, digits, `_`, `.` and `-`, and no name Windows keeps "
            "for a device (`CON`, `NUL`, `COM1`…)"
        )
    folded = Counter(name.casefold() for name in [*pages.values(), "index"])
    clashing = sorted(name for name, count in folded.items() if count > 1)
    if clashing:
        raise exceptions.ProgrammingError(
            f"the pages {', '.join(clashing)} would share one file: `index` is the "
            "composition's, and two contexts' names must differ beyond their case"
        )
    return pages


def export_architecture_view(
    targets: Any, directory: str | Path, context: str | None = None
) -> str:
    """Write the architecture view of `targets` into `directory`: `index.md` and `index.json`
    for the whole composition, `<context>.md` and `<context>.json` for each context — or for
    `context` alone — and answer the map's version. What a person opens and what an agent reads
    come from the same structure; every page name is checked before the first is written.

        export_architecture_view(registry.all(), "docs/architecture")    ->  "4f0a…"
    """
    architecture = architecture_of(targets)
    views = architecture_views(architecture, context)
    pages = {
        "index": views["composition"],
        **{
            page: views["contexts"][name]
            for name, page in _page_names(views["contexts"]).items()
        },
    }
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    for page, view in pages.items():
        (folder / f"{page}.md").write_text(architecture_markdown(view), encoding="utf-8")
        (folder / f"{page}.json").write_text(
            json.dumps(view, indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8",
        )
    return architecture["version"]


def architecture_review(targets: Any, context: str | None = None, full: bool = False) -> str:
    """A prompt for an agent to review the architecture of `targets`, followed by what it
    reviews: the view by priority (`architecture_view`) as Markdown — the composition, then
    each context, or `context` alone —; with `full`, the whole map as compact JSON instead
    (`focused` on `context` when given), for a review that needs every shape and route.

        architecture_review(registry.all())                   the composition and every context
        architecture_review(registry.all(), "billing")        the composition and billing
        architecture_review(registry.all(), full=True)        the whole map

    `python -m sincpro_framework.entrypoints architecture --review app.main:buses | claude -p`.
    """
    architecture = architecture_of(targets)
    if not full:
        views = architecture_views(architecture, context)
        pages = [views["composition"], *views["contexts"].values()]
        return ARCHITECTURE_VIEW_REVIEW + "\n\n".join(
            architecture_markdown(view) for view in pages
        )
    if context is not None:
        architecture = focused(architecture, context)
    return ARCHITECTURE_REVIEW + json.dumps(
        architecture, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )
