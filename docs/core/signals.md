# Execution signals

The framework can announce an execution as it starts and when it completes or fails.
These are [income](incomes.md) and [outcome](outcomes.md) observations. They support
instrumentation, reporting and process-local coordination that tolerates observation failure.

A domain fact has its own representation and lifetime. When the application requires
another process to learn a business change after commit, use the [event and publication
contract](../application_components/events.md). The runtime hooks that can change a
handler's answer are documented in the [execution lifecycle](execution.md).

## Diagnose one apparent success

Suppose a payment Feature returns, then its parent rolls back. A completion listener
observed a real return. An invoice-posted subscriber needs a fact that survived the
transaction. Choose the former for handler latency and the latter for a financial side
effect. When processes have separate databases, a later failure may require a compensating
business operation in the owner of the earlier change. This is the rationale for a saga.
The execution signals provide observations; the application must define compensation,
durability and retry for its own workflow.
