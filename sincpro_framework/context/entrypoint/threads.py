"""The context handed to another thread — the same on every Python build.

    ContextThread(target=work).start()        a thread that starts where its creator stood
    ContextExecutor(max_workers=8)            a pool that hands each task the submitter's context
    executor.submit(in_context(work), …)      one function, for a pool the project owns
    call_cancelled                            the flag a call handed off by an async door carries

**Why the framework does it, and not the interpreter.** An asyncio task starts from a copy of its
creator's context (PEP 567). A `threading.Thread` starts from none on the default build, and from a
copy on the free-threaded one (`sys.flags.thread_inherit_context`, Python 3.14). A
`ThreadPoolExecutor` hands a worker nothing — the documented fix is
`executor.submit(copy_context().run, fn)`. Code that relied on one build's behaviour would lose the
context on the other; these do the same everywhere.

**One copy per task.** A copied `contextvars.Context` can be entered by one thread at a time, so
every submission takes its own. The node in play is the same in each copy, and nodes are
copy-on-write: what a task sees is never half written, and what it sets stays in its own node.
"""

import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import Context, ContextVar, copy_context
from typing import Any

call_cancelled: ContextVar[threading.Event | None] = ContextVar(
    "sincpro_call_cancelled", default=None
)
"""Whether whoever awaits the call in play stopped waiting — what `Context.cancelled` reads.

An async door that hands a call to a worker (`sincpro_framework.aio.async_threads`) sets it in that
call's own copy of the context, so every thread the call hands work to here reads the same flag.
A thread cannot be stopped from outside: a call whose caller went away — an agent that cancelled a
tool call, a queue's time limit that passed — runs on, and the flag is how it can know. `None` for
a call no event loop awaits: it can never be cancelled."""


def in_context[R](function: Callable[..., R]) -> Callable[..., R]:
    """`function`, run in a copy of the context it was wrapped in — whichever thread calls it.

        with billing.context({"tenant_id": "acme"}):
            task = in_context(work)
        executor.submit(task, invoice)   ->  `work(invoice)` reads tenant_id "acme"

    The copy is taken when wrapped, not when called, and carries `function`'s name and doc.
    """
    captured = copy_context()

    def run(*args: Any, **kwargs: Any) -> R:
        """`function` with the arguments given, inside the captured copy."""
        return captured.run(function, *args, **kwargs)

    run.__name__ = getattr(function, "__name__", "in_context")
    run.__doc__ = getattr(function, "__doc__", None)
    return run


class ContextThread(threading.Thread):
    """A `threading.Thread` that starts in the context of whoever created it."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """A thread as `threading.Thread` builds it, plus a copy of the creator's context —
        taken here, where the creator stands, not when the thread starts."""
        super().__init__(*args, **kwargs)
        self._captured: Context = copy_context()

    def run(self) -> None:
        """The thread's target, inside the creator's context."""
        self._captured.run(super().run)


class ContextExecutor(ThreadPoolExecutor):
    """A `ThreadPoolExecutor` whose every task runs in a copy of its submitter's context."""

    def submit(
        self, function: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Future[Any]:
        """`fn` submitted to run in a fresh copy of the submitter's context — one per task, so
        concurrent workers never share a copy."""
        return super().submit(copy_context().run, function, *args, **kwargs)
