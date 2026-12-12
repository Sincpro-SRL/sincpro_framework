"""Bind a bounded context's repository to its model classes during execution."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sincpro_framework.common.units import current_units_of_work
from sincpro_framework.common.units.unit_of_work import ExecutionOwner, execution_owner

if TYPE_CHECKING:
    from sincpro_framework.ddd.repositories.repository import IRepository


@dataclass
class ModelRepositoryBinding:
    repository: "IRepository | None"
    model_base: type | None
    owner: ExecutionOwner = field(default_factory=execution_owner)


_model_repository_binding: ContextVar[ModelRepositoryBinding | None] = ContextVar(
    "sincpro_model_repository_binding", default=None
)


def repository_for_model(model: type) -> "IRepository | None":
    binding = _model_repository_binding.get()
    if binding is None:
        unit = next(current_units_of_work(), None)
        return unit.repository if unit is not None else None
    if binding.repository is None or binding.owner != execution_owner():
        return None
    if binding.model_base is None or not issubclass(model, binding.model_base):
        return None

    for unit in current_units_of_work():
        if unit.repository._guard is binding.repository:
            return unit.repository
    return binding.repository


@contextmanager
def bind_model_repository(
    repository: "IRepository | None", model_base: type | None
) -> Iterator[None]:
    binding = ModelRepositoryBinding(repository, model_base)
    token = _model_repository_binding.set(binding)
    try:
        yield
    finally:
        # Copied execution contexts can still reference this binding after the Feature exits.
        binding.repository = None
        _model_repository_binding.reset(token)
