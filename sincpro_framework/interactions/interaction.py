"""`Interaction`: one class a client drives, its state in the context store.

The instance is shared by every call, as a Feature's is. The state of a call lives in a
context variable for that call only. Two devices of one owner write one entry; the version
they send is the one they read, and the second of the same version loses with `EntryConflict`.
"""

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar, Generic, TypeVar, cast

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.context.domain.exceptions import EntryConflict
from sincpro_framework.context.domain.keys import ContextKey
from sincpro_framework.context.domain.owner import Owner
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.exceptions import ClientError, FailureKind, ProgrammingError
from sincpro_framework.interactions.command import (
    HeartbeatCall,
    InteractionCommand,
    InteractionQuery,
)
from sincpro_framework.interactions.registration import Step
from sincpro_framework.interactions.sessions import Sessions, expired
from sincpro_framework.sincpro_abstractions import ApplicationService, DataTransferObject

if TYPE_CHECKING:
    from sincpro_framework.use_bus import UseFramework

StateT = TypeVar("StateT", bound=DataTransferObject)

# A presence token. A sentence belongs in the session's state, not in `says`.
SAYS_MAX = 80

_running: ContextVar["_Call | None"] = ContextVar("sincpro_interaction_call", default=None)


def _version_of(dto: DataTransferObject) -> int | None:
    """The version a write sent. A write that is not an `InteractionCommand` cannot be called."""
    if isinstance(dto, InteractionCommand):
        return dto.version
    raise ProgrammingError(
        f"{type(dto).__name__} is not an InteractionCommand: a write carries the version it read"
    )


def _id_of(dto: DataTransferObject) -> str:
    """The session the call names. `start` is the only call without one."""
    session_id = dto.id if isinstance(dto, (InteractionCommand, InteractionQuery)) else None
    if not session_id:
        raise ClientError("id is the session start returned")
    return session_id


def _dump(state: DataTransferObject) -> dict[str, Any]:
    """The state as it will be stored, so an untouched session is not written again."""
    return state.model_dump(mode="json")


def _session_of(cls: type) -> str:
    """The store name: the context and the class, so `sales.Checkout` and `billing.Checkout`
    are two entries in the one store a process holds."""
    context = getattr(cls, "_interaction_context", None)
    if isinstance(context, str) and context:
        return f"{context}.{cls.__name__}"
    return cls.__name__


def _step_named(cls: type, name: str) -> Step | None:
    """The step called `name`, if the class wrote that method."""
    for step in cls._interaction_by_dto.values():
        if step.name == name and step.function is not None:
            return step
    return None


class InteractionNotFound(ClientError):
    """The session is not this owner's, or it already expired."""

    failure_kind = FailureKind.NOT_FOUND


@dataclass
class _Call:
    """What one operation holds while it runs. Never an attribute of the instance."""

    state: DataTransferObject
    version: int
    session_id: str
    step: str
    saved_dump: dict[str, Any] | None
    persisted: bool
    continued: bool


class Interaction(ApplicationService, Generic[StateT]):
    """A session. Subclass it as `Interaction[State]`, with `State` a DTO.

    `owned_by` says whose the entry is, read from the context of the call. The default is the
    tenant and the user: two people do not share it, two devices of one person do. `()` is
    everybody's — a seat several buyers can see. `("api_key",)` is whoever the call's context
    names with that key.

    `transitions` is optional. With it, a method other than `release` runs only from the
    statuses that list it. `release` runs from every status: leaving gives back what the
    session held. Without it, every method runs in any order.

    `expires` is optional. Past it, a call other than `release` does not see the entry.
    `sweep` calls `release` for those, so a hold does not outlive the session.
    """

    owned_by: ClassVar[tuple[str, ...]] = Owner.BY_TENANT_AND_USER
    transitions: ClassVar[dict[str, set[str]] | None] = None
    expires: ClassVar[timedelta | None] = None
    presence_ttl: ClassVar[timedelta] = timedelta(seconds=15)
    says: ClassVar[frozenset[str] | None] = None
    Start: ClassVar[type[InteractionCommand]]
    """The generated `start`, when the class did not write one."""
    Read: ClassVar[type[InteractionQuery]]
    """The generated `read`, when the class did not write one."""
    Heartbeat: ClassVar[type[HeartbeatCall]]
    """The generated `heartbeat`, when the class did not write one."""
    Presence: ClassVar[type[InteractionQuery]]
    """The generated `presence`, when the class did not write one."""
    _interaction_state: ClassVar[type[DataTransferObject]]
    _interaction_by_dto: ClassVar[dict[type[DataTransferObject], Step]]
    _interaction_answers: ClassVar[dict[type[DataTransferObject], type]]
    _interaction_context: ClassVar[str]
    _interaction_ready: ClassVar[bool]

    def _sessions(self) -> Sessions:
        """The sessions of the owner this class names, from the context in play."""
        return Sessions.of(by=type(self).owned_by)

    def _note(self, session_id: str) -> None:
        """The execution's context says which session is running, for a log or a span."""
        self.context[ContextKey.INTERACTION_CONTEXT] = {
            "interaction": type(self).__name__,
            "id": session_id,
        }

    def _conflict(self, call: _Call, expected: int) -> EntryConflict:
        """The version the client sent is not the one stored."""
        return EntryConflict(
            self._sessions().key(_session_of(type(self)), call.session_id),
            expected,
            call.version,
        )

    def _store(self, call: _Call, released: bool) -> None:
        """Write the state. `expected` is the version this call loaded, `0` for a start."""
        now = datetime.now(UTC)
        expires = type(self).expires
        expires_at = None if expires is None else (now + expires).isoformat()
        if released:
            expires_at = None
        creating = call.saved_dump is None and not call.persisted
        entry = self._sessions().save(
            _session_of(type(self)),
            call.session_id,
            {
                "state": _dump(call.state),
                "expires_at": expires_at,
                "released": released,
            },
            0 if creating else call.version,
        )
        call.version = entry.version
        call.saved_dump = _dump(call.state)
        call.persisted = True

    def _allowed(self, call: _Call, name: str) -> None:
        """A declared graph gates every method but `release`, `read`, `heartbeat`, `presence`."""
        if name in {"release", "read", "heartbeat", "presence"}:
            return
        transitions = type(self).transitions
        if transitions is None:
            return
        status = getattr(call.state, "status", None)
        if not isinstance(status, str):
            raise ProgrammingError(
                f"{type(self).__name__} declares transitions and its state has no status"
            )
        allowed = transitions.get(status, set())
        if name not in allowed:
            raise DomainError(
                f"{type(self).__name__} in {status!r} allows {sorted(allowed)}; "
                f"{name} is not one of them"
            )

    def _loaded(self, dto: DataTransferObject, step: str, allow_expired: bool) -> _Call:
        """The entry `dto.id` names, for this owner. Another owner's id is not found."""
        session_id = _id_of(dto)
        now = datetime.now(UTC)
        entry = self._sessions().read(_session_of(type(self)), session_id)
        if entry is None or (
            expired(entry.values.get("expires_at"), now) and not allow_expired
        ):
            raise InteractionNotFound(f"{type(self).__name__} {session_id} is not here")
        state = type(self)._interaction_state.model_validate(entry.values["state"])
        return _Call(state, entry.version, session_id, step, _dump(state), False, False)

    def _start(self, dto: DataTransferObject, step: Step) -> DataTransferObject:
        """A new entry. The class's `start`, when it wrote one, fills the state first."""
        state = type(self)._interaction_state()
        call = _Call(state, 0, new_entity_id(), "start", None, False, False)
        token = _running.set(call)
        try:
            self._note(call.session_id)
            result = step.function(self, dto) if step.function is not None else None
            if not call.persisted or _dump(call.state) != call.saved_dump:
                self._store(call, released=False)
            return step.answer(
                id=call.session_id,
                version=call.version,
                state=call.state,
                result=result,
            )
        finally:
            _running.reset(token)

    def _step(self, dto: DataTransferObject, step: Step) -> DataTransferObject:
        """A method of an existing session. `release` runs after expiry; nothing else does."""
        call = self._loaded(dto, step.name, allow_expired=step.name == "release")
        self._allowed(call, step.name)
        version = _version_of(dto) if step.kind == "write" else None
        if step.kind == "write" and version is None:
            raise ClientError(
                "version is the one this client read: send it back with the call"
            )
        if version is not None and version != call.version:
            raise self._conflict(call, version)
        token = _running.set(call)
        try:
            self._note(call.session_id)
            result = step.function(self, dto) if step.function is not None else None
            changed = _dump(call.state) != call.saved_dump
            marking = step.name == "release" and not call.persisted
            if step.kind == "write" and (changed or marking):
                self._store(call, released=step.name == "release")
            return step.answer(
                id=call.session_id,
                version=call.version,
                state=call.state,
                result=result,
            )
        finally:
            _running.reset(token)

    def _heartbeat(self, dto: DataTransferObject, step: Step) -> DataTransferObject:
        """One client is here. The session's version does not move."""
        if not isinstance(dto, HeartbeatCall):
            raise ProgrammingError(
                f"{type(dto).__name__} is not a HeartbeatCall: a heartbeat names the client"
            )
        call = self._loaded(dto, "heartbeat", allow_expired=False)
        says = dto.says
        allowed = type(self).says
        if allowed is not None and says not in allowed:
            raise DomainError(
                f"{type(self).__name__} allows {sorted(allowed)}; it was told {says!r}"
            )
        if len(says) > SAYS_MAX:
            raise ClientError("says is a short token, not a document")
        sessions = self._sessions()
        sessions.heartbeat(
            _session_of(type(self)),
            call.session_id,
            dto.client_id,
            str(sessions.context.get("user_id") or ""),
            says,
            datetime.now(UTC),
            type(self).presence_ttl,
        )
        return step.answer(
            id=call.session_id, version=call.version, state=call.state, result=None
        )

    def _presence(self, dto: DataTransferObject, step: Step) -> DataTransferObject:
        """Who is still here. A read."""
        call = self._loaded(dto, "presence", allow_expired=False)
        who = self._sessions().who(
            _session_of(type(self)),
            call.session_id,
            datetime.now(UTC),
            type(self).presence_ttl,
        )
        return step.answer(
            id=call.session_id, version=call.version, state=call.state, result=who
        )

    @property
    def state(self) -> StateT:
        """The session's state for this call. Mutate it; the base stores it when it changed."""
        call = _running.get()
        if call is None:
            raise ProgrammingError(
                f"{type(self).__name__}.state is only there while one of its operations runs"
            )
        return call.state  # type: ignore[return-value]

    def save(self) -> None:
        """Store the state now. `continue_with` requires it: the session is durable before
        another use case runs."""
        call = _running.get()
        if call is None:
            raise ProgrammingError("save() runs during an operation")
        self._store(call, released=call.step == "release")

    def continue_with(self, dto: DataTransferObject, return_type: type | None = None) -> Any:
        """Run `dto` on the bus this class was registered on, once, after `save()`.

        A second call, or a call before the session is stored, is a `ProgrammingError`. The
        bus is the root bus: a Feature or an ApplicationService, not another method of this
        class through a second load of the same entry."""
        call = _running.get()
        if call is None or not call.persisted:
            raise ProgrammingError(
                "continue_with runs after save(), once: the session is stored before the "
                "next use case"
            )
        if call.continued:
            raise ProgrammingError("continue_with runs once")
        if self._context_binder is None:
            raise ProgrammingError(
                "continue_with needs the bus the interaction was registered on"
            )
        call.continued = True
        return self._context_binder(dto, return_type)

    @classmethod
    def sweep(cls, bus: "UseFramework", now: datetime | None = None) -> list[str]:
        """Call `release` for every expired session of the owner in play. The ids released.

        Whose they are is the context the call runs in, the same keys as a read: a cron opens
        that owner's context and sweeps. A class with no `release` drops the entry. `now` is
        the clock the caller judges by, so a test does not sleep.
        """
        moment = now or datetime.now(UTC)
        sessions = Sessions.of(by=cls.owned_by)
        released: list[str] = []
        release = _step_named(cls, "release")
        for session_id, version in sessions.due(_session_of(cls), moment):
            if release is None:
                sessions.delete(_session_of(cls), session_id)
            else:
                command = cast(type[InteractionCommand], release.dto)
                bus(command(id=session_id, version=version))
            released.append(session_id)
        return released

    def execute(self, dto: DataTransferObject) -> DataTransferObject:
        """Run the step `dto` belongs to and answer the envelope: `id`, `version`, `state`,
        `result`."""
        step = type(self)._interaction_by_dto.get(type(dto))
        if step is None:
            raise ProgrammingError(
                f"{type(self).__name__} does not answer {type(dto).__name__}"
            )
        if step.kind == "start":
            return self._start(dto, step)
        if step.kind == "heartbeat":
            return self._heartbeat(dto, step)
        if step.kind == "presence":
            return self._presence(dto, step)
        return self._step(dto, step)
