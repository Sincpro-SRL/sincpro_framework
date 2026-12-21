"""The testing entrypoints of the two services: each production app, and beside it, on a thread and a
port of its own, the testing proxy with what the service lets its tests touch. Told where they run by
the environment: `SINCPRO_TEST_TARGET`, the database URL, the other service's address.

    python -m tests.testing.testing_entrypoints members <port> <testing port>
                                                    MEMBERS_DATABASE, BILLING_ADDRESS
    python -m tests.testing.testing_entrypoints billing <port> <testing port>
                                                    BILLING_DATABASE, [SINCPRO_TEST_BROKER]
"""

import sys
from typing import Any

from sincpro_framework import DataTransferObject
from sincpro_framework.context import StoreSection
from sincpro_framework.testing import (
    Seeds,
    TestDatabase,
    TestEnvironment,
    TestExposure,
    TestingProxy,
)

from .services import (
    Account,
    CommandOpenAccount,
    CommandRegisterMember,
    MailServerDown,
    ResponseOpenAccount,
    ResponseRegisterMember,
    billing_mapper,
    billing_production_app,
    members_mapper,
    members_production_app,
)


class AMember(DataTransferObject):
    """What the seed `a_member` created."""

    member: str
    account: str


def billing_testing(port: int) -> tuple[Any, TestingProxy]:
    """billing's app as production runs it, and its proxy: its notifier watched, its accounts
    readable, a probe of what the notifier sent."""
    app, billing, database = billing_production_app()
    seeds = Seeds()

    @seeds.seed
    def an_account(member_name: str = "Ana") -> ResponseOpenAccount:
        """An account open for a member."""
        return billing(CommandOpenAccount(member_name=member_name), ResponseOpenAccount)

    exposure = TestExposure(billing)
    exposure.watch("notifier", failures=[MailServerDown])
    exposure.records([Account])
    exposure.stores(StoreSection.CACHE)

    @exposure.probe
    def welcomes_sent() -> list[str]:
        """Who the notifier welcomed, in order."""
        return billing.deps.notifier.sent

    environment = TestEnvironment(
        databases=[TestDatabase(database, billing_mapper.metadata)],
        seeds=seeds,
        buses=[billing],
        exposures=[exposure],
    )
    return app, TestingProxy(environment, "billing", port=port)


def members_testing(port: int) -> tuple[Any, TestingProxy]:
    """members' app as production runs it, and its proxy: its seeds."""
    app, members, database = members_production_app()
    seeds = Seeds()

    @seeds.seed
    def a_member(name: str = "María") -> AMember:
        """A member registered, with their account open on billing."""
        created = members(CommandRegisterMember(name=name), ResponseRegisterMember)
        return AMember(member=created.member_id, account=created.account_id)

    environment = TestEnvironment(
        databases=[TestDatabase(database, members_mapper.metadata)],
        seeds=seeds,
        buses=[members],
    )
    return app, TestingProxy(environment, "members", port=port)


if __name__ == "__main__":
    import uvicorn

    service, port, testing_port = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    application, proxy = {"billing": billing_testing, "members": members_testing}[service](
        testing_port
    )
    proxy.start()
    uvicorn.run(application, host="127.0.0.1", port=port, log_level="warning")
