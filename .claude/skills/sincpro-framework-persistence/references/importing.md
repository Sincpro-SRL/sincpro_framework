# Recipe: import records from a file — `Import` + `EntityImports`

Use it when a service must load many records of one entity from CSV, JSON, JSON Lines or an Excel
sheet — a migration from Odoo, a spreadsheet a person fills in, a nightly mirror — with references
to other records (`partner.country_id`) and children (`invoice.lines`). Each record is saved as a
save saves it: hooks, `@check`, children with their root. Full page: `docs/application_components/records.md`.

## 1. Declare the DTO and one Feature

```python
from sincpro_framework.ddd import EntityImports, Import, ImportFormat, ResponseImport

class CommandImportPartners(Import[Partner, ResponseImport]):
    origin: str = "odoo"                    # a project fixes its defaults by redeclaring fields

@sales.feature(CommandImportPartners)
class PartnerImports(EntityImports[Partner]):   # an EntityReads too
    pass

sales(CommandImportPartners(content=data, format=ImportFormat.CSV), ResponseImport)
# -> ResponseImport(created=…, updated=…, unchanged=…, skipped=[FieldError…])
```

`Import.content` is bytes: the bus only (console, demo loader, tests). **Over REST/MCP use
`ImportUpload[Partner, ResponseImport]`** — same options, `upload: str` (a publication id the
client `PUT` the file with, `then=Grant(READ)`), read from the dependency named `storage`
(`ObjectStorage`); a dry run checks the id, the import redeems it. Never base64 in a DTO.

## 2. How the file names records

| Header | Means |
|---|---|
| `name` | the field |
| `country_id` | the Country found by its `DEFAULT_GET_ID` (declare a natural key: `return "code"`) |
| `country_id/@key` | the Country whose external key is this, in the import's `origin` |
| `@key` / `id` | this record's own external key / identity |
| `lines/quantity` | a child; a row with blank own cells continues the record above (one level in flat files; JSON nests any depth) |
| `lines/id`, `lines/@key` | which stored child the line is; no key → its natural key, else its position |
| `labels` | a many-to-many: several keys in one cell, comma-separated, or a JSON list when a key holds a comma |
| `member_id`, `member_id/id` | a key to another bounded context (`EntityID[Member]`, `Member` a `Reference`): its identity, carried as written, read by the field's type |
| `route`, in a file of `Move` | a field an installed module adds (`MoveDelivery(Move)`): a row that fills it is saved as that class; blank asks for none, and clears it on a stored one |

A reference names a record **stored, or earlier in the file**. JSON names one by `"BO"`,
`{"code": "BO"}`, `{"@key": …}` or `{"id": …}`.

An `id` is a UUID v7 in any spelling, or the text the project gave a fixed record
(`Organo(id="DIRECTORIO")`): created under it, and found by it from a key (`EntityKey[Organo]`).
A blank cell, `[]` or `{}` writes `""`, `[]`, `{}` in a field that is never `None`; `None` in an
optional one. A field the file does not give keeps its default or what a `@compute`/save hook
writes; a `NOT NULL` the store still refuses fails at its row (the dry run cannot see it).

**Children of a stored record** are matched, not rebuilt: by `id`, by `@key` (stored per child),
by the child's natural key, else by position in creation order — the same file twice is
`unchanged`, ids kept. A child the file no longer writes is dropped: the relation's `orphans`
must say what that does. Name a child by a key when other records point at it.

A record of **another bounded context** (a key to a `Reference`) is never looked up: the file
names it by its identity (`"01a0…"` or `{"id": "01a0…"}`); a natural key or `@key` is refused at
its cell, naming the owning context; the export writes the identity back. Demo data across
contexts: each file carries the ids its context gives its records, imported owner first.

## 3. External keys (`@key`)

```python
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import external_key_table
map_aggregates(registry, {ExternalKey: external_key_table("sales_external_keys", metadata)})
```

A key names the record, whichever class it is imported as: `Import[MoveDelivery]` finds the move
`Import[Move]` brought — by `@key`, `id` or natural key — and takes it up (`Extends`), and the core's
file finds the move a module imported. Bring the moves first, then what each module adds to them,
both with the same `origin`.

One table per bounded context, saved in the import's unit of work. Two contexts sharing a mapper
registry map a subclass and set `external_keys = SalesExternalKey` on the Feature. **Never derive
the identity from the outside key** (no `uuid5`): `EntityID` is a UUID v7 and a foreign name changes.

## 4. Transaction and failures

- One unit of work. `skip_invalid=False` (default): an invalid record refuses the whole file with
  `ImportRefused` (422), every failure a `FieldError` pointing at its cell
  (`#/content/12/country_id`). `skip_invalid=True`: invalid records go to `skipped`, the rest is
  written. A `DomainError` from a rule and a refusal of the store (unique, FK, NOT NULL) are the
  record's, at its row: a batch that cannot be written whole is written again a record at a time,
  each in a savepoint (`write_each`). `TransactionConflict` is raised, to run the unit again.
- `dry_run=True` judges the whole file and answers a `Preview` (or refuses the same way).
- `mode=ImportMode.CREATE` / `UPDATE` refuses what exists / what does not.
- A cell is read as a person writes it: an enum member by value, name or label (any language);
  `date_format="%d/%m/%Y"`; `booleans={"sí": True}`; a CSV not in UTF-8 read as Windows-1252
  unless `encoding=` names one.
- A header is matched to its field by name or label (any language), case and accents aside —
  `RAZON SOCIAL`, `C.I.`, `Lines/Product Id`; `columns=` renames what labels do not cover.
- Not restrictive by default: a column that names no field is left out and listed in `ignored`; a
  key repeated in the file updates the record above (Odoo's rule); a record naming one left out is
  left out too, so nothing dangles.

## 5. The way back: export, edit, import again

```python
from sincpro_framework.ddd import Export, ExportFormat, Streamed

class QueryExportPartners(Export[Partner, Streamed]):
    pass

@sales.feature([CommandImportPartners, QueryExportPartners])
class PartnerImports(EntityImports[Partner]):   # answers the Export too
    pass

sales(QueryExportPartners(format=ExportFormat.EXCEL), Streamed)   # or ExportFormat.CSV
```

The file is the import's columns: `id` first (a re-import updates, never duplicates), each
reference by its natural key, a many-to-many as comma-separated keys, children in the rows
below, a list or value object as JSON. Left out: framework fields, computed fields nobody edits.
The criteria's specification picks the columns. No `@key` is written — the identity names each
record. One Excel sheet holds 1,048,576 rows; larger exports go as CSV.

## 6. Extending

Override a step on the Feature, calling `super()`: `rows(dto)` (a format of its own),
`records(dto, rows)`, `resolve(dto, batch, keys)`, `identities(dto, kind, by, keys)` (how a key is
looked up), `build(dto, batch)` (a rule of this import alone), `write(dto, batch)`.

## Mistakes

- Writing a Feature by hand that loops `save` per row and looks each reference up per row: use
  `EntityImports` — it looks each key up once per import and saves in batches.
- Naming a reference with the relation field (`country`) instead of its key field (`country_id`).
- Expecting a forward reference (a parent below its child) to resolve: put the parent first.
- Filling the columns of two modules in one row when no class holds both: refused at its cell. One
  file per module, or `Import` of a `Consolidated` class.
- Bringing the lists of a module, or what it adds to a line (`lines/lot`), in the core's file: they
  come back in `ignored`. `Import[LineLot]` names each line by its key.
- Using `upsert` for an import that must judge rules or write children: `upsert` skips both, and
  measured slower than `save` in batches.
- Exporting with `ExportFormat.JSON_LINES` or Parquet for a person to edit and re-import: those
  write every column as an answer does; `CSV`/`EXCEL` write the columns the import reads.
