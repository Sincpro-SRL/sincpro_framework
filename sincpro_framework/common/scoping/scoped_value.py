"""What a `ContextVar` holds for the length of one block."""

from contextvars import ContextVar, Token
from types import TracebackType
from typing import Any, overload


class ScopedValue[Value]:
    """`variable` holds `value` inside the block, and what it held before comes back when the
    block ends, raised or not. In this thread or task only: no other one sees it.

        running: ContextVar[str | None] = ContextVar("running", default=None)

        with ScopedValue(running, "nightly_close") as name:
            running.get()   ->  "nightly_close", and so is `name`
        running.get()       ->  None

    Context: a class, as `contextlib.suppress` is, not a generator — one use case enters several
    and a hook that reads one per row, and a generator costs twice as much. A block closed in
    another context than the one it was opened in — a generator one task started and another one
    closed — has nothing to put back there, and says nothing: it is cleanup, and would hide the
    error the block ended with."""

    __slots__ = ("variable", "value", "_token")

    @overload
    def __init__(self, variable: ContextVar[Value | None], value: Value) -> None: ...

    @overload
    def __init__(self, variable: ContextVar[Value], value: Value) -> None: ...

    def __init__(self, variable: ContextVar[Any], value: Value) -> None:
        """Holds both; the variable changes when the block is entered. A variable that is `None`
        outside a block still answers `as` with the type of the value it is given."""
        self.variable: ContextVar[Any] = variable
        self.value: Value = value
        self._token: Token[Any] | None = None

    def __enter__(self) -> Value:
        """The variable holds the value, answered for `as`."""
        self._token = self.variable.set(self.value)
        return self.value

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """What the variable held before, back — whatever ended the block, which is raised on."""
        if self._token is None:
            return
        try:
            self.variable.reset(self._token)
        except ValueError:
            pass
