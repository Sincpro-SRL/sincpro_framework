# Public catalogs and generated clients

The bus knows the operations it executes. A gateway knows which ones it publishes and how it
binds them to its protocol. The model describes the input, result and related entities.
The client contract joins this information by operation identity.

<a id="export"></a>

## Export the surface that will be deployed

Point the export at the actual gateway, with its groups, aliases and exposure policy. Export
events when the consumer needs the bounded context's published event descriptions. A wire
binding is present only for a wire that publishes the operation. Internal operations are
excluded from the public contract.

```sh
python -m sincpro_framework.entrypoints export-client-contract --events my_service.entrypoints.http:rest ./contracts
```

Test producer, contract snapshot and generated client together. A route change can change
the binding independently of the domain schema. A field change can change the model
independently of routing. Identify which versions clients consume, and test the coexistence
of old and new clients when the host deploys gradually.

Entity tags describe the entities associated with an operation. A client can use that
metadata for grouping or invalidation. It must still account for which entities an operation
really changes and what it should reread on a failure or concurrent update.

[Exporter implementation](../../sincpro_framework/entrypoints/services/client_contract.py) ·
[Contract tests](../../tests/entrypoints/test_client_contract.py) ·
[Domain metamodel](../core/domain.md#metamodel)

## Preserve message identity across a refactor

A class identifies an operation to the Python dispatcher. A deployed client or stored
delivery sees the published name, binding and schema. An event ID identifies one occurrence;
an event type names the kind of fact it records. Changing a class, route or event name can
therefore affect different consumers. Export the contract of the actual gateway and check
the names used by existing callers, stored messages and subscriptions before deploying a
rename. For broker delivery, preserve the occurrence ID across attempts.
[Queue envelope and settlement](queue.md#identify-and-complete-a-delivery)
