"""The database of a customer: a moment is read with its zone, and what was sold is on the disk."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import Column, DateTime, MetaData, Table, select, text

from sincpro_framework.data_layer.orm import Database
from sincpro_framework.entrypoints.desktop import DesktopDatabase
from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    DATA_FOLDER,
)

LA_PAZ = timezone(timedelta(hours=-4))
AT_EIGHT_IN_THE_EVENING = datetime(2026, 1, 9, 20, 0, tzinfo=LA_PAZ)
SALES = Table(
    "sale",
    MetaData(),
    Column("sold_at", DateTime(timezone=True)),
    Column("day_of_the_till", DateTime),
)


@pytest.fixture
def database(monkeypatch, tmp_path):
    """The one a project opens, with a sale in it."""
    monkeypatch.setenv(DATA_FOLDER, str(tmp_path / "José Peña"))
    opened = DesktopDatabase("main.sqlite3")
    SALES.create(opened.engine)
    with opened.engine.begin() as connection:
        connection.execute(
            SALES.insert().values(
                sold_at=AT_EIGHT_IN_THE_EVENING, day_of_the_till=datetime(2026, 1, 9)
            )
        )
    yield opened
    opened.engine.dispose()


def test_a_sale_is_shown_at_the_hour_it_was_made(database, tmp_path):
    """SQLite stores no zone: read without one, a screen in La Paz shows it at midnight."""
    with database.engine.connect() as connection:
        [(sold_at, day_of_the_till)] = connection.execute(select(SALES))
        stored = connection.scalar(text("select sold_at from sale"))
        found = connection.scalar(
            select(SALES.c.sold_at).where(SALES.c.sold_at == AT_EIGHT_IN_THE_EVENING)
        )

    assert (sold_at, sold_at.tzinfo) == (AT_EIGHT_IN_THE_EVENING, UTC)
    assert found == AT_EIGHT_IN_THE_EVENING
    assert stored == "2026-01-10 00:00:00.000000", "written as every `Database` writes it"
    assert day_of_the_till == datetime(2026, 1, 9), "one declared with no zone has none"
    assert (tmp_path / "José Peña/main.sqlite3").exists()


def test_the_other_databases_of_the_process_are_as_they_were(database, tmp_path):
    """What a customer's machine needs is not said to a service, nor to its tests."""
    other = Database(f"sqlite:///{tmp_path / 'José Peña/main.sqlite3'}")

    with other.engine.connect() as connection:
        read = connection.scalar(select(SALES.c.sold_at))
    other.engine.dispose()

    assert read == datetime(2026, 1, 10, 0, 0), "with no zone, as SQLAlchemy reads it"


def test_what_was_sold_is_on_the_disk(database):
    """macOS leaves it for later when it is not told, and a cut of the power would lose the last
    sales. A new file, as the one of a test, does not wait for that."""
    asked = ("PRAGMA synchronous", "PRAGMA fullfsync")
    full, on, off = 2, 1, 0
    with database.engine.connect() as connection:
        assert [connection.exec_driver_sql(one).scalar() for one in asked] == [full, off]
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
    database.engine.dispose()

    with database.engine.connect() as connection:
        assert [connection.exec_driver_sql(one).scalar() for one in asked] == [full, on]


def test_it_takes_the_options_of_every_database(monkeypatch, tmp_path):
    monkeypatch.setenv(DATA_FOLDER, str(tmp_path))
    strict = DesktopDatabase("main.sqlite3", enforce_foreign_keys=True)

    with strict.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    strict.engine.dispose()
