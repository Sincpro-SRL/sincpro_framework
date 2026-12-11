# Workers and process lifecycle

A resident process runs and stops long-lived workers. Their loops can poll a source, execute
scheduled operations, or consume messages. A worker owns trigger scheduling and shutdown.
A bounded context owns the behavior each trigger invokes.

Choose separately how often work starts, whether multiple replicas may start it, how
in-flight work stops, and what state remains available to another replica after exit. Pass
the relevant execution context when work crosses a thread or process. A shut-down signal
does not provide a guarantee about the result of a write already in progress.

[Worker implementation](../../sincpro_framework/entrypoints/entrypoint/workers.py) ·
[Worker tests](../../tests/entrypoints/test_workers.py) · [Cron](cron.md) · [Queue](queue.md)
