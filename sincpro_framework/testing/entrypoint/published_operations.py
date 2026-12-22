"""What a `TestingProxy` publishes of a `TestEnvironment`, operation by operation.

every service     reset, flow, wait_for, broken_invariants, hold, release
its seeds         seeds.a_payment_waiting(member="juan")
its exposures     probes.receipts_uploaded(prefix="2026/")
                  records.payment(id="0192…", relations=[PaymentRelation.MONTHS])
                  stores.cache()
                  simulate.payment_gateway_charge(failure=…, times=2)
"""

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import timedelta
from enum import StrEnum
from functools import partial
from typing import Any

from pydantic import TypeAdapter

from sincpro_framework.common.naming import snake
from sincpro_framework.testing.adapters.stores import TestStore
from sincpro_framework.testing.domain.flows import FlowRecord, FlowStep
from sincpro_framework.testing.domain.holding import Hold
from sincpro_framework.testing.domain.json_values import json_values
from sincpro_framework.testing.domain.messages import StoredEvent
from sincpro_framework.testing.entrypoint.environment import TestEnvironment
from sincpro_framework.testing.entrypoint.exposure import TestExposure
from sincpro_framework.testing.services.publication import TestingContext
from sincpro_framework.testing.services.simulating import MethodSimulation


def publish_every_service_offers(
    context: TestingContext, environment: TestEnvironment, hold: Hold
) -> None:
    """The operations a `RemoteTestEnvironment` calls on any service."""

    # What a step holds — its context, what it logged — may be no JSON: it is written as such.
    def reset() -> None:
        """Every database and store empty, no flow recorded, nothing simulated."""
        environment.reset()

    def flow(correlation_id: str) -> FlowRecord:
        """What each use case of the service did under a correlation."""
        written = json_values(environment.flow(correlation_id))
        return TypeAdapter(FlowRecord).validate_python(written)

    def wait_for(
        use_case: str, correlation_id: str, timeout_seconds: float = 5.0
    ) -> FlowStep:
        """The step of a use case under a correlation, the moment it ends."""
        timeout = timedelta(seconds=timeout_seconds)
        step = environment.wait_for(use_case, correlation_id, timeout)
        return TypeAdapter(FlowStep).validate_python(json_values(step))

    def stored_events(correlation_id: str | None = None) -> list[StoredEvent]:
        """The domain events its databases hold, in the order they were stored — of one
        correlation, or all."""
        written = json_values(environment.stored_events(correlation_id))
        return TypeAdapter(list[StoredEvent]).validate_python(written)

    def broken_invariants() -> dict[str, Any]:
        """Each invariant that does not hold, and what breaks it."""
        return environment.broken_invariants()

    def hold_for(run: str, holder: str, lasts_seconds: float = 300.0) -> None:
        """Keep every other run out until released, or until it lasted without a call."""
        hold.take(run, holder, timedelta(seconds=lasts_seconds))

    def release(run: str) -> None:
        """Let other runs in."""
        hold.release(run)

    hold_for.__name__ = "hold"
    for operation in (
        reset,
        flow,
        wait_for,
        stored_events,
        broken_invariants,
        hold_for,
        release,
    ):
        context.publish_function("", operation)


def _record(
    exposure: TestExposure, entity: str, id: str, relations: Sequence[str] = ()
) -> Any:
    """A record as JSON values, with the relations asked for."""
    return json_values(exposure.record(entity, id, relations))


def _every_record(exposure: TestExposure, entity: str) -> Any:
    """Every record as JSON values."""
    return json_values(exposure.every(entity))


def _publish_exposure(
    context: TestingContext, exposure: TestExposure, placed: Callable[[str, str], str]
) -> None:
    """The records, the stores, the probes and the dependencies of one bounded context; `placed`
    answers what one of them is called in its group."""
    bus = exposure.bus.name
    for probe in exposure.probes.values():
        context.publish_function("probes", probe)
    for entity, (kind, _) in exposure.readable.items():
        arguments: dict[str, tuple[Any, Any]] = {"id": (str, ...)}
        if relations := exposure.relations_of(entity):
            named = StrEnum(f"{entity}Relation", {one: one for one in relations})  # type: ignore[misc]
            named.__doc__ = f"The relations a {entity} is read with."
            arguments["relations"] = (list[named], [])  # type: ignore[valid-type]
        context.publish(
            "records",
            placed("records", snake(entity)),
            partial(_record, exposure, entity),
            arguments,
            kind | None,
            f"The {entity} of an id, as {bus} reads it; nothing when there is none. A relation "
            "that is not named in `relations` is not on it.",
            is_json=True,
        )
        every = f"every_{snake(entity)}"
        if every in map(snake, exposure.readable):
            continue  # an entity of that name is read by it
        context.publish(
            "records",
            f"every_{placed('records', snake(entity))}",
            partial(_every_record, exposure, entity),
            {},
            list[kind],
            f"Every {entity} {bus} holds, without its relations.",
            is_json=True,
        )
    for section in dict.fromkeys(exposure.sections):
        context.publish(
            "stores",
            placed("stores", section.value),
            TestStore(exposure.bus.store(section)).contents,
            {},
            dict[str, Any],
            f"What {bus} holds in its {section.value} store, by key.",
        )
    for dependency in dict.fromkeys(exposure.watched):
        for method, function in exposure.methods(dependency).items():
            simulation = MethodSimulation(
                dependency,
                method,
                function,
                exposure.failures[dependency],
                partial(exposure.simulate, dependency),
            )
            context.publish(
                "simulate",
                placed("simulate", f"{dependency}_{method}"),
                simulation.run,
                simulation.arguments(),
                None,
                f"What {dependency}.{method} of {bus} does from now until the test ends: it "
                "answers `answer`, or raises `failure`, or runs (`call_through`) — after "
                "`delay_seconds`, for `times` calls.",
            )


def _names_of(exposure: TestExposure) -> list[tuple[str, str]]:
    """The group and the name of everything `exposure` offers but its probes, which a project
    names itself."""
    return [
        *(("records", snake(entity)) for entity in exposure.readable),
        *(("stores", section.value) for section in dict.fromkeys(exposure.sections)),
        *(
            ("simulate", f"{dependency}_{method}")
            for dependency in dict.fromkeys(exposure.watched)
            for method in exposure.methods(dependency)
        ),
    ]


def publish_declared(context: TestingContext, environment: TestEnvironment) -> None:
    """What the project declared: its seeds, and what each bounded context exposes. What two bounded
    contexts call the same is qualified by the name of each — `billing_account`,
    `members_account` —, never one of them alone."""
    seeds = environment.seeds

    def seeding(name: str) -> Callable[..., Any]:
        return lambda **arguments: seeds.run(name, arguments)

    for name in seeds.names():
        context.publish_function("seeds", seeds.named(name), seeding(name))
    exposures = environment.exposures.values()
    offered = Counter(name for exposure in exposures for name in _names_of(exposure))
    for exposure in exposures:

        def placed(group: str, member: str, bus: str = exposure.bus.name) -> str:
            return f"{bus}_{member}" if offered[group, member] > 1 else member

        _publish_exposure(context, exposure, placed)
