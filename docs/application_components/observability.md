# Observability

Use the operation and bounded-context identity to find work. Use execution ID and
causation to follow nested calls and correlation to follow the larger flow. The framework
can attach these values to the relevant operational signals.

## From a symptom to an execution

A rising latency metric tells an operator when the service slowed down. A trace can identify
which nested operation consumed the time. A structured log can explain what that operation
observed. Preserve correlation across boundaries so the operator can move between those three
views for the same incident.

| Signal | Best question |
|---|---|
| Log | What happened at a particular boundary? |
| Trace | Where did time pass and which operations followed this one? |
| Metric | How often does the system take this path or fail in this way? |
| Error report | Which exception or failure needs investigation and at what origin? |

Configure the exporter and test a failure through an actual gateway, then follow its
correlation into the handler and any downstream call. Keep attributes and metric labels
within the application's privacy and cardinality budget.

[Metrics](metrics.md) · [Span attributes](span-attributes.md) ·
[Implementation](../../sincpro_framework/observability/)
