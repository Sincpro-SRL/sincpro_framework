"""What several packages of the framework share and none of them owns — each in its own context.

A piece of `common` is small, says nothing of the business and **knows no other package**: every one
builds on it. What is not functional — a limit, a retry, a client of another service — is in
`infrastructure`.

common.ids            the ids the framework mints: UUID v7, for every entity, event and execution
common.naming         what a class is known by: registered, by its module, in a schema, on each wire
common.languages      a language by its tag, and the text that answers it among those of several
common.failures       what a failure is, judged once: its kind, its reason, what the caller may read
common.serialization  how a value is written: as JSON and back, a document of models, an HTTP header
common.ordering       the one order of whatever hangs on one point: hooks, interceptors, crons
common.changes        whether a value changed since a copy of it was taken, inside or by assignment
common.scoping        what a `ContextVar` holds for the length of one block (`ScopedValue`)
common.units          the units of work in play on this thread, whatever store opened them
"""
