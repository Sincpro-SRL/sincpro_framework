# References to records

An entity reference identifies a record by bounded context, model and record identity. Use a
reference when a payment, conversation or integration needs to name a record without holding
an in-process object or importing the owning context's persistence implementation.

## What survives a process boundary?

A Python object points to memory in the current process. An invoice reference gives a second process enough identity to ask Billing about the invoice later. The answer can change between creation and resolution of the reference. Store a snapshot as well when the historical value itself is part of a business fact.

Construct a reference with `EntityRef.of(record)` when that record's model is known to the
resolver. Resolve it through `EntityRefs` and the target's registered read operation. The
target context preserves ownership of visibility, authorization and its response shape. A
reference held in another context is an identifier. It does not grant read access to its
target.

Before publishing a reference in an event or contract, check whether the recipient knows that
model identity and can represent an unresolved or inaccessible target. Keep identity stable
when changing an internal table or adapter.

[Reference implementation](../../sincpro_framework/references/) ·
[Domain model](domain.md) · [Cross-context calls](../entrypoints/remote-contexts.md)
