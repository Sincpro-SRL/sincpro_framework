"""What several packages of the framework share and none of them owns — each in its own context.

A piece of `common` is small, says nothing of the business and knows no other package. What is not
functional — a limit, a retry, a client of another service — is in `infrastructure`.

common.ids         the ids the framework mints: UUID v7, for every entity, event and execution
common.ordering    the one order of whatever hangs on one point: hooks, interceptors, crons
common.naming      what a registered class is known by: an event its `name`, any DTO
                   `context.Class`
common.failures    how every wire tells its caller what kind of failure an error is (`FailureKind`)
common.serialization  how a value is written: as JSON values and back — every message the
                   framework sends — and as the text of an HTTP header
common.changes     whether a value changed since a copy of it was taken, inside or by assignment
common.scoping     what a `ContextVar` holds for the length of one block (`ScopedValue`)
common.units       the units of work in play on this thread, whatever store opened them
"""
