import abc
from abc import ABC, abstractmethod
from typing import Any, Generic, Type, dataclass_transform, overload, type_check_only

from _typeshed import DataclassInstance
from pydantic import BaseModel, Field, PrivateAttr
from pydantic._internal._model_construction import ModelMetaclass
from typing_extensions import TypeVar

from .bus import FeatureBus

@dataclass_transform(kw_only_default=True, field_specifiers=(Field, PrivateAttr))
class DataTransferObject(BaseModel):
    """What travels between layers — a Command, an answer, a message, a configuration: its fields
    are validated as they come in, and it is written to JSON and read back whole.

        class CommandIssueInvoice(DataTransferObject):
            amount: Decimal

    It is a pydantic model, and pydantic's own options are given where the class is declared:
    `class Filters(DataTransferObject, extra="forbid")` refuses a field it does not have.
    """

@type_check_only
@dataclass_transform(
    kw_only_default=True, frozen_default=True, field_specifiers=(Field, PrivateAttr)
)
class _ImmutableModel(ModelMetaclass):
    """How a type checker learns that a model and every one declared on it are immutable: a field
    is read-only, and one is a dictionary's key. Said nowhere else — a class that inherits
    `frozen=True` does not tell it."""

class ImmutableDataTransferObject(DataTransferObject, metaclass=_ImmutableModel):
    """A `DataTransferObject` that never changes once it is built: assigning to a field is an
    error, two with the same values are equal, and one is a dictionary's key or a member of a
    set. Its subclasses are immutable too.

        class Money(ImmutableDataTransferObject):
            amount: Decimal
            currency: str
    """

class ReadOnly(DataTransferObject): ...

class DryRunnable(DataTransferObject):
    dry_run: bool = ...

class Preview(DataTransferObject):
    text: str
    data: dict[str, Any] = ...

TypeDTO = TypeVar("TypeDTO", bound="DataTransferObject | DataclassInstance", default=Any)
TypeDTOResponse = TypeVar(
    "TypeDTOResponse",
    bound="DataTransferObject | DataclassInstance | list[Any] | dict[str, Any]",
    default=Any,
)
ContextT = TypeVar("ContextT", default=Any)

class Bus(ABC, metaclass=abc.ABCMeta):
    log_after_execution: bool

    @abstractmethod
    @overload
    def execute(
        self, dto: TypeDTO, return_type: Type[TypeDTOResponse]
    ) -> TypeDTOResponse: ...
    @abstractmethod
    @overload
    def execute(self, dto: TypeDTO) -> TypeDTOResponse | None: ...
    def thread_context(self) -> Bus:
        """
        This bus, bound to the context of the calling thread — for a pool the project owns.

        A `ThreadPoolExecutor` hands a worker none of the caller's context: a plain
        `executor.submit(bus.execute, dto)` runs with an empty `self.context`. The bus answered
        runs every `execute` in a copy of the context taken here (`in_context`), whichever
        thread calls it — hand its `.execute` to the executor.

        Call it once per task you submit, not once for a whole batch: a copied context can be
        entered by one thread at a time. `ContextExecutor` takes the copy per task on its own.
        """
        ...

class ContextConsumer:
    @property
    def context(self) -> Any: ...
    def bind_to_framework(self, binder: Any) -> None: ...

class Feature(ABC, Generic[TypeDTO, TypeDTOResponse, ContextT], metaclass=abc.ABCMeta):
    """
    Feature is the first layer of the framework, it is the main abstraction to execute a business logic.

    Features automatically receive injected dependencies as attributes through the framework's
    dependency injection system. These dependencies can be accessed via self.dependency_name.

    Every bounded context wraps it once, in its framework.py, and its Features inherit that base:

        from sincpro_framework import Feature as _Feature

        class Feature(_Feature, DependencyContextType):
            ...                                  # the base of this bounded context

    `self.context` is typed with a third parameter, `Feature[Command, Response, Context]` — the
    parameters are given all three or none.
    """

    context: ContextT

    def __init__(self, *args: Any, **kwargs: Any) -> None: ...
    def bind_to_framework(self, binder: Any) -> None: ...
    @abstractmethod
    def execute(self, dto: TypeDTO) -> TypeDTOResponse | None: ...

    # Note: Injected dependencies become available as attributes at runtime
    # The actual dependency attributes are added dynamically by the framework
    # Custom Feature classes should define typed attributes for IDE support
    def __getattr__(self, name: str) -> Any: ...

class ApplicationService(
    ABC, Generic[TypeDTO, TypeDTOResponse, ContextT], metaclass=abc.ABCMeta
):
    """
    Second layer of the framework, orchestration of features.

    ApplicationServices have access to all injected dependencies (same as Features)
    plus an exclusive feature_bus for executing other Features.

    Every bounded context wraps it once, in its framework.py, as it wraps Feature:

        from sincpro_framework import ApplicationService as _ApplicationService

        class ApplicationService(_ApplicationService, DependencyContextType):
            ...                                  # the base of this bounded context
    """

    context: ContextT
    feature_bus: FeatureBus
    def __init__(self, feature_bus: FeatureBus, *args: Any, **kwargs: Any) -> None: ...
    def bind_to_framework(self, binder: Any) -> None: ...
    @abstractmethod
    def execute(self, dto: TypeDTO) -> TypeDTOResponse | None: ...

    # Note: Injected dependencies become available as attributes at runtime
    # The actual dependency attributes are added dynamically by the framework
    # Custom ApplicationService classes should define typed attributes for IDE support
    def __getattr__(self, name: str) -> Any: ...
