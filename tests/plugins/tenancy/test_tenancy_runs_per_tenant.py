"""Every tenant, run by `self.tenancy.each(run)` and `@tenancy.each_tenant` — what a cron for every
customer counts on:

- a tenant that fails never stops the others; every failure is raised together at the end, each
  noted with its tenant — one at a time and several at once alike;
- a `ProgrammingError` is the code's, the same in every tenant: no tenant starts after it;
- with no catalog there is nobody to run for, and the refusal says what is missing.
"""

import pytest

from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.plugins.tenancy import Tenancy, TenantRequired
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryTenantCatalog


@pytest.fixture
def tenancy() -> Tenancy:
    return Tenancy(catalog=InMemoryTenantCatalog.of("acme", "globex", "initech"))


@pytest.mark.parametrize("concurrency", [1, 3])
def test_a_tenant_that_fails_never_stops_the_others_and_every_failure_comes_back_together(
    tenancy, concurrency
):
    ran: list[str | None] = []

    def run() -> str | None:
        tenant = tenancy.active
        ran.append(tenant)
        if tenant != "globex":
            raise RuntimeError(f"{tenant} is down")
        return tenant

    with pytest.raises(ExceptionGroup) as failed:
        tenancy.each(run, concurrency=concurrency)

    assert sorted(one or "" for one in ran) == ["acme", "globex", "initech"]
    assert sorted(str(one) for one in failed.value.exceptions) == [
        "acme is down",
        "initech is down",
    ]
    assert sorted(one.__notes__[0] for one in failed.value.exceptions) == [
        "tenant 'acme'",
        "tenant 'initech'",
    ]


def test_each_answers_every_tenant_in_the_order_it_was_asked(tenancy):
    assert tenancy.each(lambda: tenancy.active, concurrency=3) == {
        "acme": "acme",
        "globex": "globex",
        "initech": "initech",
    }


def test_a_programming_error_stops_the_tenants_that_have_not_started(tenancy):
    ran: list[str | None] = []

    def run() -> None:
        ran.append(tenancy.active)
        raise ProgrammingError("the code is wrong, the same in every tenant")

    with pytest.raises(ProgrammingError):
        tenancy.each(run)

    assert ran == ["acme"]


def test_with_no_catalog_there_is_nobody_to_run_for_and_the_refusal_says_so():
    with pytest.raises(TenantRequired, match=r"catalog"):
        Tenancy().each(lambda: None)
    assert Tenancy().each(lambda: "named", tenants=["acme"]) == {"acme": "named"}
