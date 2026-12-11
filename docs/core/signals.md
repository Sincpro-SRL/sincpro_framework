# Execution signals

The framework can announce an execution as it starts and when it completes or fails.
These are [income](incomes.md) and [outcome](outcomes.md) observations. They support
instrumentation, reporting and process-local coordination that tolerates observation failure.

A domain fact has its own representation and lifetime. When the application requires
another process to learn a business change after commit, use the [event and publication
contract](../application_components/events.md). The runtime hooks that can change a
handler's answer are documented in the [execution lifecycle](execution.md).
