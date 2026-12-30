"""Every tenant — the use case of running the same work once per tenant, each in its own tenant
context: a cron's work for every customer (spatie's `eachCurrent`).

    each(resolution, run, ["acme", "globex"])   ->  {"acme": …, "globex": …}

A tenant that fails never stops the others; every failure is raised together at the end. With
`concurrency`, that many tenants run at once — each on a thread handed the context.
"""

from collections.abc import Callable, Iterable
from concurrent.futures import as_completed
from typing import Any

from sincpro_framework.context import ContextExecutor
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.catalog import TenantStatus
from sincpro_framework.plugins.tenancy.services.resolution import Resolution
from sincpro_framework.plugins.tenancy.services.switching import working_in
from sincpro_framework.sincpro_logger import logger


def tenants_to_run(
    resolution: Resolution, tenants: Iterable[str] | None, status: TenantStatus
) -> list[str]:
    """The tenants named — each once, in the order named — or every one of the catalog in
    `status`."""
    if tenants is not None:
        return list(dict.fromkeys(tenants))
    if resolution.catalog is None:
        raise exceptions.TenantRequired(
            "each tenant needs a catalog to list them — Tenancy(catalog=...)"
        )
    return resolution.catalog.ids(status)


def _run_in(
    resolution: Resolution, run: Callable[[], Any], tenant: str, status: TenantStatus
) -> Any:
    with working_in(resolution, [tenant], tenant, status=status):
        return run()


def _noted(failure: Exception, tenant: str) -> Exception:
    """A tenant's failure, logged and noted with its tenant — called while it is handled."""
    logger.exception("a tenant's run failed", tenant=tenant)
    failure.add_note(f"tenant {tenant!r}")
    return failure


def ran(
    resolution: Resolution,
    run: Callable[[], Any],
    tenants: Iterable[str] | None = None,
    concurrency: int = 1,
    status: TenantStatus = TenantStatus.ACTIVE,
) -> tuple[dict[str, Any], dict[str, Exception]]:
    """`run` once per tenant — the ones named, or the catalog's in `status` —, each in its own
    tenant context: what each answered, in the order named, and what stopped each one that
    failed — entering it included —, logged as it ended and noted with its tenant. A
    `ProgrammingError` is the code's, the same in every tenant: no tenant starts after it, and it
    is raised once the ones running ended.

        ran(resolution, run, ["acme", "globex"])
            ->  ({"acme": …}, {"globex": TimeoutError(...)})

    Context: one at a time runs on the caller's thread — inside its unit of work, if one is
    open, all of it committed or undone together. `concurrency` above one runs that many on
    threads handed the context, each tenant in a transaction of its own, outside any the caller
    opened: what the caller's unit locked, they wait for — run them outside it.
    """
    names = tenants_to_run(resolution, tenants, status)
    answers: dict[str, Any] = {}
    failures: dict[str, Exception] = {}
    if concurrency <= 1:
        for one in names:
            try:
                answers[one] = _run_in(resolution, run, one, status)
            except exceptions.ProgrammingError:
                raise
            except Exception as failure:
                failures[one] = _noted(failure, one)
    else:
        stopped: exceptions.ProgrammingError | None = None
        with ContextExecutor(max_workers=concurrency) as pool:
            running = {
                pool.submit(_run_in, resolution, run, one, status): one for one in names
            }
            for ended in as_completed(running):
                if ended.cancelled():
                    continue
                try:
                    answers[running[ended]] = ended.result()
                except exceptions.ProgrammingError as error:
                    stopped = stopped or error
                    for pending in running:
                        pending.cancel()
                except Exception as failure:
                    failures[running[ended]] = _noted(failure, running[ended])
        if stopped is not None:
            raise stopped
    return {one: answers[one] for one in names if one in answers}, failures


def each(
    resolution: Resolution,
    run: Callable[[], Any],
    tenants: Iterable[str] | None = None,
    concurrency: int = 1,
    status: TenantStatus = TenantStatus.ACTIVE,
) -> dict[str, Any]:
    """`run` once per tenant, as `ran` runs it: `{tenant: answer}` in the order named — every
    failure raised at the end as an `ExceptionGroup`, each noted with its tenant."""
    answers, failures = ran(resolution, run, tenants, concurrency, status)
    if failures:
        raise ExceptionGroup(f"{len(failures)} tenant(s) failed", list(failures.values()))
    return answers
