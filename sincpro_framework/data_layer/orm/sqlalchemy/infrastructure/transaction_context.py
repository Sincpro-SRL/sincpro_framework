"""Find the current SQLAlchemy unit of work for a database."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from sincpro_framework.common.units import current_units_of_work
from sincpro_framework.common.units.unit_of_work import ExecutionOwner, execution_owner
from sincpro_framework.data_layer.orm.sqlalchemy.domain.transaction import Transaction

if TYPE_CHECKING:
    from sincpro_framework.ddd.repositories.repository import IRepository


@dataclass
class SQLAlchemyUnitOfWork:
    database: object
    session: Session
    transaction: Transaction
    repository: "IRepository"
    owner: ExecutionOwner = field(default_factory=execution_owner)
    ended: bool = False


def current_sqlalchemy_unit_of_work(database: object) -> SQLAlchemyUnitOfWork | None:
    for unit in current_units_of_work():
        if isinstance(unit, SQLAlchemyUnitOfWork) and unit.database is database:
            return unit
    return None
