"""What the source of a use case or an entity says that no registry knows: the dependencies it reads,
the models it reads and writes, the messages it sends and the events it records.

    class_facts(IssueInvoice)
        ->  SourceFacts(attributes={"payments", "repository"},
                        model_calls={("Invoice", "fetch_all")},
                        writes_through={"repository": 1},
                        calls={"payments": {"QueryPaidAmount"}}, …)
    method_facts(PaymentInteraction, "confirm")     ->  the same, of that operation alone
    method_emits(Installment, "mark_paid")          ->  (InstallmentPaid,)

Context: parsed, never run. A value's class is what the source and the annotations say of it
(`_type_of`); a name no one resolves is left as text, for whoever knows the models to resolve.
"""

import ast
import inspect
import sys
import threading
import types
import typing
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.entity.entity_collection import EntityCollection
from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.introspection.class_source import (
    class_tree,
    dispatched,
    held_by_self,
    location_of,
    methods_of,
    module_names,
    purpose_of,
    reached_from,
)
from sincpro_framework.sincpro_abstractions import DataTransferObject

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


def _class_called(node: ast.expr) -> str | None:
    """`Model` of `Model(…)`, `Model.get(…)` or `Model.fetch_all()` — the class a value is made
    from; `None` for anything else."""
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            return node.func.id
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            return node.func.value.id
    return None


def _called_name(called: ast.expr) -> str | None:
    """`as_system` of `as_system(…)`, `security.as_system(…)` or `self.x.as_system(…)`."""
    if isinstance(called, ast.Name):
        return called.id
    if isinstance(called, ast.Attribute):
        return called.attr
    return None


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


def return_class(
    definer: type, method: ast.FunctionDef | ast.AsyncFunctionDef
) -> str | type | None:
    """The class a helper is annotated to return, resolved in the module of the class that
    defines it — a subclass's override answers its own module's class —; the bare name when
    that module does not hold it."""
    name = _annotated_class(method.returns)
    found = module_names([definer]).get(name) if name is not None else None
    return found if isinstance(found, type) else name


def _made_from(made: ast.expr, returns: Mapping[str, str | type | None]) -> str | type | None:
    """The class a local is made from: `Model(…)`, `Model.get(…)`, a read that names the class
    (`repository.get(Model, …)`), or a method of the class annotated to return it."""
    if isinstance(made, ast.Call) and isinstance(made.func, ast.Attribute):
        if made.func.attr in REPOSITORY_READS and made.args:
            first = made.args[0]
            if isinstance(first, ast.Name) and first.id[:1].isupper():
                return first.id
        helper = held_by_self(made.func)
        if helper is not None:
            return returns.get(helper)
    return _class_called(made)


def hints_of(owner: Any) -> dict[str, Any]:
    """The resolved annotations of a class — its bases' too — or of a function or a method,
    each on its own: one name the module only imports for a type checker leaves the others
    resolved; `{}` for anything else."""
    function = getattr(owner, "__func__", owner)
    fields_of_model = {
        name: one.annotation
        for name, one in (getattr(function, "model_fields", None) or {}).items()
    }  # a generic model's fields, each as its subclass resolved it (`message: PaymentMessage`)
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


def element_of(annotation: Any) -> type | None:
    """The class an annotation holds, a collection's element when it is one: `Installment`,
    `Installment | None`, `list[Installment]`, `tuple[Installment, ...]` and
    `EntityCollection[Installment]` → `Installment`; `EntityKey[Installment]`, `str`, `None` →
    `None`."""
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType, typing.Annotated):
        found = [
            element_of(one) for one in typing.get_args(annotation) if one is not type(None)
        ]
        return next((one for one in found if one is not None), None)
    if origin is not None:
        arguments = typing.get_args(annotation)
        iterable = isinstance(origin, type) and issubclass(origin, Iterable)
        if (iterable or origin is EntityCollection) and arguments:
            return element_of(arguments[0])
        return None
    if isinstance(annotation, type) and annotation.__module__ != "builtins":
        return annotation
    return None


def _returned(owner: type, member: str) -> type | None:
    """The class `owner.member(…)` answers, as its return annotation says."""
    found = inspect.getattr_static(owner, member, None)
    answer = hints_of(found).get("return") if found is not None else None
    return owner if answer is typing.Self else element_of(answer)


def _type_of(
    expression: ast.expr | None, known: Mapping[str, type], names: Mapping[str, Any]
) -> type | None:
    """The class a value holds — or holds many of —, as far as the source and the annotations
    say, never running anything:

        Invoice(…), Invoice.get(…), repository.get(Invoice, …)    ->  Invoice
        payment.invoices      (invoices: EntityCollection[Invoice])  ->  Invoice
        selection.pending()   (-> tuple[Invoice, ...])               ->  Invoice
        invoices.filtered(…), invoices[0], [one for one in invoices]  ->  Invoice
        A if ok else B                                            ->  A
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
        if held_by_self(expression) is not None and "self" not in known:
            return known.get(f"self.{expression.attr}")
        holder = _type_of(expression.value, known, names)
        return (
            element_of(hints_of(holder).get(expression.attr)) if holder is not None else None
        )
    if not isinstance(expression, ast.Call):
        return None
    called = expression.func
    if isinstance(called, ast.Name):
        named = names.get(called.id)
        if isinstance(named, type):
            return named
        return element_of(hints_of(named).get("return")) if callable(named) else None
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
    `pending, skipped = selection.read()` with `-> tuple[EntityCollection[Installment], int]`
    gives `[Installment, None]`; `[]` when nothing says."""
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
    answer = hints_of(method).get("return") if method is not None else None
    arguments = typing.get_args(answer) if typing.get_origin(answer) is tuple else ()
    if not arguments or Ellipsis in arguments:
        return []
    return [element_of(one) for one in arguments]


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


def declared_events(entity: type) -> list[type[DomainEvent]]:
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


def _projects(cls: type) -> bool:
    """Whether a class is the project's own — neither the framework's nor a library's."""
    module = cls.__module__.split(".")[0]
    return module not in {"sincpro_framework", "builtins", "typing", "pydantic"} and (
        module not in sys.stdlib_module_names
    )


@dataclass
class SourceFacts:
    """What a class's own source says that no registry knows; unknown (`readable=False`) when the
    source cannot be read (a class built at runtime, a module without a file)."""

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
    `invoice = Invoice(…)`, `repository.save(payment.installments)`) — a name resolved later
    against the models, or the class itself when the annotations said it."""
    read_models: set[type] = field(default_factory=set)
    """The entities read without naming them: through a relation (`payment.installments`) or a
    helper of another class whose annotation answers them (`selection.pending() ->
    tuple[Installment]`)."""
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
    written_with: set[tuple[str | type, str]] = field(default_factory=set)
    """Each thing written with the way it is written — `(Invoice, "save")`,
    `("receipt", "remove")` —: which event an entity that tracks its changes records for it."""
    as_system: int = 0
    """Calls to `as_system(…)`."""
    records: list[type[DomainEvent]] = field(default_factory=list)
    """The domain events built inside a `record(…)` call, resolved in the class's module."""
    emits_through: list[type[DomainEvent]] = field(default_factory=list)
    """The domain events the entity methods it calls record (`installment.mark_paid(…)`)."""
    recorded_on: dict[type, list[type[DomainEvent]]] = field(default_factory=dict)
    """The events recorded on an entity the scope holds (`cobro.record(QrCambiado(…))`), by
    that entity — its own too, though its class never says so."""
    readable: bool = True
    """Whether the source could be read: `False` means the facts are unknown, not empty."""
    location: str | None = None
    """`path:line` of the class, relative to the working directory when under it."""
    purpose: str | None = None
    """The first line of its docstring."""
    read_from: tuple[type, ...] = ()
    """The classes whose source was read — the one that defines the member first, then each
    that defines a helper it reaches: their modules are where the names it uses resolve."""


class ScopeReader:
    """One method — or the body of a class that has none — read into the facts of its class.

        ScopeReader(facts, method, returns, module_names([owner]), function, self_type).read()

    Context: its locals and the unit-of-work aliases it opens are its own, so another method's
    `record` or `repository` never stands for it.
    """

    def __init__(
        self,
        facts: SourceFacts,
        scope: ast.AST,
        returns: Mapping[str, str | type | None],
        names: Mapping[str, Any],
        function: Any = None,
        self_type: type | None = None,
        state: type | None = None,
    ) -> None:
        """`facts` is what the scope is added to; `returns`, the class each method of its class
        is annotated to answer; `names`, the globals its source sees; `function`, the method
        itself, whose annotations say what its parameters hold; `self_type`, what `self` is when
        it is an entity; `state`, what `self.state` is in an interaction."""
        self.facts = facts
        self.returns = returns
        self.names = names
        self.nodes: list[ast.AST] = list(ast.walk(scope))
        self.events: dict[str, list[type]] = _event_aliases(scope, names)
        """Each local bound to an event class, with every class it may hold."""
        self.aliases: dict[str, str] = {}
        """Each unit of work it opens, by the `self.<name>` it is opened on."""
        self.made_from: dict[str, str | type] = {}
        """Each local, by the class it is made from (`Model(…)`, `Model.get(…)`)."""
        self.known: dict[str, type] = {}
        """Each local and parameter, by the class the annotations say it holds."""
        if self_type is not None:
            self.known["self"] = self_type
        if state is not None:
            self.known["self.state"] = state
        for name, hinted in hints_of(function).items():
            if name != "return" and (found := element_of(hinted)) is not None:
                self.known[name] = found

    def _holds(self, expression: ast.expr) -> type | None:
        """The class a value holds, as far as the source and the annotations say."""
        return _type_of(expression, self.known, self.names)

    def _class_named(self, node: ast.expr) -> type | None:
        """The class a bare name is in the module — `Invoice` of `Invoice.get(…)`."""
        named = self.names.get(node.id) if isinstance(node, ast.Name) else None
        return named if isinstance(named, type) else None

    def _dependency(self, receiver: ast.expr) -> str | None:
        """The `self.<name>` a receiver stands for: itself, or the unit of work opened on it."""
        if isinstance(receiver, ast.Name):
            return self.aliases.get(receiver.id)
        return held_by_self(receiver)

    def _bind(self, made: ast.expr, targets: list[ast.expr]) -> None:
        """What the locals of one assignment — or of a `for` — are made from, and what they hold.

        1. The class it is made from; a name no class of the module has is none
           (`pendientes.filtered(…)`).
        2. A tuple on the left: each local holds what that position of the answer does.
        Final: each local bound to both, whichever is known.
        """
        origin = _made_from(made, self.returns)
        if isinstance(origin, str) and not isinstance(self.names.get(origin), type):
            origin = None
        held = self._holds(made)
        for target in targets:
            if isinstance(target, ast.Tuple):
                for name, one in zip(target.elts, _unpacked(made, self.known, self.names)):
                    if isinstance(name, ast.Name) and one is not None:
                        self.known[name.id] = one
        if held is None and origin is not None:
            held = origin if isinstance(origin, type) else self.names[origin]
        for target in targets:
            if isinstance(target, ast.Name):
                if origin is not None:
                    self.made_from[target.id] = origin
                if held is not None:
                    self.known[target.id] = held

    def _open(self, block: ast.With) -> None:
        """The alias of each unit of work a `with` opens — `with self.repository.context() as
        repository`."""
        for item in block.items:
            opened, alias = item.context_expr, item.optional_vars
            if not (isinstance(opened, ast.Call) and isinstance(opened.func, ast.Attribute)):
                continue
            dependency = held_by_self(opened.func.value)
            if dependency is not None and isinstance(alias, ast.Name):
                self.aliases[alias.id] = dependency

    def _read_locals(self) -> None:
        """What every local is, read three times over: one may be made from another the walk
        meets later."""
        for _ in range(3):
            for node in self.nodes:
                if isinstance(node, ast.Assign):
                    self._bind(node.value, node.targets)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    self._bind(node.value, [node.target])
                elif isinstance(node, ast.For):
                    self._bind(node.iter, [node.target])
                elif isinstance(node, ast.With):
                    self._open(node)

    def _read_attribute(self, node: ast.Attribute) -> None:
        """A `self.<name>`, or an entity read through a relation of another
        (`payment.installments`)."""
        if held_by_self(node) is not None:
            self.facts.attributes.add(node.attr)
            return
        holder = self._holds(node.value)
        if holder is None or not issubclass(holder, Entity):
            return
        related = element_of(hints_of(holder).get(node.attr))
        if related is not None and issubclass(related, Entity):
            self.facts.read_models.add(related)

    def _read_write(self, node: ast.Call, called: ast.Attribute) -> None:
        """A `save`, `remove` or `archive`: through a dependency, with the class of each record
        handed to it, or on a record — by the class it was made from."""
        dependency = self._dependency(called.value)
        if dependency is None:
            if isinstance(called.value, ast.Name):
                name = called.value.id
                written = self.made_from.get(name) or self.known.get(name) or name
                self.facts.writes_on[written] += 1
                self.facts.written_with.add((written, called.attr))
            return
        self.facts.writes_through[dependency] += 1
        given = node.args[:1] or [one.value for one in node.keywords if one.arg == "record"]
        for argument in given:
            several = isinstance(argument, (ast.List, ast.Tuple, ast.Set))
            for one in argument.elts if several else [argument]:
                saved = _saved_as(one, self.made_from, self.returns, self.known, self.names)
                if saved is not None:
                    self.facts.saved_through.add(saved)
                    self.facts.written_with.add((saved, called.attr))

    def _read_method(self, called: ast.Attribute, receiver: type) -> None:
        """A method of one of the project's classes: the events it records, and the entity it
        answers — but one asked of the class itself (`Model.build(…)`), which answers a record it
        makes, or one Active Record reads."""
        for event in method_emits(receiver, called.attr):
            if event not in self.facts.emits_through:
                self.facts.emits_through.append(event)
        if (
            held_by_self(called.value) is not None
            or self._class_named(called.value) is not None
        ):
            return
        answered = _returned(receiver, called.attr)
        if answered is not None and issubclass(answered, Entity):
            self.facts.read_models.add(answered)

    def _read_bus_handed(self, node: ast.Call, called: ast.Attribute) -> None:
        """A Command handed the bus it runs on — `CommandList(…).pages(self.members)`."""
        built = _class_called(called.value)
        command = self.names.get(built) if built is not None else None
        if (
            built is None
            or not isinstance(command, type)
            or not issubclass(command, DataTransferObject)
        ):
            return
        for argument in [*node.args, *(one.value for one in node.keywords)]:
            bounded_context = held_by_self(argument)
            if bounded_context is not None:
                self.facts.calls.setdefault(bounded_context, set()).add(built)

    def _read_member_call(self, node: ast.Call, called: ast.Attribute) -> None:
        """A call on something — `<receiver>.<member>(…)`: a write, a method of the project's, a
        read through a model or a dependency, or a Command handed a bus."""
        if called.attr in WRITES:
            self._read_write(node, called)
        else:
            receiver = self._holds(called.value) or self._class_named(called.value)
            if receiver is not None and _projects(receiver):
                self._read_method(called, receiver)
            if isinstance(called.value, ast.Name):
                self.facts.model_calls.add((called.value.id, called.attr))
        if called.attr in REPOSITORY_READS:
            dependency = self._dependency(called.value)
            if dependency is not None:
                self.facts.read_through.add(dependency)
        self._read_bus_handed(node, called)

    def _read_message(self, node: ast.Call) -> None:
        """A message sent through a dependency — `self.payments(…)`, `self.payments.execute(…)`:
        built in the call, or whatever Command the annotations say it is."""
        called = node.func
        through = held_by_self(called)
        if through is None and isinstance(called, ast.Attribute) and called.attr == "execute":
            through = held_by_self(called.value)
        if through is None or not node.args:
            return
        message = node.args[0]
        if isinstance(message, ast.Call) and isinstance(message.func, ast.Name):
            self.facts.calls.setdefault(through, set()).add(message.func.id)
            return
        held = self._holds(message)
        if held is not None and issubclass(held, DataTransferObject):
            self.facts.calls.setdefault(through, set()).add(held)

    def _read_record(self, node: ast.Call) -> None:
        """The events a `record(…)` is given — by name, or by a local bound to one
        (`event = Paid if ok else Refused`) — and the entity they are recorded on."""
        called = node.func
        holder = self._holds(called.value) if isinstance(called, ast.Attribute) else None
        for argument in node.args:
            if not (isinstance(argument, ast.Call) and isinstance(argument.func, ast.Name)):
                continue
            named = self._class_named(argument.func)
            bound = self.events.get(argument.func.id, [])
            for event in [*([named] if named is not None else []), *bound]:
                if not issubclass(event, DomainEvent):
                    continue
                if event not in self.facts.records:
                    self.facts.records.append(event)
                if holder is not None and issubclass(holder, Entity):
                    recorded = self.facts.recorded_on.setdefault(holder, [])
                    if event not in recorded:
                        recorded.append(event)

    def read(self) -> None:
        """Add to the facts what the scope says.

        1. What each local is: the class it is made from by name, and the class the annotations
           say it holds — of the method's parameters, of a relation, of a helper's return.
        2. Each `self.<name>`, each relation read; each write, with what it saves; each read
           through a repository, a model or a helper.
        3. Each message sent, each `as_system(…)` and each event recorded — its own, or an entity
           method's it calls.
        Final: the facts added to the ones it was given.
        """
        self._read_locals()
        for node in self.nodes:
            if isinstance(node, ast.Attribute):
                self._read_attribute(node)
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute):
                self._read_member_call(node, node.func)
            self._read_message(node)
            name = _called_name(node.func)
            if name == "as_system":
                self.facts.as_system += 1
            elif name == "record":
                self._read_record(node)


_FOLLOWED: dict[tuple[type, str], tuple[type[DomainEvent], ...]] = {}
"""The events each entity method was found to record, read once per process — only a whole
reading is stored, never one a cycle cut short."""

_FOLLOWING = threading.local()
"""The methods being read on this thread, outermost first: one met again is a cycle."""


def method_emits(entity: type, member: str) -> tuple[type[DomainEvent], ...]:
    """The events `entity.member(…)` records — itself, or through the methods it calls on
    itself (`self._release()`), on the entities it holds (`for one in self.installments:
    installment.mark_paid()`) and on the classes it builds (`Installment.for_month(…)`); none
    for a method of the framework or one without source. `entity` is any class of the project —
    an entity, or a domain object that makes them (`InstallmentPlan.installments()`).

        method_emits(Installment, "mark_paid")    ->  (InstallmentPaid,)
    """
    key = (entity, member)
    if key in _FOLLOWED:
        return _FOLLOWED[key]
    following: list[tuple[type, str]] = getattr(_FOLLOWING, "stack", None) or []
    if key in following:
        return ()  # a cycle: the outermost reading adds what this one would
    found = dispatched(entity, member)
    if found is None:
        return ()
    definer, _, method = found
    facts = SourceFacts()
    function = inspect.getattr_static(definer, member, None)
    _FOLLOWING.stack = [*following, key]
    try:
        ScopeReader(facts, method, {}, module_names([definer]), function, entity).read()
    finally:
        _FOLLOWING.stack = following
    emitted = tuple(dict.fromkeys([*facts.records, *facts.emits_through]))
    if not following:
        _FOLLOWED[key] = emitted
    return emitted


def class_facts(owner: type) -> SourceFacts:
    """The facts of `owner`'s own body — never of the classes it inherits.

    1. Its source, parsed; an unreadable one answers no facts.
    2. Each method on its own, with the class every helper of the class is annotated to answer
       (`def _payment(self, id) -> Payment`) — or the whole body of a class with no method.
    Final: the facts, events in the order they first appear.
    """
    purpose = purpose_of(owner)
    tree = class_tree(owner)
    if tree is None:
        return SourceFacts(readable=False, purpose=purpose, read_from=(owner,))
    own = methods_of(tree)
    facts = SourceFacts(location=location_of(owner), purpose=purpose, read_from=(owner,))
    returns = {name: return_class(owner, one) for name, one in own.items()}
    names = module_names([owner])
    self_type = owner if issubclass(owner, Entity) else None
    for name, method in own.items():
        function = inspect.getattr_static(owner, name, None)
        ScopeReader(facts, method, returns, names, function, self_type).read()
    if not own:
        ScopeReader(facts, tree, returns, names, None, self_type).read()
    return facts


def method_facts(owner: type, member: str) -> SourceFacts:
    """The facts of one method — read on the class that defines it, which may be a base — and of
    every method it calls on itself, at any depth (`self._payment(…)`): one operation of an
    interaction, not the whole class.

    1. The method as Python dispatches it; one its class's source does not define — the
       framework's own, or written by a decorator — answers no facts.
    2. Each method it reaches, with the class its own annotations say each helper answers.
    Final: the facts, events in the order they first appear.
    """
    definer = next((base for base in owner.__mro__ if member in vars(base)), owner)
    purpose = purpose_of(definer, member)
    start = dispatched(owner, member)
    if start is None or start[0] is not definer:
        return SourceFacts(readable=False, purpose=purpose, read_from=(definer,))
    reached = reached_from(owner, start)
    facts = SourceFacts(
        location=location_of(vars(definer)[member]),
        purpose=purpose,
        read_from=tuple(dict.fromkeys(one[0] for one in reached)),
    )
    returns = {
        name: return_class(found[0], found[2])
        for name in {one[1] for one in reached}
        if (found := dispatched(owner, name)) is not None
    }
    state = getattr(getattr(owner, "declaration", None), "state", None)
    for scope_class, name, method in reached:
        ScopeReader(
            facts,
            method,
            returns,
            module_names([scope_class]),
            inspect.getattr_static(scope_class, name, None),
            state=state if isinstance(state, type) else None,
        ).read()
    return facts
