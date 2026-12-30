"""The shop on the customer's machine."""

from pathlib import Path

from shop import backups  # noqa: F401  what the screens ask of them
from shop.sales import database, sales, tables

from sincpro_framework.data_layer.migrations import ContextMigrations, Migrations
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)
from sincpro_framework.entrypoints import FastApiGateway
from sincpro_framework.entrypoints.desktop import DesktopApplication

shop_migrations = ContextMigrations("shop", Path(__file__).parent / "shop" / "migrations")
shop_migrations.store("main", AlembicEngine(tables.metadata, database))

gateway = FastApiGateway([sales])
migrations = Migrations([shop_migrations])

application = DesktopApplication(gateway=gateway, migrations=migrations, programs=["scale"])
