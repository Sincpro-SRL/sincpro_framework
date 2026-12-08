"""Run one operation of an interaction: open it, or load it, check the call, run the method, and
store the state when it changed.

    start      a new id, the first state, stored once even when `start` changed nothing — or
               the interaction already open under the id the call names
    listing    the owner's open interactions
    operate    a write, a `release` or a read of an interaction that exists
    heartbeat  one client is here — stored apart, the version does not move
    presence   the clients still beating

The method itself runs through `perform`, which the class gives: it puts the call in play, so
`self.state` reads this call's state. `may_join` is the class's own hook, run the same way.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.context import ContextKey
from sincpro_framework.interactions.adapters.entries import InteractionEntries
from sincpro_framework.interactions.domain import exceptions
from sincpro_framework.interactions.domain.call import Call
from sincpro_framework.interactions.domain.calls import (
    ClientPresent,
    HeartbeatCall,
    InteractionCommand,
)
from sincpro_framework.interactions.domain.declaration import (
    Concurrency,
    InteractionDeclaration,
)
from sincpro_framework.interactions.domain.step import Step, StepKind
from sincpro_framework.sincpro_abstractions import DataTransferObject

SAYS_MAX = 80
"""`says` is a token — `picking`, `paying` —; a sentence belongs in the state."""


def store(
    declaration: InteractionDeclaration, entries: InteractionEntries, call: Call
) -> None:
    """Store the call's state over the version it loaded. Each store moves the deadline: past
    it, an open interaction is released by the sweep, and a released one is dropped."""
    released = call.released or call.step.kind is StepKind.RELEASE
    expires = declaration.expires
    expires_at = None if expires is None else datetime.now(UTC) + expires
    state = call.state.model_dump(mode="json")
    call.version = entries.save(
        call.interaction_id, state, expires_at, released, call.version
    )
    call.stored = state
    call.released = released


def _loaded(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    dto: DataTransferObject,
) -> Call:
    """The interaction `dto.id` names, for this owner. Another owner's id, and an expired one
    for anything but `release`, is not found."""
    interaction_id = getattr(dto, "id", None)
    if not interaction_id:
        raise exceptions.ClientError(f"id is the one {declaration.name}'s start answered")
    stored = entries.read(interaction_id)
    if stored is None or (
        stored.expired(datetime.now(UTC)) and step.kind is not StepKind.RELEASE
    ):
        raise exceptions.InteractionNotFound(
            f"{declaration.name} {interaction_id} is not here"
        )
    state = declaration.state.model_validate(stored.state)
    return Call(interaction_id, state, stored.version, step, stored.state, stored.released)


def _joined(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    dto: DataTransferObject,
    may_join: Callable[[Call], bool],
) -> Call:
    """The interaction loaded, and this caller let in by the class's `may_join`."""
    call = _loaded(declaration, entries, step, dto)
    if not may_join(call):
        raise exceptions.InteractionRefused(
            f"{declaration.name} {call.interaction_id} does not take this caller"
        )
    return call


def _checked(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    call: Call,
    dto: DataTransferObject,
) -> None:
    """A write the class's graph allows from this status, over the version the client read.

    1. A released interaction is over: it is read, and never written again.
    2. `transitions` gate a write only: a read, `release` and presence run from every status.
    3. Without a version: refused when the class is `VERSIONED`, the stored one when `LATEST`.
    Final: a version sent that is no longer the stored one loses with `EntryConflict`.
    """
    step = call.step
    if call.released and step.kind is StepKind.WRITE:
        raise exceptions.StepNotAllowed(
            f"{declaration.name} {call.interaction_id} was released: it is read, not written"
        )
    if declaration.transitions is not None and step.kind is StepKind.WRITE:
        status = getattr(call.state, "status")
        allowed = declaration.transitions.get(status, frozenset())
        if step.member not in allowed:
            raise exceptions.StepNotAllowed(
                f"{declaration.name} in {status!r} allows {sorted(allowed)}; "
                f"{step.member} is not one of them"
            )
    if not step.writes:
        return
    sent = dto.version if isinstance(dto, InteractionCommand) else None
    if sent is None and declaration.concurrency is Concurrency.VERSIONED:
        raise exceptions.ClientError(
            f"version is the one this client read of {declaration.name}: send it back"
        )
    if sent is not None and sent != call.version:
        raise exceptions.EntryConflict(entries.key(call.interaction_id), sent, call.version)


def start(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    dto: DataTransferObject,
    perform: Callable[[Call], Any],
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """A new interaction — or, when the call names its own id, the one already open under it.

    1. No id: a new one, and the class's own `start`, when it wrote one, fills the first state.
    2. An id open for this owner: joined — `may_join` asked, nothing run, its state answered.
       How several clients reach one process by a name they share (`dues-2026-12`).
    3. An id past its deadline: refused until the sweep gives it back.
    Final: an id not there yet: created under it, as in 1. Two clients that start it at once:
    the second loses with `EntryConflict`, and its next start joins.
    """
    requested = getattr(dto, "id", None)
    if requested:
        stored = entries.read(requested)
        if stored is not None and stored.expired(datetime.now(UTC)):
            raise exceptions.ClientError(
                f"{declaration.name} {requested} expired: start another id, or wait for the "
                "sweep to give it back"
            )
        if stored is not None:
            call = _joined(declaration, entries, step, dto, may_join)
            return step.answer.model_validate(
                {"id": call.interaction_id, "version": call.version, "state": call.state}
            )
    call = Call(requested or new_entity_id(), declaration.state(), 0, step, None)
    result = perform(call)
    if call.stored is None or call.changed:
        store(declaration, entries, call)
    return step.answer.model_validate(
        {
            "id": call.interaction_id,
            "version": call.version,
            "state": call.state,
            "result": result,
        }
    )


def operate(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    dto: DataTransferObject,
    perform: Callable[[Call], Any],
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """A method of an interaction that exists: checked, run, and stored when it is a write that
    changed the state — or the first `release`. A second `release` — a client and the sweep
    at once — answers the released state and runs nothing: what was held is given back once.
    """
    call = _joined(declaration, entries, step, dto, may_join)
    _checked(declaration, entries, call, dto)
    if call.released and step.kind is StepKind.RELEASE:
        return step.answer.model_validate(
            {"id": call.interaction_id, "version": call.version, "state": call.state}
        )
    releasing = step.kind is StepKind.RELEASE
    result = perform(call)
    if step.writes and (call.changed or releasing):
        store(declaration, entries, call)
    return step.answer.model_validate(
        {
            "id": call.interaction_id,
            "version": call.version,
            "state": call.state,
            "result": result,
        }
    )


def heartbeat(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    dto: HeartbeatCall,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """One client is here, saying `says`. The version does not move: a heartbeat never races a
    write."""
    call = _joined(declaration, entries, step, dto, may_join)
    if declaration.says is not None and dto.says not in declaration.says:
        raise exceptions.ClientError(
            f"{declaration.name} says one of {sorted(declaration.says)}, not {dto.says!r}"
        )
    if len(dto.says) > SAYS_MAX:
        raise exceptions.ClientError(f"says is a token of at most {SAYS_MAX} characters")
    present = ClientPresent(
        client_id=dto.client_id,
        user=str(entries.context.get(ContextKey.USER_ID) or ""),
        says=dto.says,
        at=datetime.now(UTC),
    )
    entries.heartbeat(call.interaction_id, present, declaration.presence_ttl)
    return step.answer.model_validate(
        {"id": call.interaction_id, "version": call.version, "state": call.state}
    )


def presence(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    dto: DataTransferObject,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """The clients that beat within `presence_ttl`, the longest here first."""
    call = _joined(declaration, entries, step, dto, may_join)
    present = entries.present(
        call.interaction_id, datetime.now(UTC), declaration.presence_ttl
    )
    return step.answer.model_validate(
        {
            "id": call.interaction_id,
            "version": call.version,
            "state": call.state,
            "result": present,
        }
    )


def listing(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: Step,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """The owner's open interactions — not expired, not released, `may_join` letting the
    caller in —, the most recently written first: each one an `OpenInteraction` of the
    class's listing."""
    now = datetime.now(UTC)
    items: list[dict[str, Any]] = []
    for interaction_id, stored in entries.stored():
        if stored.released or stored.expired(now):
            continue
        state = declaration.state.model_validate(stored.state)
        call = Call(interaction_id, state, stored.version, step, stored.state)
        if may_join(call):
            items.append(
                {
                    "id": interaction_id,
                    "version": stored.version,
                    "state": state,
                    "expires_at": stored.expires_at,
                }
            )
    return step.answer.model_validate({"items": items})
