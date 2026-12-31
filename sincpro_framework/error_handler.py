"""Error handlers: what answers a use case's failure instead of raising it — three chains,
global, feature and application service, each run first-registered-first.

    def not_found(error):
        if isinstance(error, InvoiceNotFound):
            return ResponseEmpty()          # the answer — the error is gone
        raise error                         # the next handler, or the caller

    billing.add_global_error_handler(not_found)
    billing.add_global_error_handler(audit, before=[not_found])    runs first, same chain
    billing.without_error_handler(audit)                            switched off again

A handler that only watches errors must end with `raise`: what it returns is the bus's answer.
"""

from typing import TYPE_CHECKING, Any, Callable, Sequence, TypeAlias

from sincpro_framework.common.naming import qualified_name
from sincpro_framework.common.ordering import DEFAULT_SEQUENCE, Placement, ordered

if TYPE_CHECKING:
    from sincpro_framework.ioc import FrameworkContainer

ErrorHandler: TypeAlias = Callable[[Exception], Any]
"""Handler signature: receives the error and returns a result or re-raises.

On re-raise the framework automatically delegates to the next handler in the chain.

Example::

    def my_handler(error: Exception) -> Any:
        return ErrorResponse(str(error))

    def logging_handler(error: Exception) -> Any:
        log.error(error)
        raise error  # delegates to the next handler
"""


def compose_handler(
    handler: ErrorHandler,
    next_handler: ErrorHandler | None,
) -> ErrorHandler:
    """Wrap ``handler`` so that on re-raise ``next_handler`` is called automatically.

    Context: one link of the chain — a handler never calls the next one itself, it raises.
    What reaches the next is what it raised, so a handler that maps an error to another type
    hands the mapped one on. `next_handler` is `None` for the last link: its raise reaches
    the caller.

        compose_handler(log_and_raise, answer_empty)(KeyError("x"))  ->  answer_empty's answer
    """

    def _wrapped(error: Exception) -> Any:
        """`handler`'s answer — or, when it raised, the next link's answer to that error."""
        try:
            return handler(error)
        except Exception as raised:
            if next_handler:
                return next_handler(raised)
            raise

    return _wrapped


def build_error_handler_chain(handlers: list[ErrorHandler]) -> ErrorHandler | None:
    """Build a handler chain where the first handler in `handlers` executes first — or `None`
    for no handlers, which the bus reads as "raise".

        build_error_handler_chain([])                       ->  None
        chain = build_error_handler_chain([to_problem, log_and_raise])
        chain(InvoiceNotFound("F-9"))   ->  what to_problem answers; were it to raise,
                                            log_and_raise gets what it raised

    1. Composed from the last handler back, so each wraps the one after it.
    Final: the first handler's link, the whole chain behind it.
    """
    if not handlers:
        return None
    chain: ErrorHandler | None = None
    for handler in reversed(handlers):
        chain = compose_handler(handler, chain)
    return chain


class BusErrorHandlersMixin:
    """What a `BoundedContext` mixes in to answer errors: three chains — global, feature and
    application service — each in the order every extension point uses, handed to the buses
    when they are built."""

    _container: "FrameworkContainer"

    if TYPE_CHECKING:

        def _registered(self, replay: Callable[[Any], Any], what: str) -> None: ...

    def _init_error_handlers(self) -> None:
        """Empty chains: the placements asked for, per kind; the handlers switched off; and
        the three composed chains, `None` until a handler is added — the bus then raises."""
        self._global_error_handlers: list[Placement] = []
        self._feature_error_handlers: list[Placement] = []
        self._app_service_error_handlers: list[Placement] = []
        self._error_handlers_off: list[ErrorHandler] = []
        self.global_error_handler: ErrorHandler | None = None
        self.feature_error_handler: ErrorHandler | None = None
        self.app_service_error_handler: ErrorHandler | None = None

    def _add_error_handlers_provided_by_user(self):
        """Each chain handed to the bus it answers for — `None` too, so a generation built after
        every handler of a chain was switched off answers with none."""
        self._container.framework_bus.add_attributes(handle_error=self.global_error_handler)
        self._container.feature_bus.add_attributes(handle_error=self.feature_error_handler)
        self._container.app_service_bus.add_attributes(
            handle_error=self.app_service_error_handler
        )

    def _error_chain_notes(self) -> list[str]:
        """What the three chains were asked and could not do as said — told when the bus is
        built, once, rather than at every handler added."""
        chains = (
            self._global_error_handlers,
            self._feature_error_handlers,
            self._app_service_error_handlers,
        )
        registered = {one.item for chain in chains for one in chain}
        notes = [
            note
            for chain in chains
            for note in ordered(
                chain, [one for one in self._error_handlers_off if one in registered]
            ).notes
        ]
        return notes + [
            f"{qualified_name(handler)} is switched off, but it is not registered here"
            for handler in self._error_handlers_off
            if handler not in registered
        ]

    def _error_chain(self, placements: list[Placement]) -> ErrorHandler | None:
        """One chain composed from its placements, in the order they ask for (`sequence`,
        `before`, `after`, `replaces`), without the handlers switched off — only those of this
        chain, so switching one off never touches another chain it is not in."""
        registered = {one.item for one in placements}
        off = [one for one in self._error_handlers_off if one in registered]
        return build_error_handler_chain(ordered(placements, off).items)

    def _apply_error_chains(self) -> None:
        """Each chain in the order every extension point uses — first to run is the first to
        see the error — handed to the buses when the next generation is built."""
        self.global_error_handler = self._error_chain(self._global_error_handlers)
        self.feature_error_handler = self._error_chain(self._feature_error_handlers)
        self.app_service_error_handler = self._error_chain(self._app_service_error_handlers)

    def _add_error_handler(
        self,
        placements: list[Placement],
        handler: ErrorHandler,
        replaces: ErrorHandler | None,
        before: Sequence[ErrorHandler],
        after: Sequence[ErrorHandler],
        sequence: int,
        replay: Callable[[Any], Any],
    ) -> None:
        """Place `handler` among the error handlers of one layer and rebuild the chains.

        Context: registered after the bus was built, the handler answers from the next
        execution."""
        if not callable(handler):
            raise TypeError("The handler must be a callable")
        placements.append(Placement(handler, sequence, tuple(before), tuple(after), replaces))
        self._apply_error_chains()
        self._registered(replay, f"error handler {qualified_name(handler)}")

    def without_error_handler(self, handler: ErrorHandler) -> None:
        """Switch off an error handler of any of the three kinds — one registered later too;
        one never registered is a warning when the bus is built. After the bus was built, from
        the next execution."""
        self._error_handlers_off.append(handler)
        self._apply_error_chains()
        self._registered(
            lambda bounded_context: bounded_context.without_error_handler(handler),
            f"switching off error handler {qualified_name(handler)}",
        )

    def add_global_error_handler(
        self,
        handler: ErrorHandler,
        replaces: ErrorHandler | None = None,
        before: Sequence[ErrorHandler] = (),
        after: Sequence[ErrorHandler] = (),
        sequence: int = DEFAULT_SEQUENCE,
    ) -> None:
        """Register a global error handler.

        Signature: ``(error) -> Any``. First registered = first to execute.

        **What the handler returns becomes the bus's answer, and the error is gone.**
        Re-raise to pass it on: to the next handler in the chain, or — from the last one — to
        whoever called the bus. This is the part that catches people out, because a handler
        written to *watch* errors is the common case and returns ``None`` without meaning to::

            app.add_global_error_handler(lambda error: log.error(error))
            app(SomeCommand())        # returns None. The failure is gone and nobody knows.

        A handler that only wants to look at the error ends with ``raise``::

            def logger(error):
                log.error(error)
                raise error           # seen, and still an error

        With no handler registered at all, the exception simply propagates.

        Example of the two kinds together::

            def base(error):
                return ErrorResponse(str(error))    # answers, and stops here

            app.add_global_error_handler(base)

            def logger(error):
                log.error(error)
                raise error                          # delegates to base

            app.add_global_error_handler(logger)
        """
        self._add_error_handler(
            self._global_error_handlers,
            handler,
            replaces,
            before,
            after,
            sequence,
            lambda bounded_context: bounded_context.add_global_error_handler(
                handler, replaces, before, after, sequence
            ),
        )

    def add_feature_error_handler(
        self,
        handler: ErrorHandler,
        replaces: ErrorHandler | None = None,
        before: Sequence[ErrorHandler] = (),
        after: Sequence[ErrorHandler] = (),
        sequence: int = DEFAULT_SEQUENCE,
    ) -> None:
        """Register a feature-level error handler, for errors raised inside a `Feature`.

        Same semantics as `add_global_error_handler`, including the one that surprises people:
        what the handler returns becomes the bus's answer, and only a re-raise passes the error
        on.
        """
        self._add_error_handler(
            self._feature_error_handlers,
            handler,
            replaces,
            before,
            after,
            sequence,
            lambda bounded_context: bounded_context.add_feature_error_handler(
                handler, replaces, before, after, sequence
            ),
        )

    def add_app_service_error_handler(
        self,
        handler: ErrorHandler,
        replaces: ErrorHandler | None = None,
        before: Sequence[ErrorHandler] = (),
        after: Sequence[ErrorHandler] = (),
        sequence: int = DEFAULT_SEQUENCE,
    ) -> None:
        """Register an error handler for errors raised inside an `ApplicationService`.

        Same semantics as `add_global_error_handler`, including the one that surprises people:
        what the handler returns becomes the bus's answer, and only a re-raise passes the error
        on.
        """
        self._add_error_handler(
            self._app_service_error_handlers,
            handler,
            replaces,
            before,
            after,
            sequence,
            lambda bounded_context: bounded_context.add_app_service_error_handler(
                handler, replaces, before, after, sequence
            ),
        )
