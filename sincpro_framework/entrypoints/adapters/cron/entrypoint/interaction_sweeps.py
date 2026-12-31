"""The sweep a project cannot forget: one cron per interaction a bus registered.

    gateway = CronGateway([cron_payments, interaction_sweeps(sales)])

Each tick runs `Class.sweep(billing)`: what expired is released as its owner, and the timers due
fire. A `CronRuns` the replicas share runs each tick once.
"""

from datetime import timedelta
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.entrypoints.adapters.cron.domain.cron import Cron, Tick
from sincpro_framework.entrypoints.adapters.cron.entrypoint.registry import Crons
from sincpro_framework.interactions.entrypoint.interaction import Interaction
from sincpro_framework.interactions.entrypoint.problems import registered


def interaction_sweeps(
    bounded_context: BoundedContext, every: timedelta = timedelta(minutes=1)
) -> Crons[Any]:
    """A cron registry with one cron per interaction `bounded_context` registered, each sweeping
    it `every` — named `<bounded context>.<Class>.sweep` in runs, logs and status."""
    crons: Crons[Any] = Crons(f"{bounded_context.name}-interactions")
    for interaction in registered(bounded_context):

        def run(self: Cron, tick: Tick, swept: type[Interaction[Any]] = interaction) -> None:
            swept.sweep(bounded_context)

        sweeping = type(f"Sweep{interaction.__name__}", (Cron,), {"run": run})
        crons.cron(every=every, name=f"{bounded_context.name}.{interaction.__name__}.sweep")(
            sweeping
        )
    return crons
