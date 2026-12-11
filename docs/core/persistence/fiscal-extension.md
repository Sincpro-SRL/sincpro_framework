# Install a fiscal invoice extension

A fiscal module can add its own mapped entity and a to-one relation to an invoice owned by
billing. Its installation receives the owner's model and table explicitly. The module's
table links to the invoice identity. The repository can then include the fiscal information
when a caller requests that relation through the model.

<a id="installation"></a>

## Installation

The function below is called by the host after it has created the core registry and invoice
table. The integration test calls it against the same data model used to insert and read an
invoice plus its fiscal record.

```python
from dataclasses import dataclass

from sqlalchemy import Column, ForeignKey, Table, Text

from sincpro_framework.data_layer.orm import TableRelation, map_aggregates


@dataclass
class InvoiceFiscal:                 # not an Entity: id, dates and version are the invoice's
    id: str = ""
    cufd: str = ""
    control_code: str = ""


def install(registry, invoice_class, invoice_table):
    table = Table(
        "invoice_fiscal",
        registry.metadata,
        Column("id", Text, ForeignKey(invoice_table.c.id, ondelete="CASCADE"), primary_key=True),
        Column("cufd", Text),
        Column("control_code", Text),
    )
    map_aggregates(
        registry,
        {InvoiceFiscal: table},
        relations={invoice_class: {
            "fiscal": TableRelation.foreign_key(
                InvoiceFiscal, parent_field="id", related_field="id", many=False)}},
    )
```

[Extension integration tests](../../../tests/data_layer/orm/test_extending_an_entity.py) ·
[Extension contracts](extensions.md)
