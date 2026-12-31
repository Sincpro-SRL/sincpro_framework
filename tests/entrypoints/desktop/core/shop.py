"""A shop as its project writes it, in each of its releases: what an update takes from one to the
next.

    3.5.0   sales with a number
    3.6.0   and their customer
    3.8.0   and where they were made
    4.0.0   and their currency
    4.1.0   the release that was never ready: its step fails half-way
"""

import shutil
import sqlite3
from pathlib import Path

from sqlalchemy import Column, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.migrations import BoundedContextMigrations, Migrations
from sincpro_framework.data_layer.orm import Database, template_table
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders

NEW_COLUMNS = {
    "3.5.0": None,
    "3.6.0": "customer",
    "3.8.0": "place",
    "4.0.0": "currency",
    "4.1.0": "broken",
}
RELEASES = list(NEW_COLUMNS)
SALES = 300
END_OF_BODY = "    # ### end Alembic commands ###\n"


class ShopRelease:
    """The migrations of one release of the shop, over the data of one installation."""

    def __init__(self, release: str, folder: Path, data: Path) -> None:
        columns = [
            Column(NEW_COLUMNS[one], Text)
            for one in RELEASES[1 : RELEASES.index(release) + 1]
        ]
        tables = registry()
        template_table.entity_table(
            "sale", tables.metadata, Column("number", Integer, nullable=False), *columns
        )
        self.version = release
        self.folders = DesktopFolders(data=data)
        self.database = Database(f"sqlite:///{self.folders.database('main.sqlite3')}")
        shop = BoundedContextMigrations("shop", folder / release)
        shop.store("main", AlembicEngine(tables.metadata, self.database))
        self.migrations = Migrations([shop])

    def close(self) -> None:
        self.database.engine.dispose()


def write_releases(folder: Path) -> None:
    """The steps of every release, each release with those of the ones before it: a step also fills
    its column, a hundred rows at a time, as one that takes long does."""
    data = folder / "data"
    data.mkdir(parents=True)
    for number, release in enumerate(RELEASES):
        if number:
            shutil.copytree(folder / RELEASES[number - 1], folder / release)
        shop = ShopRelease(release, folder, data)
        step = shop.migrations.revision("shop", "main", f"release {release}")
        body = folder / release / "main" / step.file
        column = NEW_COLUMNS[release]
        if column:
            fills = "".join(
                f"    op.execute(\"update sale set {column} = 'x' || number "
                f'where number between {start} and {start + 99}")\n'
                for start in range(0, SALES, 100)
            )
            fails = "    raise RuntimeError('this step was never ready')\n"
            text = body.read_text().replace(
                END_OF_BODY, fills + (fails if release == "4.1.0" else ""), 1
            )
            body.write_text(text)
            shop.migrations.hash()
        if release != "4.1.0":
            shop.migrations.upgrade()
        shop.close()
    shutil.rmtree(data)


def sell(data: Path, first: int = 0, number: int = SALES) -> None:
    """Sales in the database of an installation, whatever its release."""
    with sqlite3.connect(data / "main.sqlite3") as file:
        file.executemany(
            "insert into sale (id, created_at, version, number) values (?, '2026-01-01', 1, ?)",
            [(f"sale{one}", one) for one in range(first, first + number)],
        )
    file.close()


def content(file: Path) -> list[str]:
    """Everything a database holds, as the statements that write it again."""
    opened = sqlite3.connect(file)
    try:
        return list(opened.iterdump())
    finally:
        opened.close()


def sales_of(data: Path) -> tuple[int, list[str]]:
    """How many sales an installation has, and the columns they have."""
    opened = sqlite3.connect(data / "main.sqlite3")
    try:
        count = opened.execute("select count(*) from sale").fetchone()[0]
        columns = [row[1] for row in opened.execute("pragma table_info(sale)")]
        return count, [name for name in columns if name in NEW_COLUMNS.values()]
    finally:
        opened.close()
