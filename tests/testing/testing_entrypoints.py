"""The testing entrypoints of the two services: each production app, with the testing routes and
what the service exposes to the tests that drive it from outside. Told where they run by the
environment: `SINCPRO_TEST_TARGET`, the database URL, the other service's address.

    python -m tests.testing.testing_entrypoints members <port>   MEMBERS_DATABASE, BILLING_ADDRESS
    python -m tests.testing.testing_entrypoints billing <port>   BILLING_DATABASE, [SINCPRO_TEST_BROKER]
"""

import sys
from typing import Any

from sincpro_framework.context import StoreSection
from sincpro_framework.testing import (
    Seeds,
    TestDatabase,
    TestEnvironment,
    TestExposure,
    testing_routes,
)

from .services import (
    Account,
    CommandRegisterMember,
    ResponseRegisterMember,
    billing_mapper,
    billing_production_app,
    members_mapper,
    members_production_app,
)


def billing_testing_app() -> Any:
    """billing's testing entrypoint: the production app, and what billing exposes to the tests
    that drive it from outside — its notifier watched, its accounts readable, a probe of what
    the notifier sent."""
    app, billing, database = billing_production_app()
    exposure = TestExposure(billing)
    exposure.watch("notifier")
    exposure.records([Account])
    exposure.stores(StoreSection.CACHE)

    @exposure.probe
    def welcomes_sent() -> list[str]:
        """Who the notifier welcomed, in order."""
        return billing.deps.notifier.sent

    environment = TestEnvironment(
        databases=[TestDatabase(database, billing_mapper.metadata)],
        buses=[billing],
        exposures=[exposure],
    )
    environment.prepare()
    app.include_router(testing_routes(environment))
    return app


def members_testing_app() -> Any:
    """members' testing entrypoint: the production app, its seeds and the testing routes."""
    app, members, database = members_production_app()
    seeds = Seeds()

    @seeds.seed
    def one_member() -> dict[str, Any]:
        maria = members(CommandRegisterMember(name="María"), ResponseRegisterMember)
        return {"maria": maria.member_id}

    environment = TestEnvironment(
        databases=[TestDatabase(database, members_mapper.metadata)],
        seeds=seeds,
        buses=[members],
    )
    environment.prepare()
    app.include_router(testing_routes(environment))
    return app


if __name__ == "__main__":
    import uvicorn

    service, port = sys.argv[1], int(sys.argv[2])
    application = billing_testing_app() if service == "billing" else members_testing_app()
    uvicorn.run(application, host="127.0.0.1", port=port, log_level="warning")
