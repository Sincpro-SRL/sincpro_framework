"""Administration at runtime — what an administrator changes of auth without a deploy, shared by
the roles of `grants` and the access policies of `access_control`.

| Piece | What it is |
|---|---|
| `domain.policy` | who may administer: `DelegatedAdministration`, `UnrestrictedAdministration` |
| `domain.versioned_store` | `VersionedStore`: one document per tenant, written only over the version it was read at |
| `adapters` | that store in memory and on a `KeyValueStore`; the leases two administrators take in turn |
| `infrastructure.tenant_cache` | what was built from those documents, per tenant, between reads |
"""
