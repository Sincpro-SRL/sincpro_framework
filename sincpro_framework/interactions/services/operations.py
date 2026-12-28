"""Run one operation of an interaction: open it, or load it, check the call, run the method, and store
the state when it changed.

    start      a new id, the first state, stored once even when `start` changed nothing — the
               interaction already open under the id the call names, or an expired one opened again
    listing    the owner's open interactions
    operate    a write, a `release` or a read of an interaction that exists
    heartbeat  one client is here — stored apart, the version does not move
    presence   the clients still beating

A write runs in the interaction's turn (`turn`): with `Turns.ONE_AT_A_TIME`, one write of an interaction at a
time on every replica. A write with a `call_id` it already ran answers what it answered then.

The method itself runs through `perform`, which the class gives: it puts the call in play, so
`self.state` reads this call's state. `may_join` is the class's own hook, run the same way.
"""

import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from pydantic import TypeAdapter

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.context import ContextKey
from sincpro_framework.interactions.adapters.entries import (
    InteractionEntries,
    StoredInteraction,
)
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
    OnExpired,
    Turns,
)
from sincpro_framework.interactions.domain.method import InteractionMethod, MethodKind
from sincpro_framework.sincpro_abstractions import DataTransferObject

if TYPE_CHECKING:
    from sincpro_framework.interactions.domain.events import InteractionChange

ACTIVITY_MAX = 80
"""`activity` is a token — `picking`, `paying` —; a sentence belongs in the state."""

ANSWERED_MAX = 100
"""How many `call_id`s an interaction remembers: the retries of the last calls, not its history."""

CHANGES_MAX = 50
"""How many writes back a `Concurrency.MERGE` write may have read: older, it loses."""

TURN_LEASE = timedelta(minutes=1)
"""How long a turn holds the interaction when its holder dies before giving it back."""


@contextmanager
def turn(
    declaration: InteractionDeclaration, entries: InteractionEntries, interaction_id: str
) -> Generator[None]:
    """The interaction's turn for one write: with `Turns.ONE_AT_A_TIME`, a lease on its entry, waited
    for up to `turn_timeout` — `InteractionBusy` past it —, given back when the write ends.

    A write that calls its own interaction again waits for itself and is refused once the timeout
    passes: what an interaction does next to itself is a timer (`schedule`), not a nested call.
    """
    if declaration.turns is Turns.CONCURRENT:
        yield
        return
    leases = entries.store.leases()
    name = f"interaction:{entries.key(interaction_id)}"
    deadline = time.monotonic() + declaration.turn_timeout.total_seconds()
    pause = 0.002
    lease = leases.take(name, ttl=TURN_LEASE)
    while lease is None:
        if time.monotonic() >= deadline:
            raise exceptions.InteractionBusy(
                f"{declaration.name} {interaction_id} is busy with another write: retry"
            )
        time.sleep(pause)
        pause = min(pause * 2, 0.05)
        lease = leases.take(name, ttl=TURN_LEASE)
    try:
        yield
    finally:
        lease.release()


def answer(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    call: Call,
    result: Any = None,
) -> DataTransferObject:
    """What every operation answers: the state, the method's result, what may run next, and
    the topic its changes are told on."""
    return step.answer.model_validate(
        {
            "id": call.interaction_id,
            "version": call.version,
            "topic": entries.topic(call.interaction_id),
            "state": call.state,
            "result": result,
            "released": call.released,
            "expires_at": call.expires_at,
            "allowed": declaration.allowed(
                getattr(call.state, "status", None), call.released
            ),
        }
    )


def _change(call: Call, releasing: bool) -> "InteractionChange":
    """What a store of `call` did: opened the interaction, released it, or changed it — by a
    client, or by the server (`SIGNALED`). The events are imported by the first store: a
    process that never writes an interaction never loads the DDD layer under them."""
    from sincpro_framework.interactions.domain.events import InteractionChange

    if call.version == 0:
        return InteractionChange.STARTED
    if releasing:
        return InteractionChange.RELEASED
    return InteractionChange.SIGNALED if call.server else InteractionChange.CHANGED


def _loaded(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    dto: DataTransferObject,
) -> Call:
    """The interaction `dto.id` names, for this owner. Another owner's id, and an expired one for
    anything but `release`, is not found."""
    interaction_id = getattr(dto, "id", None)
    if not interaction_id:
        raise exceptions.ClientError(f"id is the one {declaration.name}'s start answered")
    stored = entries.read(interaction_id)
    if stored is None or (
        stored.expired(datetime.now(UTC)) and step.kind is not MethodKind.RELEASE
    ):
        raise exceptions.InteractionNotFound(
            f"{declaration.name} {interaction_id} is not here"
        )
    state = declaration.state.model_validate(stored.state)
    return Call(
        interaction_id,
        state,
        stored.version,
        step,
        stored.state,
        stored.released,
        expires_at=stored.expires_at,
        timers=list(stored.timers),
        answered=dict(stored.answered),
        changes=list(stored.changes),
        history=list(stored.history),
    )


def _joined(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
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


def history(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    dto: DataTransferObject,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """The writes the interaction remembers — the last `history` of them, the oldest first:
    the version each left, the method, who and when, the fields it changed. Each one is kept
    with the version it was written over: the version it left is the next one's, the last
    one's is the version stored."""
    call = _joined(declaration, entries, step, dto, may_join)
    left = [one["after"] for one in call.history[1:]] + [call.version]
    written = [
        {**{key: value for key, value in one.items() if key != "after"}, "version": version}
        for one, version in zip(call.history, left, strict=True)
    ]
    return answer(declaration, entries, step, call, written)


def store(
    declaration: InteractionDeclaration, entries: InteractionEntries, call: Call
) -> None:
    """Store the call's state over the version it loaded, and tell what it did.

    1. Each store moves the deadline: past it, an open interaction is released by the sweep,
       and a released one is dropped.
    2. The fields it changed are kept over the version it read (`changes`, for `MERGE`), and
       the write in `history` when the class keeps one.
    Final: stored; an `InteractionEvent` added to the call, handed out once it answered.
    """
    from sincpro_framework.interactions.domain.events import InteractionEvent

    released = call.released or call.step.kind is MethodKind.RELEASE
    releasing = released and not call.released
    change = _change(call, releasing)
    expires = declaration.expires
    now = datetime.now(UTC)
    expires_at = None if expires is None else now + expires
    state = call.state.model_dump(mode="json")
    fields = call.fields_changed()
    actor = entries.context.get(ContextKey.USER_ID)
    changes = (
        [*call.changes, {"after": call.version, "fields": fields}][-CHANGES_MAX:]
        if declaration.concurrency is Concurrency.MERGE
        else []
    )
    history = (
        [
            *call.history,
            {
                "after": call.version,
                "member": call.step.member,
                "change": str(change),
                "actor": None if actor is None else str(actor),
                "at": now.isoformat(),
                "fields": fields,
            },
        ][-declaration.history :]
        if declaration.history
        else []
    )
    stored = StoredInteraction(
        state=state,
        version=call.version,
        expires_at=expires_at,
        released=released,
        timers=[] if released else call.timers,
        answered=dict(list(call.answered.items())[-ANSWERED_MAX:]),
        changes=changes,
        history=history,
    )
    call.version = entries.save(call.interaction_id, stored, call.version)
    call.stored = state
    call.released = released
    call.expires_at = expires_at
    call.changes = changes
    call.history = history
    call.events.append(
        InteractionEvent(
            entity_type=entries.name,
            entity_id=call.interaction_id,
            change=change,
            version=call.version,
            member=call.step.member,
            fields=fields,
            actor=None if actor is None else str(actor),
        )
    )


def _checked(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    call: Call,
    dto: DataTransferObject,
    latest: bool,
) -> None:
    """A write the class's graph allows from this status, over the version the client read.

    1. A released interaction is over: it is read, and never written again.
    2. `transitions` gate a write only: a read, `release` and presence run from every status.
    3. Without a version: refused when the class is `VERSIONED` and the call came from a
       client; the stored one when `LATEST` or `MERGE`, or for a call the server made
       (`latest`: a signal, a timer, the sweep).
    4. `MERGE` over an older version still kept in `changes`: let through, judged by
       `_merged_over` once the method ran.
    Final: a version sent that is no longer the stored one loses with `EntryConflict`.
    """
    step = call.step
    if call.released and step.kind is MethodKind.WRITE:
        raise exceptions.TransitionNotAllowed(
            f"{declaration.name} {call.interaction_id} was released: it is read, not written"
        )
    if declaration.transitions is not None and step.kind is MethodKind.WRITE:
        status = getattr(call.state, "status")
        allowed = declaration.transitions.get(status, frozenset())
        if step.member not in allowed:
            raise exceptions.TransitionNotAllowed(
                f"{declaration.name} in {status!r} allows {sorted(allowed)}; "
                f"{step.member} is not one of them"
            )
    if not step.writes:
        return
    sent = dto.version if isinstance(dto, InteractionCommand) else None
    if sent is None and declaration.concurrency is Concurrency.VERSIONED and not latest:
        raise exceptions.ClientError(
            f"version is the one this client read of {declaration.name}: send it back"
        )
    if (
        sent is not None
        and sent < call.version
        and declaration.concurrency is Concurrency.MERGE
        and any(one["after"] <= sent for one in call.changes)
    ):
        call.merging_from = sent
        return
    if sent is not None and sent != call.version:
        raise exceptions.EntryConflict(entries.key(call.interaction_id), sent, call.version)


def _merged_over(entries: InteractionEntries, call: Call) -> None:
    """A `MERGE` write over an older version, judged once the method ran: refused with
    `EntryConflict` when a field it changed was changed by a write after the version it read
    — nothing is stored over what that client had not seen."""
    if call.merging_from is None:
        return
    since = {
        name
        for one in call.changes
        if one["after"] >= call.merging_from
        for name in one["fields"]
    }
    clashing = sorted(since & set(call.fields_changed()))
    if clashing:
        raise exceptions.EntryConflict(
            entries.key(call.interaction_id), call.merging_from, call.version
        )


def _restarted(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    interaction_id: str,
    stored: StoredInteraction,
    perform: Callable[[Call], Any],
) -> None:
    """An expired interaction given back before its id opens again: its `release` run once, when the
    class wrote one and it did not run yet, then its entry dropped."""
    release = declaration.step_named("release")
    if release is not None and release.method is not None and not stored.released:
        state = declaration.state.model_validate(stored.state)
        call = Call(interaction_id, state, stored.version, release, stored.state)
        perform(call)
        store(declaration, entries, call)
    entries.delete(interaction_id)


def start(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    dto: DataTransferObject,
    perform: Callable[[Call], Any],
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """A new interaction — or, when the call names its own id, the one already open under it.

    1. No id: a new one, and the class's own `start`, when it wrote one, fills the first state.
    2. An id open for this owner: joined — `may_join` asked, nothing run, its state answered.
       How several clients reach one process by a name they share (`dues-2026-12`).
    3. An id past its deadline: given back and opened again (`OnExpired.RESTART`), or
       refused until the sweep gives it back (`OnExpired.REFUSE`).
    Final: an id not there yet: created under it, as in 1, in the interaction's turn — two clients
    that start it at once: the second joins what the first opened.
    """
    requested = getattr(dto, "id", None)
    interaction_id = requested or new_entity_id()
    with turn(declaration, entries, interaction_id):
        if requested:
            stored = entries.read(requested)
            if stored is not None and stored.expired(datetime.now(UTC)):
                if declaration.on_expired is OnExpired.REFUSE:
                    raise exceptions.ClientError(
                        f"{declaration.name} {requested} expired: start another id, or wait "
                        "for the sweep to give it back"
                    )
                _restarted(declaration, entries, requested, stored, perform)
            elif stored is not None:
                call = _joined(declaration, entries, step, dto, may_join)
                return answer(declaration, entries, step, call)
        call = Call(interaction_id, declaration.state(), 0, step, None)
        result = perform(call)
        if call.stored is None or call.changed:
            store(declaration, entries, call)
        return answer(declaration, entries, step, call, result)


def operate(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    dto: DataTransferObject,
    perform: Callable[[Call], Any],
    may_join: Callable[[Call], bool],
    latest: bool = False,
) -> DataTransferObject:
    """A method of an interaction that exists: checked, run, and stored when it is a write that
    changed the state — or the first `release`.

    1. A read runs outside the interaction's turn: it never waits for a write.
    2. A write runs in its turn (`turn`); a `call_id` it already ran answers its first result
       over the state now, and runs nothing.
    3. A second `release` — a client and the sweep at once — answers the released state and
       runs nothing: what was held is given back once.
    Final: the method run; the state stored when it changed, the `call_id` remembered, a timer
    it fired dropped.
    """
    if not step.writes:
        call = _joined(declaration, entries, step, dto, may_join)
        _checked(declaration, entries, call, dto, latest)
        return answer(declaration, entries, step, call, perform(call))
    call_id = dto.call_id if isinstance(dto, InteractionCommand) else None
    with turn(declaration, entries, str(getattr(dto, "id", "") or "")):
        call = _joined(declaration, entries, step, dto, may_join)
        if call_id and call_id in call.answered:
            # The declared answer's annotation, read off its model at runtime.
            result = TypeAdapter(
                cast(Any, step.answer.model_fields["result"].annotation)
            ).validate_python(call.answered[call_id])
            return answer(declaration, entries, step, call, result)
        _checked(declaration, entries, call, dto, latest)
        if call.released and step.kind is MethodKind.RELEASE:
            return answer(declaration, entries, step, call)
        releasing = step.kind is MethodKind.RELEASE
        call.server = latest
        result = perform(call)
        _merged_over(entries, call)
        fired = bool(call_id) and any(one["call_id"] == call_id for one in call.timers)
        if call_id:
            call.answered[call_id] = TypeAdapter(Any).dump_python(result, mode="json")
            call.timers = [one for one in call.timers if one["call_id"] != call_id]
        if call.changed or releasing or call_id or fired:
            store(declaration, entries, call)
        return answer(declaration, entries, step, call, result)


def heartbeat(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    dto: HeartbeatCall,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """One client is here, doing `activity`; answers who is here now, so a client polls one
    call, not two. The version does not move: a heartbeat never races a write."""
    call = _joined(declaration, entries, step, dto, may_join)
    if declaration.activities is not None and dto.activity not in declaration.activities:
        raise exceptions.ClientError(
            f"{declaration.name} takes one of {sorted(declaration.activities)}, not "
            f"{dto.activity!r}"
        )
    if len(dto.activity) > ACTIVITY_MAX:
        raise exceptions.ClientError(
            f"activity is a token of at most {ACTIVITY_MAX} characters"
        )
    now = datetime.now(UTC)
    present = ClientPresent(
        client_id=dto.client_id,
        user=str(entries.context.get(ContextKey.USER_ID) or ""),
        activity=dto.activity,
        at=now,
    )
    entries.heartbeat(call.interaction_id, present, declaration.presence_ttl)
    here = entries.present(call.interaction_id, now, declaration.presence_ttl)
    return answer(declaration, entries, step, call, here)


def presence(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    dto: DataTransferObject,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """The clients that beat within `presence_ttl`, the longest here first."""
    call = _joined(declaration, entries, step, dto, may_join)
    here = entries.present(call.interaction_id, datetime.now(UTC), declaration.presence_ttl)
    return answer(declaration, entries, step, call, here)


def listing(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    step: InteractionMethod,
    may_join: Callable[[Call], bool],
) -> DataTransferObject:
    """The owner's open interactions — not expired, not released, `may_join` letting the caller in
    —, the most recently written first: each one an `OpenInteraction` of the class's listing.
    """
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
