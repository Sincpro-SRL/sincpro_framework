"""Read a built bounded context's registries and describe them.

Single place that knows the bus's internal shape (feature_bus.feature_registry,
app_service_bus.app_service_registry, dto_registry) and how to describe a
registered Feature/ApplicationService/DTO. entrypoints builds on this same
metadata; it never reaches into FrameworkBus or resolves docstrings on its
own. A reference to a context hosted elsewhere is never built, so it is
described from its registrations — the classes, no instance, no interceptor
(they run where the context is hosted).
"""

import inspect
from collections.abc import Mapping
from typing import Any, get_args, get_origin, get_type_hints

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.bus import FrameworkBus
from sincpro_framework.bus_pipeline.interceptors.interceptor import InterceptorCall
from sincpro_framework.common.naming import qualified_name
from sincpro_framework.ddd.reads.reads import named_in_type
from sincpro_framework.interactions import Interaction
from sincpro_framework.introspection.entity_tags import entities_of
from sincpro_framework.sincpro_abstractions import (
    ApplicationService,
    DataTransferObject,
    Feature,
)

NOT_BUILT = "Framework must be built before introspection"

type DtoName = str
"""The name of a DTO's class: `CommandIssueInvoice`."""
type AnyClass = type
"""Any class. The two descriptions have a field named `type`, which hides the builtin from the
fields declared after it."""


def _own_docstring(cls: type) -> str | None:
    """Docstring declared on this class, not inherited from a base class."""
    raw = cls.__dict__.get("__doc__")
    if raw and str(raw).strip():
        return inspect.cleandoc(raw)
    return None


class FeatureOrAppServiceMetadata(DataTransferObject):
    """One Feature or ApplicationService registered on the bus.

    `dto` is a plain `type`, not `type[DataTransferObject]`: the bus's own
    `TypeDTO` admits a dataclass, and introspection describes what is registered
    rather than refusing it.

    `response` is what `execute` declares it answers — a DTO, a dataclass, an
    `Entity`, `list[...]`, or `None` when nothing is declared. It is an
    annotation, not necessarily a class, so consumers schema it through
    Pydantic rather than reading `__name__` off it.
    """

    name: DtoName
    type: AnyClass
    instance: Feature | ApplicationService | None
    """`None` for a reference — nothing of a context hosted elsewhere is built here."""
    dto: AnyClass
    description: str
    response: Any | None = None
    interceptors: tuple[str, ...] = ()
    """What wraps it, outermost first, as `module.function`."""
    replaces: tuple[str, ...] = ()
    """The handlers it replaced, oldest first, as `module.Class` — empty for the core's own."""
    entities: tuple[AnyClass, ...] = ()
    """The entities it concerns (`entity_tags`, or what its DTO names in its type) — a
    category to group it by, nothing more; empty when it belongs to its context alone."""


class DtoMetadata(DataTransferObject):
    """One DTO registered on the bus, as a Feature or ApplicationService input.

    `type` is a plain `type` for the same reason `FeatureOrAppServiceMetadata.dto` is.
    """

    name: DtoName
    type: type
    description: str | None


def built_bus(framework_instance: BoundedContext) -> FrameworkBus:
    """The generation answering now — brought up to date first, when something was registered
    after it was built.

        built_bus(billing)    # built, then a feature registered  ->  the bus rebuilt with it
        built_bus(fresh_bus)  # never built
            ->  raises ValueError("Framework must be built before introspection")

    Context: introspection never builds a bus nobody built — it only catches one up.
    """
    if not framework_instance.was_initialized or framework_instance.bus is None:
        raise ValueError(NOT_BUILT)
    framework_instance.build_root_bus()
    assert framework_instance.bus is not None
    return framework_instance.bus


def _resolve_description(feature_or_app_type: type, dto_type: type, dto_name: DtoName) -> str:
    """Pick a description without inheriting the Feature/ApplicationService base essay.

    1. Prefer the Feature/ApplicationService class's own docstring.
    2. Else the execute method's own docstring.
    3. Else the input DTO's own docstring.
    4. Final: the DTO class name.
    """
    execute = feature_or_app_type.__dict__.get("execute")
    execute_doc = (
        inspect.cleandoc(execute.__doc__) if execute is not None and execute.__doc__ else None
    )
    return (
        _own_docstring(feature_or_app_type)
        or execute_doc
        or _own_docstring(dto_type)
        or dto_name
    )


def _resolve_response(feature_or_app_type: type, dto_type: type) -> Any | None:
    """What this Feature/ApplicationService says it answers to `dto_type`.

    The bus never stores it — `execute(dto, return_type)`'s `return_type` is a
    typing hint for the caller, discarded at runtime — so it is read off the
    declarations.

    0. An `Interaction`'s operation answers the model its declaration made for it.
    1. Nothing, when the DTO says so in its type: a framework DTO that names its
       entity alone (`Delete[Banner]`) answers nothing, whichever Feature answers it.
    2. Else the execute method's own return annotation.
    3. Else the second parameter of `Feature[Dto, Response, Ctx]`, for a class
       that types the generic but not the method.
    4. Final: None. An undeclared response publishes no result schema, instead of
       a wrong one.
    """
    if issubclass(feature_or_app_type, Interaction):
        return feature_or_app_type.declaration.steps[dto_type].answer
    named = named_in_type(dto_type)
    if named is not None and named[1] is type(None):
        return type(None)
    execute = feature_or_app_type.__dict__.get("execute")
    if execute is not None:
        try:
            hints = get_type_hints(execute)
        except Exception:
            hints = {}
        if "return" in hints:
            return hints["return"]
    for base in getattr(feature_or_app_type, "__orig_bases__", ()):
        if get_origin(base) not in (Feature, ApplicationService):
            continue
        args = get_args(base)
        if len(args) >= 2:
            return args[1]
    return None


def response_of(handler: type, command: type) -> Any | None:
    """What `handler` says it answers to `command`, read off its declarations — never built:
    `type(None)` when it answers nothing, `None` when it does not say.

        response_of(IssueInvoice, CommandIssueInvoice)   ->  ResponseIssueInvoice
        response_of(InvoiceReads, QueryGetInvoice)       ->  ResponseInvoice   # Get[Invoice, …]
        response_of(InvoiceReads, CommandMarkPaid)       ->  ResponseMarkPaid
            # def mark_paid(self, dto: CommandMarkPaid) -> ResponseMarkPaid

    1. What `execute` or the class's generic declares (`_resolve_response`).
    2. Else the response its DTO names in its type (`Get[Invoice, ResponseInvoice]`).
    3. Else the return annotation of the method of the class that takes `command` — how an
       `EntityReads` answers each of its operations.
    Final: `None` when nothing says.
    """
    declared = _resolve_response(handler, command)
    if declared is not None:
        return declared
    named = named_in_type(command)
    if named is not None:
        return named[1]
    for klass in handler.__mro__:
        for member in vars(klass).values():
            if not callable(member) or isinstance(member, type):
                continue
            try:
                hints = get_type_hints(member)
            except Exception:
                continue
            taken = [one for key, one in hints.items() if key != "return"]
            if taken and taken[0] is command and "return" in hints:
                return hints["return"]
    return None


def _describe_all(
    registry: Mapping[type, Feature | ApplicationService | type],
    interceptors: Mapping[type, tuple[InterceptorCall, ...]],
    replacements: Mapping[type, tuple[str, ...]],
) -> dict[DtoName, FeatureOrAppServiceMetadata]:
    """Each handler described — an instance of a built bus, or the class a reference
    registered."""
    metadata: dict[DtoName, FeatureOrAppServiceMetadata] = {}
    for dto_type, handler in registry.items():
        name = dto_type.__name__
        instance = None if isinstance(handler, type) else handler
        feature_or_app_type = handler if isinstance(handler, type) else type(handler)
        metadata[name] = FeatureOrAppServiceMetadata(
            name=name,
            type=feature_or_app_type,
            instance=instance,
            dto=dto_type,
            description=_resolve_description(feature_or_app_type, dto_type, name),
            response=_resolve_response(feature_or_app_type, dto_type),
            interceptors=tuple(qualified_name(one) for one in interceptors.get(dto_type, ())),
            replaces=replacements.get(dto_type, ()),
            entities=entities_of(feature_or_app_type, dto_type),
        )
    return metadata


def _registered(
    framework_instance: BoundedContext, classes: Mapping[type, type]
) -> dict[DtoName, FeatureOrAppServiceMetadata]:
    """A reference's handlers described from what was registered — never built."""
    replacements = {
        dto_type: framework_instance.replaced_for(dto_type) for dto_type in classes
    }
    return _describe_all(classes, {}, replacements)


def features(
    framework_instance: BoundedContext,
) -> dict[DtoName, FeatureOrAppServiceMetadata]:
    """Feature registry keyed by DTO name, described.

        features(billing)
            ->  {"CommandIssueInvoice": FeatureOrAppServiceMetadata(
                     name="CommandIssueInvoice", type=IssueInvoice, instance=<IssueInvoice>,
                     response=ResponseInvoice, interceptors=("…guard",), replaces=()), …}
        features(billing_reference)   ->  the same, `instance=None`, no interceptors

    Context: a reference is described from what was registered and never built; any other
    bus from the generation answering now.
    """
    if framework_instance.is_reference:
        return _registered(framework_instance, framework_instance.feature_handlers())
    bus = built_bus(framework_instance)
    feature_bus = bus.feature_bus
    return _describe_all(
        feature_bus.feature_registry, feature_bus.interceptors, feature_bus.replacements
    )


def app_services(
    framework_instance: BoundedContext,
) -> dict[DtoName, FeatureOrAppServiceMetadata]:
    """ApplicationService registry keyed by DTO name, described.

        app_services(billing)
            ->  {"CommandCloseMonth": FeatureOrAppServiceMetadata(name="CommandCloseMonth",
                     type=CloseMonth, instance=<CloseMonth>, …), …}
        app_services(billing_reference)   ->  the same, `instance=None`, no interceptors

    Context: as `features` — a reference never built, any other bus as it answers now.
    """
    if framework_instance.is_reference:
        return _registered(framework_instance, framework_instance.app_service_handlers())
    bus = built_bus(framework_instance)
    app_service_bus = bus.app_service_bus
    return _describe_all(
        app_service_bus.app_service_registry,
        app_service_bus.interceptors,
        app_service_bus.replacements,
    )


def dtos(framework_instance: BoundedContext) -> dict[DtoName, DtoMetadata]:
    """DTO classes keyed by name, feature and application service DTOs both included."""
    return {
        name: DtoMetadata(name=name, type=dto_type, description=_own_docstring(dto_type))
        for name, dto_type in framework_instance.dto_registry.items()
    }


def describe(
    framework_instance: BoundedContext, command: type
) -> FeatureOrAppServiceMetadata:
    """What answers `command` on this bus: the handler that runs, what it replaced, and the
    interceptors around it.

        describe(billing, CommandIssueInvoice)
            ->  FeatureOrAppServiceMetadata(name="CommandIssueInvoice", type=IssueInvoiceV2,
                    replaces=("billing.IssueInvoice",), interceptors=(…), …)
        describe(billing, CommandPayroll)
            ->  raises KeyError("nothing on 'billing' answers CommandPayroll")

    Context: looked up by the Command's class name, Features and ApplicationServices alike —
    an ApplicationService wins over a Feature of the same name.
    """
    name = command.__name__
    answered = {**features(framework_instance), **app_services(framework_instance)}
    if name not in answered:
        raise KeyError(f"nothing on '{framework_instance.name}' answers {name}")
    return answered[name]
