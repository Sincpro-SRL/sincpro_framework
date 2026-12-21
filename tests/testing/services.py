"""Two services of one system, each its own process with its own database — what a `TestSystem`
is tested against.

    members   registers a member (REST) and opens their account on billing, which it reaches
              as a context hosted by the other process (`billing.hosted_by(...)`)
    billing   keeps the account and the fact that it opened (`AccountOpened`, in its event
              table) in one transaction, and publishes the fact once committed when a broker
              is named

billing is written as a service is: `billing_production_app` is what production runs, and
`billing_testing_app` — its testing entrypoint — adds the testing routes and what billing
exposes to its tests. The process runs the testing entrypoint, told where by the environment:
`SINCPRO_TEST_TARGET`, the database URL, the other service's address.

    python -m tests.testing.services members <port>     MEMBERS_DATABASE, BILLING_ADDRESS
    python -m tests.testing.services billing <port>     BILLING_DATABASE, [SINCPRO_TEST_BROKER]
"""

import os
import sys
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Column, Text
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import StoreSection
from sincpro_framework.data_layer.orm import (
    Database,
    map_aggregates,
    map_events,
    template_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import DeliverableEventMixin, DomainEvent
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.entrypoints.entrypoint.decorators import rest
from sincpro_framework.testing import Seeds, TestDatabase, TestEnvironment

# ---------------------------------------------------------------------------------------------
# billing
# ---------------------------------------------------------------------------------------------


@dataclass
class Account(Entity):
    member_name: str = ""


@dataclass(kw_only=True)
class BillingEvent(DomainEvent):
    """Every event of billing: its one event table."""

    name = "billing.event"


@dataclass(kw_only=True)
class AccountOpened(DeliverableEventMixin, BillingEvent):
    name = "billing.account.v1.opened"
    member_name: str = ""


billing_mapper = registry()
account_table = entity_table("account", billing_mapper.metadata, Column("member_name", Text))
billing_events_table = template_table.event_table("billing_events", billing_mapper.metadata)
map_aggregates(billing_mapper, {Account: account_table})
map_events(billing_mapper, BillingEvent, billing_events_table)


class CommandOpenAccount(DataTransferObject):
    member_name: str


class ResponseOpenAccount(DataTransferObject):
    account_id: str


def billing_context() -> UseFramework:
    """The context as both processes know it: billing runs its features, members only
    executes its commands on it."""
    return UseFramework("billing", log_after_execution=False)


class Notifier:
    """billing's adapter to the outside world: the welcome it sends a new member — kept, as a
    mail server would."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def welcome(self, member_name: str) -> None:
        self.sent.append(member_name)


def billing_service(
    database: Database, publisher: Any = None
) -> tuple[UseFramework, Repository]:
    billing = billing_context()
    repository = Repository(database, publish_on_commit=publisher)
    billing.add_dependency("repository", repository)
    billing.add_dependency("notifier", Notifier())

    @billing.feature(CommandOpenAccount)
    class OpenAccount(Feature):
        repository: Repository
        notifier: Notifier

        def execute(self, dto: CommandOpenAccount) -> ResponseOpenAccount:
            account = Account(member_name=dto.member_name)
            with self.repository.context() as unit:
                unit.save(account)
                unit.save([AccountOpened(entity_id=account.id, member_name=dto.member_name)])
            self.notifier.welcome(member_name=dto.member_name)
            return ResponseOpenAccount(account_id=account.id)

    return billing, repository


# ---------------------------------------------------------------------------------------------
# members
# ---------------------------------------------------------------------------------------------


@dataclass
class Member(Entity):
    name: str = ""
    account_id: str = ""


members_mapper = registry()
member_table = entity_table(
    "member", members_mapper.metadata, Column("name", Text), Column("account_id", Text)
)
map_aggregates(members_mapper, {Member: member_table})


class CommandRegisterMember(DataTransferObject):
    name: str


class ResponseRegisterMember(DataTransferObject):
    member_id: str
    account_id: str


def members_service(database: Database, billing: UseFramework) -> UseFramework:
    members = UseFramework("members", log_after_execution=False)
    members.add_dependency("repository", Repository(database))

    @members.feature(CommandRegisterMember)
    @rest.post("/members")
    class RegisterMember(Feature):
        repository: Repository

        def execute(self, dto: CommandRegisterMember) -> ResponseRegisterMember:
            opened = billing(CommandOpenAccount(member_name=dto.name), ResponseOpenAccount)
            member = Member(name=dto.name, account_id=opened.account_id)
            self.repository.save(member)
            return ResponseRegisterMember(member_id=member.id, account_id=opened.account_id)

    return members


# ---------------------------------------------------------------------------------------------
# the processes
# ---------------------------------------------------------------------------------------------


def billing_production_app() -> tuple[Any, UseFramework, Database]:
    """billing as production runs it: its REST routes and its host route — nothing of the
    testing layer."""
    from sincpro_framework.entrypoints import FastApiGateway
    from sincpro_framework.remote_execution.entrypoint.http import open_host_routes

    database = Database(os.environ["BILLING_DATABASE"])
    publisher = None
    if os.environ.get("SINCPRO_TEST_BROKER"):
        from faststream.redis import RedisBroker

        from sincpro_framework.event_driven import Publisher
        from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue

        queue = FastStreamQueue(RedisBroker(os.environ["SINCPRO_TEST_BROKER"])).start()
        publisher = Publisher(queue)
    billing, _ = billing_service(database, publisher)
    app = FastApiGateway([billing]).app()
    app.router.routes.extend(open_host_routes([billing]))
    return app, billing, database


def billing_testing_app() -> Any:
    """billing's testing entrypoint: the production app, and what billing exposes to the tests
    that drive it from outside — its notifier watched, its accounts readable, a probe of what
    the notifier sent."""
    from sincpro_framework.testing import TestExposure, testing_routes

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


def members_app() -> Any:
    from sincpro_framework.entrypoints import FastApiGateway
    from sincpro_framework.testing import testing_routes

    database = Database(os.environ["MEMBERS_DATABASE"])
    billing = billing_context()
    billing.hosted_by(os.environ["BILLING_ADDRESS"])
    members = members_service(database, billing)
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
    app = FastApiGateway([members]).app()
    app.include_router(testing_routes(environment))
    return app


if __name__ == "__main__":
    import uvicorn

    service, port = sys.argv[1], int(sys.argv[2])
    application = billing_testing_app() if service == "billing" else members_app()
    uvicorn.run(application, host="127.0.0.1", port=port, log_level="warning")
