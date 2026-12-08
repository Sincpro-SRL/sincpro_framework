"""What `@bus.interaction` reads off a class: its state, its steps, the DTOs it did not write.

Run once per class. A later registration of the same class — a `fresh()` bus — reuses the
DTOs, so a client generated from either bus names the same operations.
"""

import inspect
from dataclasses import dataclass
from typing import Any, Callable, get_args, get_origin, get_type_hints

from pydantic import create_model

from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions.command import (
    HeartbeatCall,
    InteractionCommand,
    InteractionQuery,
)
from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly

# Every class `@bus.interaction` prepared. The metamodel lists a context's sessions from here.
_CLASSES: list[type] = []

_SPECIAL = {
    "start": "start",
    "read": "read",
    "heartbeat": "heartbeat",
    "presence": "presence",
}


@dataclass(frozen=True)
class Step:
    """One method the bus can call, and the answer model the contract publishes for it."""

    name: str
    kind: str
    dto: type
    function: Callable[..., Any] | None
    answer: type


def _title(name: str) -> str:
    """`validate` → `Validate`."""
    return f"{name[:1].upper()}{name[1:]}"


def _is_interaction(origin: Any) -> bool:
    """Whether `origin` is the `Interaction` base. Compared by where it lives, so this module
    does not import it."""
    return (
        isinstance(origin, type)
        and origin.__module__ == "sincpro_framework.interactions.interaction"
        and origin.__name__ == "Interaction"
    )


def _state_of(cls: type) -> type:
    """The state type in `Interaction[PurchaseState]`. Missing it, the class stores nothing
    the client can read.

    The origin is named, not imported: this module is what `Interaction` imports, so importing
    it back would be a cycle.
    """
    for base in getattr(cls, "__orig_bases__", ()):
        origin = get_origin(base)
        if not _is_interaction(origin):
            continue
        args = get_args(base)
        if args and isinstance(args[0], type) and issubclass(args[0], DataTransferObject):
            return args[0]
    raise ProgrammingError(
        f"{cls.__name__} declares no state: class {cls.__name__}(Interaction[PurchaseState])"
    )


def _hints(cls: type, name: str, function: Callable[..., Any]) -> dict[str, Any]:
    """The method's annotations. A name that does not resolve is the developer's, said here."""
    try:
        return get_type_hints(function)
    except Exception as error:
        raise ProgrammingError(
            f"{cls.__name__}.{name} has no readable DTO: {error}"
        ) from None


def _reads(hints: dict[str, Any]) -> bool:
    """A method whose DTO is a `ReadOnly` does not store."""
    dto = hints.get("dto")
    return isinstance(dto, type) and issubclass(dto, ReadOnly)


def _dto_of(cls: type, name: str, hints: dict[str, Any], kind: str) -> type:
    """The method's DTO. A write extends `InteractionCommand`, so the call carries the id and
    the version it read. A read extends `ReadOnly`."""
    dto = hints.get("dto")
    if not isinstance(dto, type) or not issubclass(dto, DataTransferObject):
        raise ProgrammingError(
            f"{cls.__name__}.{name} takes one DTO, as in "
            f"def {name}(self, dto: {name[:1].upper()}{name[1:]}): ..."
        )
    if kind in {"read", "presence"}:
        if not issubclass(dto, ReadOnly):
            raise ProgrammingError(
                f"{cls.__name__}.{name} takes {dto.__name__}, which is not a ReadOnly: "
                "a read must not be published as a write"
            )
        return dto
    if kind == "heartbeat" and not issubclass(dto, HeartbeatCall):
        raise ProgrammingError(
            f"{cls.__name__}.{name} takes {dto.__name__}, which does not extend "
            "HeartbeatCall: a heartbeat names the client and a short says"
        )
    if not issubclass(dto, InteractionCommand):
        raise ProgrammingError(
            f"{cls.__name__}.{name} takes {dto.__name__}, which does not extend "
            "InteractionCommand: the call carries the session id and the version it read"
        )
    return dto


def _builtin_dto(cls: type, name: str) -> type:
    """The DTO of a step the class left to the base. Its name is the class plus the step, so
    two sessions on one bus do not publish the same operation."""
    base = InteractionQuery if name in {"read", "presence"} else InteractionCommand
    if name == "heartbeat":
        base = HeartbeatCall
    return create_model(
        f"{cls.__name__}{_title(name)}",
        __base__=base,
        __module__=cls.__module__,
    )


def _steps(cls: type) -> list[tuple[str, str, Callable[..., Any] | None, type]]:
    """The class's own methods, then `start`, `read`, `heartbeat` and `presence` when the
    class did not write them."""
    found: list[tuple[str, str, Callable[..., Any] | None, type]] = []
    declared: set[str] = set()
    for name, value in cls.__dict__.items():
        if name.startswith("_") or name in {"execute", "save", "continue_with", "sweep"}:
            continue
        if not inspect.isfunction(value):
            continue
        hints = _hints(cls, name, value)
        kind = _SPECIAL.get(name, "read" if _reads(hints) else "write")
        found.append((name, kind, value, _dto_of(cls, name, hints, kind)))
        declared.add(name)
    for name, kind in _SPECIAL.items():
        if name in declared:
            continue
        found.append((name, kind, None, _builtin_dto(cls, name)))
    return found


def _result_of(function: Callable[..., Any] | None) -> Any:
    """What the method says it returns. The base steps return nothing of their own."""
    if function is None:
        return None
    try:
        hints = get_type_hints(function)
    except Exception as error:
        raise ProgrammingError(
            f"{function.__qualname__} has no readable return: {error}"
        ) from None
    return hints.get("return")


def _answer_model(cls: type, name: str, result: Any, state: type) -> type:
    """The envelope the client receives: the method's result, and the state after the call."""
    result_type = Any if result is None or result is type(None) else result
    return create_model(
        f"{cls.__name__}{_title(name)}Answer",
        __base__=DataTransferObject,
        __module__=cls.__module__,
        id=(str, ...),
        version=(int, ...),
        state=(state, ...),
        result=(result_type | None, None),
    )


def classes_of(context: str) -> list[type]:
    """The interaction classes registered on `context`."""
    return [cls for cls in _CLASSES if getattr(cls, "_interaction_context", None) == context]


def prepare(cls: type) -> type:
    """Fill `cls` with the steps the bus will register. The second call leaves it as it is."""
    if getattr(cls, "_interaction_ready", False):
        return cls
    state = _state_of(cls)
    if getattr(cls, "transitions", None) is not None and "status" not in state.model_fields:
        raise ProgrammingError(
            f"{cls.__name__} declares transitions and {state.__name__} has no status"
        )
    steps: dict[type, Step] = {}
    answers: dict[type, type] = {}
    for name, kind, function, dto in _steps(cls):
        if dto in steps:
            raise ProgrammingError(
                f"{cls.__name__}.{name} and {steps[dto].name} take {dto.__name__}: "
                "the bus answers a DTO with one method"
            )
        result = _result_of(function)
        answer = _answer_model(cls, name, result, state)
        dto._interaction = cls.__name__  # type: ignore[attr-defined]
        dto._member = name  # type: ignore[attr-defined]
        dto._interaction_class = cls  # type: ignore[attr-defined]
        if function is None:
            setattr(cls, _title(name), dto)
        steps[dto] = Step(name, kind, dto, function, answer)
        answers[dto] = answer
    cls._interaction_state = state  # type: ignore[attr-defined]
    cls._interaction_by_dto = steps  # type: ignore[attr-defined]
    cls._interaction_answers = answers  # type: ignore[attr-defined]
    cls._interaction_ready = True  # type: ignore[attr-defined]
    _CLASSES.append(cls)
    return cls
