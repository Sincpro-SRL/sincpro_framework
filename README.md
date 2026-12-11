# Sincpro Framework

A Python framework for typed use cases, bounded contexts and composable application services.

## Quick start

Install the package with `pip install sincpro-framework`. A bounded context accepts an input
DTO and dispatches it to its registered Feature. The same operation can be tested directly or
published through a gateway.

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework

# 1. The bus of one bounded context
framework = UseFramework("greetings")


# 2. A dependency: every Feature reads it as self.greeter
class Greeter:
    def greet(self, name: str) -> str:
        return f"Hello, {name}!"


framework.add_dependency("greeter", Greeter())


# 3. A use case: its command, its response, and the Feature that answers it
class CommandGreet(DataTransferObject):
    name: str


class ResponseGreet(DataTransferObject):
    message: str


@framework.feature(CommandGreet)
class Greet(Feature):
    def execute(self, dto: CommandGreet) -> ResponseGreet:
        return ResponseGreet(message=self.greeter.greet(dto.name))


# 4. Execute it through the bus
result = framework(CommandGreet(name="Alice"), ResponseGreet)
print(result.message)  # Hello, Alice!
```

## Documentation

- [Core](docs/core/README.md) covers the domain model, execution, context, errors and persistence.
- [Application components](docs/application_components/README.md) covers the capabilities a service composes.
- [Entrypoints](docs/entrypoints/README.md) covers protocol bindings, scheduled work and workers.

See the [documentation home](docs/README.md) to follow an operation through the framework or
to maintain a specification.

## Persistence (ORM)

`sincpro_framework.ddd` defines the domain and repository vocabulary. Install
`sincpro-framework[sqlalchemy]` for SQLAlchemy mapping and repositories.

```python
from dataclasses import dataclass

from sqlalchemy import Column, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework.ddd import Criteria, Entity, EntityCollection
from sincpro_framework.data_layer.orm import Database, Repository, map_aggregates, template_table


@dataclass
class Product(Entity):                     # id, created_at, updated_at, version come from Entity
    name: str = ""
    price: int = 0


class Products(EntityCollection[Product]): ...


catalog = registry()
product_table = template_table.entity_table(
    "product",
    catalog.metadata,
    Column("name", Text, nullable=False),
    Column("price", Integer, nullable=False),   # a page is only ordered by NOT NULL columns
)
map_aggregates(catalog, {Product: product_table})

database = Database("sqlite:///catalog.sqlite3")
catalog.metadata.create_all(database.engine)          # a project runs its migrations instead
repository = Repository(database)                     # add_dependency("repository", repository)

repository.save([Product(name="Coffee", price=30), Product(name="Tea", price=20)])

page = repository.search(Products, Criteria.model_validate({
    "selection": {"field": "price", "operator": ">", "value": 25},
    "order": [{"field": "price", "descending": True}],
    "pagination": {"limit": 10},
}))
print([product.name for product in page.items])        # ['Coffee']
```

For mapping, query and transaction behavior, use the [persistence specification](docs/core/persistence/README.md).

## Development

Use the repository's Makefile and Python environment for verification. The Markdown examples
in the documentation have [executable tests](tests/docs/test_persistence_guide.py).
The [OpenWiki index](openwiki/index.md) is generated from repository evidence by `make docs`.

[License](LICENSE.md)
