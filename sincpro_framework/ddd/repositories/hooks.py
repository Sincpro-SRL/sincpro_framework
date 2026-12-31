"""Hooks: what a project hangs around the reads and writes of its own aggregates.

    billing_hooks = Hooks()                                      # services/hooks/__init__.py

    @billing_hooks.on(Invoice)                                   # services/hooks/invoices.py
    class InvoiceMustBalance(BillingHook):
        def before_save(self, invoice: Invoice) -> None: ...

    billing_hooks.inject(billing)                                # the composition root
    repository = Repository(database, billing_hooks)

Context: three pieces, one form. A `Hook` is a class — its moments are the methods it
implements, `self.<name>` a dependency of the bus, `self.context` the request in play. `Hooks`
is the collection a bounded context fills with `on(...)`, and where each hook is placed among
the rest. `HookChain` is what one repository runs: the collection compiled at its first use, in order, with
one instance of each hook. The why, the guarantees and the research: `docs/core/persistence/hooks.md`.
"""

import importlib
import inspect
import pkgutil
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, Any, Generic, cast

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.common.ordering import (
    DEFAULT_SEQUENCE,
    Ordered,
    Placement,
    ordered,
)
from sincpro_framework.context import ContextLevel, context_scopes
from sincpro_framework.ddd import exceptions
from sincpro_framework.sincpro_abstractions import ContextT
from sincpro_framework.sincpro_logger import logger

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext

MOMENTS = (
    "after_read",
    "before_save",
    "after_save",
    "before_create",
    "after_create",
    "before_update",
    "after_update",
    "before_remove",
    "after_remove",
    "before_archive",
    "after_archive",
    "after_search",
)
"""Every method a hook may implement. Symmetric: whatever a store does, a before and an after;
each is handed one aggregate, but `after_search`, handed the page once."""

type HookGate = Callable[["Hooks", type["Hook"], str, Any], bool]
"""Asked before a hook's moment runs, with the collection running it, the hook, the moment and
the record (the page, for `after_search`): `False` skips the moment, raising refuses it — what
`AccessControl.on(hooks)` registers."""


class _Gates:
    """The gates of a collection, and of those it was copied or combined from — read live, so a
    gate given to the original after a copy was made holds on the copy too; one gate reached
    along two paths runs once."""

    __slots__ = ("own", "inherited")

    def __init__(self, inherited: "Sequence[_Gates]" = ()) -> None:
        """`inherited` are the gates of the collections this one was copied or combined from —
        held, not copied, so what they gain later still counts here."""
        self.own: list[HookGate] = []
        self.inherited = tuple(inherited)

    def all(self) -> tuple[HookGate, ...]:
        """Every gate in force, each once, own first.

            own [audit] · inherited ([access], [access, audit])   ->  (audit, access)

        1. This collection's own gates, then each inherited source's, read now — recursively.
        2. Final: a gate already found is skipped, so one reached along two paths runs once.
        """
        found: list[HookGate] = []
        for gate in (*self.own, *(one for source in self.inherited for one in source.all())):
            if gate not in found:
                found.append(gate)
        return tuple(found)


type Entities = type | Sequence[type]
"""The aggregate a hook is for, or several — `Invoice` or `[Invoice, CreditNote]`."""


class Hook(Generic[ContextT]):
    """One concern around an aggregate: its moments are the methods it implements.

        class BillingHook(Hook[BillingContext], DependencyContextType):   # framework.py, once
            ...

        @billing_hooks.on(Invoice)
        class InvoiceMustBalance(BillingHook):
            def before_save(self, invoice: Invoice) -> None:
                if not self.billing.allows(invoice.total):          # a dependency of the bus
                    raise ProgrammingError(f"refused for {self.context['user_id']}")

    Typed the way a Feature is: the dependencies by inheriting the context's
    `DependencyContextType`, the request's context by `Hook[ContextT]`.

    Context: everything a Feature of that bounded context has — `self.<name>` is any dependency
    registered on it (another repository, a client), `self.context` the request in play,
    `self.bounded_context` the bounded context itself — resolved against the one the collection
    was given, when it is read, so the wiring order does not matter. One instance serves every
    moment and every request of its repository, like a Feature: state lives in locals, never in
    `self`.
    """

    _hooks: "Hooks | None" = None

    def _given(self) -> "BoundedContext | None":
        """The bounded context of the collection that built this instance, `None` before it had
        one. Read through `object.__getattribute__` so a missing `_hooks` never falls into
        `__getattr__`, which would look it up as a dependency."""
        hooks = object.__getattribute__(self, "_hooks")
        return hooks.bounded_context if hooks is not None else None

    def _refuse_not_given(self, name: str) -> exceptions.DependencyNotRegistered:
        """The error for a hook reading `name` before its collection was given a bounded context —
        naming the line that is missing from the composition root."""
        return exceptions.DependencyNotRegistered(
            f"{type(self).__name__}.{name}: its collection was never given a bounded context — "
            "`hooks.inject(bounded_context)` in the composition root"
        )

    @property
    def context(self) -> ContextT:
        """The request in play, read-only — `{}` outside one — typed as `Hook[ContextT]` says."""
        bounded_context = self._given()
        return cast(
            ContextT, bounded_context.current_context() if bounded_context is not None else {}
        )

    @property
    def bounded_context(self) -> "BoundedContext":
        """The one the collection was given, to execute a Command or a Query from a hook as an
        ApplicationService does.

            asked = QueryCreditOf(customer_id=invoice.customer_id)
            credit = self.bounded_context(asked, ResponseCredit)

        Context: it runs inside the write, in its transaction. A write back through the
        repository that fired this hook is refused, as any write from a hook through it is — it
        would fire the hook again, forever.
        """
        bounded_context = self._given()
        if bounded_context is None:
            raise self._refuse_not_given("bounded_context")
        return bounded_context

    def __getattr__(self, name: str) -> Any:
        """A name the instance does not have: a dependency of the bounded context.

        1. A descriptor the class declares (a property whose getter raised `AttributeError`)
           is asked again, so its own error comes out — not a wrong dependency lookup.
        2. None given to the collection: refused, saying where to give it.
        3. Final: the dependency registered under `name`.
        """
        declared = inspect.getattr_static(type(self), name, None)
        if declared is not None and hasattr(type(declared), "__get__"):
            return declared.__get__(self, type(self))
        bounded_context = self._given()
        if bounded_context is None:
            raise self._refuse_not_given(name)
        return getattr(bounded_context.deps, name)


def _implemented(hook: type[Hook]) -> tuple[str, ...]:
    """The moments a hook class implements, in the order of `MOMENTS`.

    class Checks(Hook):  def before_save(...)  ·  def after_read(...)
    _implemented(Checks)  ->  ("after_read", "before_save")
    """
    return tuple(moment for moment in MOMENTS if getattr(hook, moment, None) is not None)


INFER: Any = object()
"""The default for `Hooks(package=…)`: `Hooks()` walks the caller's module, `Hooks(None)`
walks nothing."""


def _calling_package() -> str | None:
    """The module that built the collection — a package's `__init__` is the package — or
    `None` for a script or a REPL. Context: the module, never the package around it; walking
    `myapp` from `myapp/wiring.py` imports far more than asked, and is a circular import."""
    frame = inspect.currentframe()
    caller = frame.f_back.f_back if frame is not None and frame.f_back is not None else None
    if caller is None:
        return None
    name = caller.f_globals.get("__name__")
    return None if not name or name == "__main__" else name


def _hooks(named: "type[Hook] | Sequence[type[Hook]]") -> tuple[type["Hook"], ...]:
    """`before=`/`after=` as a tuple: one hook class alone or a list of them.

    in      Checks              →  out  (Checks,)
    in      [Numbers, Totals]   →  out  (Numbers, Totals)
    """
    return (named,) if isinstance(named, type) else tuple(named)


class Hooks:
    """The hooks of a bounded context: registered with `on`, ordered, and handed to a
    repository whole.

        billing_hooks = Hooks()                          # walks this package on first read
        repository = Repository(database, billing_hooks)

    Context: an object somebody made and passed, never a registry the framework holds — two
    contexts have two collections. A hook in a module nobody imports never registers, which is
    why the collection walks its own package the first time a repository uses it.
    """

    __slots__ = (
        "_placements",
        "_entities",
        "_off",
        "_package",
        "_loaded",
        "_read",
        "_bounded_context",
        "_result",
        "_gates",
    )

    def __init__(self, package: "str | None" = INFER) -> None:
        """`package` is walked on first read — never here, where the modules it holds cannot
        import the collection yet. Left out, it is the calling module; `None` walks nothing.

            billing_hooks = Hooks()          # in myapp/billing/hooks/__init__.py
                ->  walks "myapp.billing.hooks" on first read
            Hooks("myapp.billing.hooks")     ->  walks that package on first read
            Hooks(None)                      ->  walks nothing — hooks register by import

        It starts empty, open to registrations, with no gate and no bus.
        """
        self._placements: list[Placement] = []
        self._entities: dict[type[Hook], tuple[type, ...]] = {}
        self._off: tuple[type[Hook], ...] = ()
        self._loaded = False
        self._read = False
        self._bounded_context: "BoundedContext | None" = None
        self._result: Ordered | None = None
        self._gates = _Gates()
        self._package = _calling_package() if package is INFER else package

    def _refuse_late(self, hook: type[Hook]) -> None:
        """Refuses a registration once a repository has read the collection: the chain was
        compiled without it, so it would silently never run."""
        if self._read:
            raise exceptions.ProgrammingError(
                f"{hook.__name__} registered late: this collection was already read by a "
                "repository, so it would never run — import its module before the repository "
                "first saves or reads"
            )

    def _checked(
        self, hook: type[Hook], replaces: type[Hook] | None, extends: type[Hook] | None
    ) -> type[Hook] | None:
        """What the hook takes the place of, once what it declares is checked.

        1. Refused what cannot work: `extends` on a class that is not a subclass — `super()`
           would fail at the first save — and a class that implements no moment.
        2. A warning for what works, only not as said: `replaces` and `extends` together (it
           extends), and `replaces` on a subclass, whose `super()` still runs the original.
        3. Final: the hook it takes the place of, or `None`.
        """
        if extends is not None and not issubclass(hook, extends):
            raise exceptions.ProgrammingError(
                f"{hook.__name__} extends {extends.__name__}, so it has to be a subclass of it "
                f"— super() is how it runs {extends.__name__}; to run beside it, "
                f"register it with after={extends.__name__}"
            )
        if not _implemented(hook):
            raise exceptions.ProgrammingError(
                f"{hook.__name__} implements none of {', '.join(MOMENTS)}, so it would never "
                "run"
            )
        if replaces is not None and extends is not None:
            logger.warning(
                f"{hook.__name__} both replaces and extends {replaces.__name__}: it extends it"
            )
            return extends
        if replaces is not None and issubclass(hook, replaces):
            logger.warning(
                f"{hook.__name__} replaces {replaces.__name__} and is a subclass of it, so "
                f"super() still runs it — that is extends={replaces.__name__}"
            )
        return replaces or extends

    def on[H: type[Hook]](
        self,
        entity: Entities,
        replaces: type[Hook] | None = None,
        extends: type[Hook] | None = None,
        before: type[Hook] | Sequence[type[Hook]] = (),
        after: type[Hook] | Sequence[type[Hook]] = (),
        sequence: int = DEFAULT_SEQUENCE,
    ) -> Callable[[H], H]:
        """Register the decorated class for `entity`, placed among the rest.

            @hooks.on(Invoice)                                  for invoices
            @hooks.on([Invoice, CreditNote])                    for each one listed
            @hooks.on(object)                                   for every record
            @hooks.on(Invoice, replaces=Checks)                 instead of Checks, in its place
            @hooks.on(Invoice, extends=Checks)                  a subclass: super() runs Checks
            @hooks.on(Invoice, after=Checks, sequence=5)        ordered among the rest
            @hooks.on(Invoice, before=[Numbers, Totals])        one hook or a list of them

        1. Refused when it is late, or when what it declares cannot work (see `_checked`).
        2. The aggregates it is for stored by the collection, never written onto the class.
        3. Final: placed — `replaces` and `extends` take the position of the one they name.
        """
        entities = tuple(entity) if isinstance(entity, Sequence) else (entity,)

        def register(hook: H) -> H:
            """The decorator itself: checks, records and places `hook`, then hands it back."""
            self._refuse_late(hook)
            takes_the_place_of = self._checked(hook, replaces, extends)
            self._entities[hook] = entities
            self._placements.append(
                Placement(hook, sequence, _hooks(before), _hooks(after), takes_the_place_of)
            )
            return hook

        return register

    def inject(self, bounded_context: "BoundedContext") -> "Hooks":
        """The bus the hooks read their dependencies and context from — asked when a hook
        reads a name, so it may be given before or after the repository is built."""
        self._bounded_context = bounded_context
        return self

    @property
    def bounded_context(self) -> "BoundedContext | None":
        """The bus given with `inject`, `None` until then — what the hooks resolve against."""
        return self._bounded_context

    def gate(self, gate: HookGate) -> "Hooks":
        """Ask `gate` before every moment of every hook of this collection runs — and of every
        copy or combination made of it, before or after — the way a component outside the
        persistence layer decides whether a hook runs, never the hook."""
        if gate not in self._gates.own:
            self._gates.own.append(gate)
        return self

    @property
    def gates(self) -> tuple[HookGate, ...]:
        """Every gate this collection asks — its own and those of what it was copied or
        combined from, each once."""
        return self._gates.all()

    def registered(self) -> tuple[type[Hook], ...]:
        """The hooks registered so far, in the order they were — read without walking the
        package nor closing the collection, for a check that must change nothing."""
        return tuple(one.item for one in self._placements)

    def entities_of(self, hook: type[Hook]) -> tuple[type, ...]:
        """The aggregates `hook` was registered for — stored here, never on the class, so one
        hook class can sit in two collections for different aggregates."""
        return self._entities[hook]

    def load(self, package: str) -> "Hooks":
        """Import every module under `package`, so the hooks in them register.

            billing_hooks = Hooks(None).load("myapp.services.hooks")
                ->  billing_hooks, every module under myapp.services.hooks imported
            Hooks(None).load("myapp.services.hooks.invoice")   # a module: only itself

        Context: it walks now, not on first read, and marks the collection loaded so the first
        read does not walk again; a package is walked recursively.
        """
        found = importlib.import_module(package)
        if hasattr(found, "__path__"):
            for module in pkgutil.walk_packages(found.__path__, f"{found.__name__}."):
                importlib.import_module(module.name)
        self._loaded = True
        return self

    def in_force(self) -> tuple[type[Hook], ...]:
        """The hooks that run, in the order they run — replaced and switched-off ones aside —
        for a description: its package walked first, as a first use would, so the hooks in
        modules nobody imported yet are counted, but the collection left open, so a hook
        registered afterwards is not refused as late."""
        if not self._loaded and self._package is not None:
            self.load(self._package)
        return tuple(ordered(self._placements, self._off).items)

    def _load_once(self) -> None:
        """The walk, at most once, then the collection closed to late registrations.

        1. Not walked yet: import every module of its package — the hooks in them register.
        2. Final: marked walked and read; from here a new registration is refused as late.

        Context: both marks come after the walk. Marked before it, the hooks the walk imports
        were refused as late — the very ones it walks for — and a module that fails to import
        left a half-filled collection marked done; now that failure comes back on every read.
        """
        if not self._loaded and self._package is not None:
            self.load(self._package)
        self._loaded = True
        self._read = True

    def _ordered(self) -> Ordered:
        """The order the hooks run in (see `sincpro_framework.common.ordering`), worked out once — the
        collection is closed by then — with what was asked and could not be done as said
        logged once, not refused.

            on(A) · on(B, sequence=5) · on(C, replaces=A)      →   [B, C]
        """
        self._load_once()
        if self._result is not None:
            return self._result
        result = ordered(self._placements, self._off)
        notes = list(result.notes)
        for replacement, chain in result.replaced.items():
            covered, replaced = set(self._entities[replacement]), set(
                self._entities[chain[-1]]
            )
            if covered != replaced:
                notes.append(
                    f"{qualified_name(replacement)} replaces {qualified_name(chain[-1])}, but it covers "
                    f"{', '.join(sorted(one.__name__ for one in covered))} and what it replaces "
                    f"covers {', '.join(sorted(one.__name__ for one in replaced))}"
                )
        for note in notes:
            logger.warning(note)
        self._result = result
        return result

    def __iter__(self) -> Iterator[type[Hook]]:
        """The hooks in the order they run; reading closes the collection (`_ordered`)."""
        yield from self._ordered().items

    def __len__(self) -> int:
        """How many hooks run — replaced and switched-off ones aside; closes the set."""
        return len(self._ordered().items)

    @property
    def replacements(self) -> dict[str, tuple[str, ...]]:
        """Each replacement or extension in force → what it took the place of, oldest first.

        {"billing.ChecksStrictly": ("billing.Checks",)}
        """
        return {
            qualified_name(item): tuple(qualified_name(one) for one in chain)
            for item, chain in self._ordered().replaced.items()
        }

    @property
    def switched_off(self) -> tuple[str, ...]:
        """The names of the hooks `without` took out — for a report of what does not run."""
        return tuple(qualified_name(item) for item in self._off)

    def _copy(self) -> "Hooks":
        """A new, unread collection with the same registrations, bus and switches.

        Context: what `without` and `combined_with` build on. Package `None`, because the
        original already walked its own; gates inherited, not copied, so a gate added to the
        original afterwards still holds here.
        """
        copied = Hooks(None)
        copied._placements = list(self._placements)
        copied._entities = dict(self._entities)
        copied._off = self._off
        copied._bounded_context = self._bounded_context
        copied._gates = _Gates((self._gates,))
        return copied

    def without(self, *hooks: type[Hook]) -> "Hooks":
        """A collection with everything this one has but `hooks`; this one stays whole.

        billing_hooks.without(Audits)       →   Hooks(Checks)      billing_hooks unchanged
        """
        self._load_once()
        copied = self._copy()
        copied._off = (*self._off, *hooks)
        return copied

    def combined_with(self, *others: "Hooks") -> "Hooks":
        """This collection with `others` after it: a project's hooks on a core's, which may
        replace, extend or run beside the core's without touching them.

            core_hooks.combined_with(client_hooks)    →   the core, with the client's changes
        """
        self._load_once()
        combined = self._copy()
        for other in others:
            other._load_once()
            combined._placements.extend(other._placements)
            combined._entities.update(other._entities)
            combined._off = (*combined._off, *other._off)
            combined._gates = _Gates((*combined._gates.inherited, other._gates))
            combined._bounded_context = (
                combined._bounded_context
                if combined._bounded_context is not None
                else other._bounded_context
            )
        return combined

    def __repr__(self) -> str:
        """The hooks registered, in registration order, without reading the collection.

        repr(billing_hooks)  ->  "Hooks(InvoiceMustBalance, Audits)"
        """
        names = ", ".join(one.item.__name__ for one in self._placements) or "empty"
        return f"Hooks({names})"


@dataclass(frozen=True)
class _Link:
    """One hook of a compiled chain with the aggregates it is for — what `fire` checks a
    record against with `isinstance`."""

    hook: type[Hook]
    entities: tuple[type, ...]


class HookChain:
    """The hooks one repository runs at each moment, in order, with one instance of each.

        chain = HookChain(billing_hooks)                nothing read yet
        chain.fire("before_save", invoice)              every hook for Invoice, in order
        chain.read(invoice)            →  invoice        or the record an after_read answered
        chain.searched(Invoice, page)  →  page           or the page an after_search answered

    Context: lazy, the way the bus is — nothing is read while the repository is built. The
    collection is read, and its package walked, the first time a moment fires, when every module
    of the bounded context has loaded; so a repository may be built anywhere — inside
    `register_dependencies()` or at the top of `dependencies.py` — and a hook module may import
    its base from wherever the project re-exports it. From that first read the collection refuses
    a hook registered late. An instance is built the first time one of its moments fires, so a
    hook that cannot be built does not take the repository down, and `self` is the same object
    in `before_save` and `after_save`. A unit of work and a narrowing are the same store seen
    differently, so they run the chain of the repository they came from. The repository closes
    each moment with its own hook, after the chain.
    """

    def __init__(self, hooks: Hooks | None) -> None:
        """Holds the collection and reads nothing — `None` is a repository with no hooks.

            HookChain(billing_hooks)   ->  compiled on the first `fire`, `read` or `searched`
            HookChain(None)            ->  every moment runs no hook

        Context: no order is worked out and no hook is built here, so a chain can be made
        before the modules that register its hooks are imported.
        """
        self._hooks = hooks
        self._by_moment: dict[str, tuple[_Link, ...]] | None = None
        self._compiling = Lock()
        self._instances: dict[type[Hook], Hook] = {}
        self._building = Lock()

    @property
    def hooks(self) -> Hooks | None:
        """The collection this chain runs — `None` for a repository with no hooks."""
        return self._hooks

    def _compiled(self) -> dict[str, tuple[_Link, ...]]:
        """For each moment, the hooks that implement it and the aggregates they are for — read
        from the collection on first use, once.

        1. The collection's hooks in the order they run (its package walked, if not yet).
        2. Final: grouped by moment. Checked again inside the lock: threads reaching the first
           fire together would otherwise each read the collection.
        """
        compiled = self._by_moment
        if compiled is not None:
            return compiled
        with self._compiling:
            if self._by_moment is None:
                hooks = self._hooks
                links = [_Link(one, hooks.entities_of(one)) for one in hooks] if hooks else []
                self._by_moment = {
                    moment: tuple(
                        one for one in links if getattr(one.hook, moment, None) is not None
                    )
                    for moment in MOMENTS
                }
            return self._by_moment

    def _instance(self, hook: type[Hook]) -> Hook:
        """The one instance of `hook`, built on first use. Context: checked again inside the
        lock — threads reaching a first fire together would otherwise each build one."""
        built = self._instances.get(hook)
        if built is not None:
            return built
        with self._building:
            built = self._instances.get(hook)
            if built is None:
                built = hook()
                built._hooks = self._hooks
                self._instances[hook] = built
            return built

    def _admits(self, hook: type[Hook], moment: str, subject: Any) -> bool:
        """Whether every gate of the collection lets this moment of `hook` run on `subject`;
        a gate that raises refuses the whole write, which is the gate's choice to make."""
        hooks = self._hooks
        return hooks is None or all(
            gate(hooks, hook, moment, subject) for gate in hooks.gates
        )

    def fire(self, moment: str, record: Any) -> None:
        """Every hook implementing `moment` whose aggregate `record` is, in order.

        fire("before_save", Invoice(total=-1))   →   ProgrammingError from InvoiceMustBalance
        """
        for link in self._compiled()[moment]:
            if isinstance(record, link.entities) and self._admits(link.hook, moment, record):
                with context_scopes.child(ContextLevel.HOOK, label=link.hook.__name__):
                    getattr(self._instance(link.hook), moment)(record)

    def read(self, record: Any) -> Any:
        """`after_read`, in order; a hook that answers a record puts it in place, `None`
        leaves the one it was handed.

            read(Invoice(approved=False))   →   Invoice(approved=True)    when a hook approves it

        Context: each hook runs in a node of its own (`ContextLevel.HOOK`), as in every other
        moment — what it writes stays its own — kept in this process: it runs once per row read,
        so it is never one write to the store per row.
        """
        for link in self._compiled()["after_read"]:
            if isinstance(record, link.entities) and self._admits(
                link.hook, "after_read", record
            ):
                with context_scopes.child(
                    ContextLevel.HOOK, label=link.hook.__name__, saved=False
                ):
                    answered = getattr(self._instance(link.hook), "after_read")(record)
                record = record if answered is None else answered
        return record

    def searched(self, model: type, page: Any) -> Any:
        """`after_search`, once for the page, for the hooks whose aggregate `model` is; a hook
        that answers a page puts it in place.

            searched(Invoice, page)   # a hook hiding voided invoices answers a filtered page
                ->  page.filtered(lambda invoice: not invoice.voided)
            searched(Partner, page)   ->  page, as it came — no hook is for Partner

        Context: matched by the model asked for, not by each record — the page is one answer,
        and a hook returning `None` leaves it as it is. Each hook runs in a node of its own
        (`ContextLevel.HOOK`), kept in this process, as in `read`.
        """
        for link in self._compiled()["after_search"]:
            if issubclass(model, link.entities) and self._admits(
                link.hook, "after_search", page
            ):
                with context_scopes.child(
                    ContextLevel.HOOK, label=link.hook.__name__, saved=False
                ):
                    answered = getattr(self._instance(link.hook), "after_search")(page)
                page = page if answered is None else answered
        return page
