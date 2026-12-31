"""`HostedBoundedContextContract`: a bounded context answers the same in this process and hosted
by another service — the proof a project runs before it moves a context out, as a test class to
inherit.

    class TestBillingHostedElsewhere(HostedBoundedContextContract):
        def make_context(self):
            return build_billing(MemoryRepository())          a fresh bus, its own state

        def calls(self):
            return [(CommandIssueInvoice(total=Decimal("10.5"), pdf=b"%PDF"), ResponseInvoice)]

        def refusals(self):
            return [CommandIssueInvoice(total=Decimal("-1"), pdf=b"")]

Each call runs twice — on a bus built by `make_context`, and on another built by it and
`hosted_by` a host of a third, served over gRPC on this process's threads. The answers must be
equal and the refusals raised as the same class with the same message: what the project's DTOs
and errors carry survives the wire, or the test says which one did not. The gRPC extra is needed.
Nothing here imports pytest.
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.remote_execution import Attach, serve_bounded_contexts


class HostedBoundedContextContract:
    """Inherit, answer `make_context` and `calls` — `refusals` when some calls must fail — and
    run with pytest."""

    def make_context(self) -> BoundedContext:
        """Answer a fresh bus of the bounded context, built from the project's own code — a
        new one each time, with state of its own."""
        raise NotImplementedError("answer a fresh bus of the bounded context")

    def calls(self) -> Sequence[tuple[Any, type | None]]:
        """Answer the `(dto, return_type)` calls that are answered — `None` for a call that
        answers nothing, or answers what its handler declares."""
        raise NotImplementedError("answer the calls the context answers")

    def refusals(self) -> Sequence[Any]:
        """Answer the DTOs whose call raises — none by default."""
        return []

    @contextmanager
    def _hosted(self) -> Generator[BoundedContext]:
        """A bus that sends every call to another one of the context, hosted over gRPC on this
        process's threads — stopped once the block ends."""
        host = serve_bounded_contexts([self.make_context()], "127.0.0.1:0", Attach.THREAD)
        try:
            caller = self.make_context()
            caller.hosted_by(f"grpc://{host.address}")
            yield caller
        finally:
            host.stop(0)

    def test_every_call_is_answered_the_same_hosted_elsewhere(self) -> None:
        """The answer here and the answer from the host are equal, call by call."""
        local = self.make_context()
        with self._hosted() as remote:
            for dto, return_type in self.calls():
                here = local(dto, return_type) if return_type else local(dto)
                there = remote(dto, return_type) if return_type else remote(dto)
                if here != there:
                    raise AssertionError(
                        f"{type(dto).__name__} answered {here!r} here and {there!r} hosted"
                    )

    def test_every_refusal_is_raised_the_same_hosted_elsewhere(self) -> None:
        """A call that raises here raises the same class, with the same message, from the
        host."""
        local = self.make_context()
        with self._hosted() as remote:
            for dto in self.refusals():
                raised: list[BaseException] = []
                for bounded_context in (local, remote):
                    try:
                        bounded_context(dto)
                    except (
                        Exception
                    ) as error:  # noqa: BLE001 - what each side raised, compared
                        raised.append(error)
                    else:
                        raise AssertionError(
                            f"{type(dto).__name__} did not raise on {bounded_context.name}"
                        )
                here, there = raised
                if (type(here), str(here)) != (type(there), str(there)):
                    raise AssertionError(
                        f"{type(dto).__name__} raised {type(here).__name__}({here}) here and "
                        f"{type(there).__name__}({there}) hosted"
                    )
