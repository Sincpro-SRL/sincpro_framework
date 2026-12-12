from typing import Any, Callable, Dict, Optional, Tuple, Type, overload

from sincpro_log.logger import LoggerProxy

from .bus_pipeline.incomes.incomes import Incomes
from .bus_pipeline.interceptors.interceptor import InterceptorCall
from .bus_pipeline.outcomes.outcomes import Outcomes
from .context.domain.providers import ContextProvider
from .ddd.repositories.repository import IRepository
from .observability import Observability
from .sincpro_abstractions import (
    ApplicationService,
    Bus,
    DataTransferObject,
    Feature,
    TypeDTO,
    TypeDTOResponse,
)

class FeatureBus(Bus):
    """
    First layer of the framework, atomic features.

    The FeatureBus manages the execution of individual Features and maintains
    a registry mapping DTOs to their corresponding Feature handlers.
    """

    log_after_execution: bool
    feature_registry: Dict[type, Feature]
    interceptors: Dict[type, tuple[InterceptorCall, ...]]
    replacements: Dict[type, tuple[str, ...]]
    handle_error: Optional[Callable[..., Any]]
    logger: LoggerProxy
    observability: Observability
    incomes: Incomes
    outcomes: Outcomes
    new_execution_id: Callable[[], str]
    context_owner: object
    context_providers: list[ContextProvider]

    def __init__(
        self,
        logger_bus: LoggerProxy = ...,
        observability: Observability | None = ...,
        incomes: Incomes | None = ...,
        outcomes: Outcomes | None = ...,
        context_owner: object = ...,
        context_providers: list[ContextProvider] | None = ...,
        new_execution_id: Callable[[], str] | None = ...,
        log_after_execution: bool = ...,
        repository: IRepository | None = ...,
        repository_models: frozenset[type] = ...,
    ) -> None: ...
    def register_feature(self, dto: Type[DataTransferObject], feature: Feature) -> bool:
        """Register a feature handler for a specific DTO type."""
        ...

    @overload
    def execute(self, dto: TypeDTO, return_type: Type[TypeDTOResponse]) -> TypeDTOResponse:
        """Execute a feature with specified return type for better IDE support."""
        ...

    @overload
    def execute(self, dto: TypeDTO) -> TypeDTOResponse | None:
        """Execute a feature without specifying return type."""
        ...

    @overload
    def __call__(self, dto: TypeDTO, return_type: Type[TypeDTOResponse]) -> TypeDTOResponse:
        """Execute a feature, as the root bus is called: `self.feature_bus(dto, Response)`."""
        ...

    @overload
    def __call__(self, dto: TypeDTO) -> TypeDTOResponse | None:
        """Execute a feature without specifying return type."""
        ...

class ApplicationServiceBus(Bus):
    """
    Second layer of the framework, orchestration of features.

    The ApplicationServiceBus manages the execution of ApplicationServices and maintains
    a registry mapping DTOs to their corresponding ApplicationService handlers.
    """

    log_after_execution: bool
    app_service_registry: Dict[type, ApplicationService]
    interceptors: Dict[type, tuple[InterceptorCall, ...]]
    replacements: Dict[type, tuple[str, ...]]
    handle_error: Optional[Callable[..., Any]]
    logger: LoggerProxy
    observability: Observability
    incomes: Incomes
    outcomes: Outcomes
    new_execution_id: Callable[[], str]
    context_owner: object
    context_providers: list[ContextProvider]

    def __init__(
        self,
        logger_bus: LoggerProxy = ...,
        observability: Observability | None = ...,
        incomes: Incomes | None = ...,
        outcomes: Outcomes | None = ...,
        context_owner: object = ...,
        context_providers: list[ContextProvider] | None = ...,
        new_execution_id: Callable[[], str] | None = ...,
        log_after_execution: bool = ...,
        repository: IRepository | None = ...,
        repository_models: frozenset[type] = ...,
    ) -> None: ...
    def register_app_service(
        self, dto: Type[DataTransferObject], app_service: ApplicationService
    ) -> bool:
        """Register an application service handler for a specific DTO type."""
        ...

    @overload
    def execute(self, dto: TypeDTO, return_type: Type[TypeDTOResponse]) -> TypeDTOResponse:
        """Execute an application service with specified return type for better IDE support."""
        ...

    @overload
    def execute(self, dto: TypeDTO) -> TypeDTOResponse | None:
        """Execute an application service without specifying return type."""
        ...

class FrameworkBus(Bus):
    """
    Facade bus to orchestrate the feature bus and app service bus.

    This component contains the following buses:
    - Feature bus: For executing individual Features
    - App service bus: For executing ApplicationServices (which contain the feature bus internally)

    The FrameworkBus automatically routes DTOs to the appropriate handler based on registration.
    """

    log_after_execution: bool
    feature_bus: FeatureBus
    app_service_bus: ApplicationServiceBus
    handle_error: Optional[Callable[..., Any]]
    logger: LoggerProxy
    observability: Observability
    outcomes: Outcomes

    def __init__(
        self,
        feature_bus: FeatureBus,
        app_service_bus: ApplicationServiceBus,
        logger_bus: LoggerProxy = ...,
        observability: Observability | None = ...,
        outcomes: Outcomes | None = ...,
        log_after_execution: bool = ...,
    ) -> None: ...
    @overload
    def execute(self, dto: TypeDTO, return_type: Type[TypeDTOResponse]) -> TypeDTOResponse:
        """
        Execute a DTO with specified return type for better IDE support.

        Automatically routes to either FeatureBus or ApplicationServiceBus
        based on DTO registration.
        """
        ...

    @overload
    def execute(self, dto: TypeDTO) -> TypeDTOResponse | None:
        """
        Execute a DTO without specifying return type.

        Automatically routes to either FeatureBus or ApplicationServiceBus
        based on DTO registration.
        """
        ...
