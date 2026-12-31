"""What the shop sold, and how it is sold."""

from dataclasses import dataclass

from sqlalchemy import Column, Integer
from sqlalchemy.orm import registry

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.data_layer.orm import Repository, map_aggregates, template_table
from sincpro_framework.ddd import (
    Entity,
    EntityReads,
    Get,
    Presentation,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
    When,
)
from sincpro_framework.entrypoints import rest
from sincpro_framework.entrypoints.desktop import (
    DesktopDatabase,
    desktop_folders,
    desktop_program,
)
from sincpro_framework.infrastructure.http_client import HttpClient
from sincpro_framework.settings import SincproConfig, build_config_obj


class ShopSettings(SincproConfig):
    """The section `shop` of the customer's `desktop.yml`."""

    title: str = "Shop"
    highest_sale: int = 1_000_000


settings = build_config_obj(ShopSettings, str(desktop_folders().settings), "shop")


@dataclass
class Sale(Entity):
    """One sale, in cents. Once something was charged its number does not change."""

    presentation = Presentation["Sale"](
        readonly_when=lambda sale: When(sale.total > 0, sale.number)
    )

    number: int = 0
    total: int = 0


tables = registry()
map_aggregates(
    tables,
    {
        Sale: template_table.entity_table(
            "sale",
            tables.metadata,
            Column("number", Integer, nullable=False),
            Column("total", Integer, nullable=False),
        )
    },
)
database = DesktopDatabase("main.sqlite3")
scale = desktop_program("scale")

sales = BoundedContext("shop", log_after_execution=False)
sales.add_dependency("repository", Repository(database))
sales.add_dependency("scale", HttpClient("scale", scale.address))


class CommandSell(DataTransferObject):
    number: int
    total: int


class ResponseSell(DataTransferObject):
    sale_id: str
    title: str


@sales.feature(CommandSell)
@rest.post("/sales")
class Sell(Feature):
    repository: Repository

    def execute(self, dto: CommandSell) -> ResponseSell:
        if dto.total > settings.highest_sale:
            raise RuntimeError(f"a sale of {dto.total} is more than this shop has")
        sale = Sale(number=dto.number, total=dto.total)
        self.repository.save(sale)
        return ResponseSell(sale_id=sale.id, title=settings.title)


class ResponseSale(ResponseRecord):
    sale: Sale


class ResponseSales(ResponsePaginatedQuery):
    sales: list[Sale]


class QuerySale(Get[Sale, ResponseSale]): ...


class QuerySales(Search[Sale, ResponseSales]): ...


@sales.feature([QuerySale, QuerySales])
@rest.resource("/sales")
class SaleReads(EntityReads[Sale]): ...


class CommandWeigh(DataTransferObject):
    pass


class ResponseWeigh(DataTransferObject):
    grams: int


@sales.feature(CommandWeigh)
@rest.post("/weights")
class Weigh(Feature):
    """What the scale says now."""

    scale: HttpClient

    def execute(self, dto: CommandWeigh) -> ResponseWeigh:
        answered = self.scale.get("/weight", headers={"authorization": f"Bearer {scale.key}"})
        return ResponseWeigh(grams=answered.json()["grams"])
