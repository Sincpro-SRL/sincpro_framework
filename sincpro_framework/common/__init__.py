"""What several packages of the framework share and none of them owns — each in its own context.

common.ids         the ids the framework mints: UUID v7, for every entity, event and execution
common.ordering    the one order of whatever hangs on one point: hooks, interceptors, crons
common.naming      what a registered class is known by: an event its `name`, any DTO
                   `context.Class`
common.failures    how every wire tells its caller what kind of failure an error is (`FailureKind`)
common.serialization  any value as JSON values and back — every message the framework sends
common.reads       what a unit of reading touched — the stores note it, a query cache reads it
common.changes     whether a value changed since a copy of it was taken, inside or by assignment
common.scoping     what a `ContextVar` holds for the length of one block (`ScopedValue`)
common.transport   the mechanics of each technology: the gRPC server
common.units       the units of work in play on this thread, whatever store opened them
common.aws         the clients of AWS, with what every one of them is built with
"""
