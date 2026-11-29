"""Every tenant — the use case of running the same work once per tenant, each in its own tenant
context: a cron's work for every customer (spatie's `eachCurrent`).

    each(resolution, run, ["acme", "globex"])   ->  {"acme": …, "globex": …}

A tenant that fails never stops the others; every failure is raised together at the end. With
`concurrency`, that many tenants run at once — each on a thread handed the context.
"""

from collections.abc import Callable, Iterable
from typing import Any

from sincpro_framework.context import ContextExecutor
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.tenancy.domain.exceptions import TenantRequired
from sincpro_framework.tenancy.services.resolution import Resolution
from sincpro_framework.tenancy.services.switching import working_in


def tenants_to_run(resolution: Resolution, tenants: Iterable[str] | None) -> list[str]:
    """The tenants named, or every active one of the catalog."""
    if tenants is not None:
        return list(tenants)
    if resolution.catalog is None:
        raise TenantRequired(
            "each tenant needs a catalog to list them — Tenancy(catalog=...)"
        )
    return resolution.catalog.ids()


def _run_in(resolution: Resolution, run: Callable[[], Any], tenant: str) -> Any:
    with working_in(resolution, [tenant], tenant):
        return run()


def _collected(
    names: list[str], answer: Callable[[str], Any], cancel: Callable[[], None]
) -> dict[str, Any]:
    """Each tenant's answer — a failure noted with its tenant and collected, a
    `ProgrammingError` raised at once."""
    answers: dict[str, Any] = {}
    failures: list[Exception] = []
    for one in names:
        try:
            answers[one] = answer(one)
        except ProgrammingError:
            cancel()
            raise
        except Exception as failure:
            logger.exception("a tenant's run failed", tenant=one)
            failure.add_note(f"tenant {one!r}")
            failures.append(failure)
    if failures:
        raise ExceptionGroup(f"{len(failures)} tenant(s) failed", failures)
    return answers


def each(
    resolution: Resolution,
    run: Callable[[], Any],
    tenants: Iterable[str] | None = None,
    concurrency: int = 1,
) -> dict[str, Any]:
    """`run` once per tenant, each in its own tenant context; every failure raised at the end as
    an `ExceptionGroup`, each noted with its tenant. A `ProgrammingError` is the code's, the same
    in every tenant: it stops the run at once.

    Context: one at a time runs on the caller's thread — inside its unit of work, if one is
    open, all of it committed or undone together. `concurrency` above one runs that many on
    threads handed the context, each tenant in a transaction of its own, outside any the caller
    opened: what the caller's unit locked, they wait for — run them outside it.
    """
    names = tenants_to_run(resolution, tenants)
    if concurrency <= 1:
        return _collected(names, lambda one: _run_in(resolution, run, one), lambda: None)
    with ContextExecutor(max_workers=concurrency) as pool:
        running = {one: pool.submit(_run_in, resolution, run, one) for one in names}

        def cancel_pending() -> None:
            for pending in running.values():
                pending.cancel()

        return _collected(names, lambda one: running[one].result(), cancel_pending)
