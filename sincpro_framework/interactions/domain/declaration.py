"""What an `Interaction` class declares, read once when the class is written.

    class BuyTicket(Interaction[PurchaseState]):
        owned_by = Owner.BY_TENANT
        transitions = {"new": {"validate"}, "quoted": {"hold"}}

        def validate(self, dto: ValidatePurchase) -> Quote: ...

    ->  InteractionDeclaration(name="BuyTicket", state=PurchaseState, steps={
            ValidatePurchase: Step("validate", WRITE, …, answer=BuyTicketValidateAnswer),
            BuyTicketStart:   Step("start", START, …),        generated: the class did not write it
            BuyTicketRead:    Step("read", READ, …), …})

Context: every mistake a class can make is said here, as a `ProgrammingError` naming the class,
when Python reads it — not on the first call of a client.
"""

import inspect
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any, get_args, get_origin, get_type_hints

from sincpro_framework.interactions.domain import exceptions
from sincpro_framework.interactions.domain.calls import (
    ClientPresent,
    HeartbeatCall,
    InteractionAnswer,
    InteractionCommand,
    InteractionListing,
    InteractionQuery,
)
from sincpro_framework.interactions.domain.step import Step, StepKind
from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly

RESERVED = {
    "start": StepKind.START,
    "release": StepKind.RELEASE,
    "read": StepKind.READ,
    "heartbeat": StepKind.HEARTBEAT,
    "presence": StepKind.PRESENCE,
}
"""The method names whose kind is their name. Every other method is a write, or a read when
its DTO is an `InteractionQuery`."""

GENERATED = {
    StepKind.START: (InteractionCommand, None),
    StepKind.READ: (InteractionQuery, None),
    StepKind.HEARTBEAT: (HeartbeatCall, None),
    StepKind.PRESENCE: (InteractionQuery, list[ClientPresent]),
    StepKind.LIST: (ReadOnly, None),
}
"""What the base answers when the class did not write the method: the DTO it extends and the
result it answers. `list` names no interaction: its DTO is a bare read, and it answers an
`InteractionListing`. A class that writes a method called `list` has that operation instead."""

TAKES = {
    StepKind.START: InteractionCommand,
    StepKind.WRITE: InteractionCommand,
    StepKind.RELEASE: InteractionCommand,
    StepKind.READ: InteractionQuery,
    StepKind.HEARTBEAT: HeartbeatCall,
    StepKind.PRESENCE: InteractionQuery,
}
"""The DTO base each kind takes: what names the interaction, and the version a write read."""


class Concurrency(StrEnum):
    """What a write does with the version the client read."""

    VERSIONED = "versioned"
    """A write sends the version it read and is refused without it. Two clients that read the
    same version: the second loses. The default."""
    LATEST = "latest"
    """A write may leave the version out and applies to the state stored now. A write between
    that read and its save still loses: nothing is overwritten unseen."""


class Sweep(StrEnum):
    """Whose expired interactions a sweep gives back."""

    EVERY_OWNER = "every_owner"
    """Every owner that started one: what a cron wants, run with no user in play. Each
    `release` runs as its owner. The default."""
    OWNER_IN_PLAY = "owner_in_play"
    """Only the owner the context in play names: a cron per tenant, or a user's own clean-up."""


@dataclass(frozen=True)
class InteractionDeclaration:
    """One class's state, operations and settings, as its body declared them."""

    name: str
    state: type[DataTransferObject]
    steps: Mapping[type, Step]
    owned_by: tuple[str, ...]
    concurrency: Concurrency
    transitions: Mapping[str, frozenset[str]] | None
    expires: timedelta | None
    presence_ttl: timedelta
    says: frozenset[str] | None

    def step_of(self, dto: DataTransferObject) -> Step:
        """The operation `dto` runs. The bus routes only these DTOs here."""
        step = self.steps.get(type(dto))
        if step is None:
            raise exceptions.ProgrammingError(
                f"{self.name} does not answer {type(dto).__name__}"
            )
        return step

    def step_named(self, member: str) -> Step | None:
        """The operation the class calls `member`, written or generated."""
        return next((step for step in self.steps.values() if step.member == member), None)


def _state_of(cls: type, base: type) -> type[DataTransferObject] | None:
    """The state in `Interaction[PurchaseState]`, from the class or one of its bases. None for
    a base still generic (`Interaction[StateT]`): it declares no operations of its own."""
    for klass in cls.__mro__:
        for parameterized in klass.__dict__.get("__orig_bases__", ()):
            origin = get_origin(parameterized)
            if not (isinstance(origin, type) and issubclass(origin, base)):
                continue
            state = next(iter(get_args(parameterized)), None)
            if isinstance(state, type) and issubclass(state, DataTransferObject):
                return state
    return None


def _methods(cls: type, base: type) -> dict[str, Callable[..., Any]]:
    """The public methods of the class and of its bases below `base`, a subclass's own last:
    what the class added, not what every interaction has (`execute`, `save`, …)."""
    found: dict[str, Callable[..., Any]] = {}
    for klass in reversed(cls.__mro__):
        if not issubclass(klass, base) or klass is base:
            continue
        for name, value in klass.__dict__.items():
            if name.startswith("_") or hasattr(base, name) or not inspect.isfunction(value):
                continue
            found[name] = value
    return found


def _written(
    cls: type, member: str, method: Callable[..., Any]
) -> tuple[StepKind, type, Any]:
    """The kind, the DTO and the result of a method the class wrote.

    1. Its annotations resolve, and it takes one DTO after `self`.
    2. The kind is its name when reserved; else a read for an `InteractionQuery`, a write
       otherwise.
    3. The DTO extends what its kind takes (`TAKES`).
    Final: the result is what it says it returns: none for `-> None`, anything when it says
    nothing.
    """
    try:
        hints = get_type_hints(method)
    except Exception as error:
        raise exceptions.ProgrammingError(
            f"{cls.__name__}.{member} has annotations that do not resolve: {error}"
        ) from None
    parameters = list(inspect.signature(method).parameters)[1:]
    dto = hints.get(parameters[0]) if len(parameters) == 1 else None
    if not (isinstance(dto, type) and issubclass(dto, DataTransferObject)):
        raise exceptions.ProgrammingError(
            f"{cls.__name__}.{member} takes one DTO: def {member}(self, dto: ...)"
        )
    kind = RESERVED.get(member) or (
        StepKind.READ if issubclass(dto, ReadOnly) else StepKind.WRITE
    )
    if not issubclass(dto, TAKES[kind]):
        raise exceptions.ProgrammingError(
            f"{cls.__name__}.{member} is a {kind} and takes {dto.__name__}, which does not "
            f"extend {TAKES[kind].__name__}"
        )
    result = hints.get("return", Any)
    return kind, dto, None if result is type(None) else result


def _subclass(name: str, base: type, cls: type, doc: str) -> type:
    """A model of the class's own, named after it, so two interactions on one bus never publish
    the same operation or the same answer."""
    return types.new_class(
        name,
        (base,),
        exec_body=lambda body: body.update({"__module__": cls.__module__, "__doc__": doc}),
    )


def _steps(cls: type, base: type, state: type) -> dict[type, Step]:
    """Every operation: the methods the class wrote, then the ones the base answers for it."""
    steps: dict[type, Step] = {}
    planned: list[tuple[str, StepKind, type, Any, Callable[..., Any] | None]] = [
        (member, *_written(cls, member, method), method)
        for member, method in _methods(cls, base).items()
    ]
    written = {member for member, *_ in planned}
    for kind, (dto_base, result) in GENERATED.items():
        member = str(kind)
        if member not in written:
            dto = _subclass(
                f"{cls.__name__}{member.title()}",
                dto_base,
                cls,
                f"{cls.__name__}'s {member}.",
            )
            planned.append((member, kind, dto, result, None))
    for member, kind, dto, result, method in planned:
        if dto in steps:
            raise exceptions.ProgrammingError(
                f"{cls.__name__}.{member} and {steps[dto].member} take {dto.__name__}: one DTO "
                "runs one method"
            )
        listing = kind is StepKind.LIST and method is None
        answer = _subclass(
            f"{cls.__name__}{member[:1].upper()}{member[1:]}Answer",
            InteractionListing[state] if listing else InteractionAnswer[state, result],
            cls,
            f"What {cls.__name__}.{member} answers.",
        )
        steps[dto] = Step(member, kind, dto, method, answer)
    return steps


def _transitions(
    cls: type, state: type, steps: Mapping[type, Step]
) -> Mapping[str, frozenset[str]] | None:
    """The graph the class declared, checked: its state has a `status`, and every name it lists
    is one of its operations."""
    declared = getattr(cls, "transitions", None)
    if declared is None:
        return None
    if "status" not in state.model_fields:
        raise exceptions.ProgrammingError(
            f"{cls.__name__} declares transitions and {state.__name__} has no status"
        )
    members = {step.member for step in steps.values()}
    unknown = sorted({name for allowed in declared.values() for name in allowed} - members)
    if unknown:
        raise exceptions.ProgrammingError(
            f"{cls.__name__}.transitions names {unknown}, which are not its operations"
        )
    return {status: frozenset(allowed) for status, allowed in declared.items()}


def declaration_of(cls: type, base: type) -> InteractionDeclaration | None:
    """What `cls` declares as an interaction. None for a base that names no state yet."""
    state = _state_of(cls, base)
    if state is None:
        return None
    steps = _steps(cls, base, state)
    says = getattr(cls, "says", None)
    return InteractionDeclaration(
        cls.__name__,
        state,
        steps,
        tuple(getattr(cls, "owned_by")),
        Concurrency(getattr(cls, "concurrency")),
        _transitions(cls, state, steps),
        getattr(cls, "expires", None),
        getattr(cls, "presence_ttl"),
        None if says is None else frozenset(says),
    )
