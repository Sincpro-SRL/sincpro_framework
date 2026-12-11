# Bounded-context registry

A registry gives a composition root a place to collect and discover its bounded contexts.
The bus still owns registration of individual DTO handlers. A gateway uses the selected
context catalog and its own exposure rules.

Use explicit selection when the host is intended to expose a limited surface. Verify that
composition provides the intended packages, names and context identities in each process.
An imported module and a published interface are separate commitments.

[Registry implementation](../../sincpro_framework/registry.py) ·
[Entrypoint exposure](../entrypoints/README.md#exposure)
