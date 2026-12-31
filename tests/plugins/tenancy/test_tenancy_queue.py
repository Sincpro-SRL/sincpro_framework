"""A message that carries its company, on a queue of this system's own services.

The cron of billing publishes a dunning per company: the message names `tenant_id=acme` and no
user — nobody made the request, a clock did. The consumer validates tenants against memberships.

- Untrusted (the default), the message is a caller's word: a call with no user is a member of no
  company, so it is refused — and the refusal names the option that fits.
- `QueueOptions(trust_context=True)`, the message is the producer's word: the consumer works in
  acme, checked only against the catalog — with auth on that bus too, which drops what an
  unsigned caller names.
- A message an identity signed is judged by that identity, trusted queue or not: one signed for
  tenant bo never acts in the acme it carries.
"""

import asyncio
import json
from typing import Any

from faststream import Context, StreamMessage
from faststream.kafka import KafkaBroker, TestKafkaBroker

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.entrypoints import QueueGateway, queue
from sincpro_framework.entrypoints.adapters.queue import DEAD_LETTER_KIND, QueueOptions
from sincpro_framework.event_driven import Envelope
from sincpro_framework.plugins.auth import AccessControl, HexDigest, Permission
from sincpro_framework.plugins.auth.client import OutgoingRequest
from sincpro_framework.plugins.auth.client.adapters.request_signer import RequestSigner
from sincpro_framework.plugins.auth.server.adapters.webhook_signatures import (
    SignatureProvider,
)
from sincpro_framework.plugins.tenancy import Tenancy
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)

CHANNEL = "billing.dunning"


class CommandDun(DataTransferObject):
    customer: str


class Can(Permission):
    DUN = "billing.dun"


SECRET = "whsec-billing"


def signed_for(tenant: str) -> AccessControl:
    """Auth on the consumer: messages signed with billing's secret are `service:billing` of
    `tenant`, allowed to dun."""
    return AccessControl[Can](
        providers=[
            SignatureProvider(
                {"2026-11": SECRET},
                HexDigest("x-signature"),
                subject="service:billing",
                tenant=tenant,
                permissions={Can.DUN},
            )
        ]
    )


def dunning(ran: list[str | None], access: AccessControl | None) -> BoundedContext:
    bus = BoundedContext("tenancy-queue", log_after_execution=False)
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}),
        catalog=InMemoryTenantCatalog.of("acme", "globex"),
    )
    tenancy.on(bus)

    @bus.feature(CommandDun)
    @queue.consumes(CHANNEL)
    @tenancy.required
    class Dun(Feature):
        def execute(self, dto: CommandDun) -> None:
            ran.append(self.tenancy.active)

    if access is not None:
        access.on(bus)
    return bus


def deliver(
    options: QueueOptions | None = None,
    access: AccessControl | None = None,
    signed: bool = False,
) -> tuple[list, list]:
    """One message published by the cron for acme — no user, signed or not — and what came of
    it: what the consumer ran, what was dead-lettered."""
    ran: list[str | None] = []
    dead: list[dict[str, str]] = []
    broker = KafkaBroker()
    QueueGateway(broker, [dunning(ran, access)], options=options).build()

    @broker.subscriber(f"{CHANNEL}.dlq")
    async def dead_letters(message: StreamMessage[Any] = Context("message")) -> None:
        dead.append(dict(message.headers))

    command = CommandDun(customer="c-7")
    body = command.model_dump_json().encode()
    headers = {
        **Envelope.headers_for(command, source="urn:svc:billing-cron", id="m-1"),
        "sincpro-context": json.dumps({"tenant_id": "acme"}),
    }
    if signed:
        headers |= RequestSigner(SECRET, HexDigest("x-signature")).headers_for(
            OutgoingRequest(url="queue://billing", body=body)
        )

    async def scenario() -> None:
        async with TestKafkaBroker(broker) as connected:
            await connected.publish(body, CHANNEL, headers=headers)

    asyncio.run(scenario())
    return ran, dead


def test_a_message_with_no_user_is_a_caller_of_no_company_by_default():
    ran, dead = deliver()

    assert ran == []
    assert dead[0][DEAD_LETTER_KIND] == "permission_denied"


def test_a_trusted_queue_works_in_the_company_the_message_carries():
    ran, dead = deliver(QueueOptions(trust_context=True))

    assert ran == ["acme"]
    assert dead == []


def test_a_trusted_queue_keeps_the_company_with_auth_on_the_bus():
    assert deliver(access=AccessControl[Can]())[0] == []
    assert deliver(QueueOptions(trust_context=True), access=AccessControl[Can]())[0] == [
        "acme"
    ]


def test_a_signed_message_is_judged_by_its_identity_even_on_a_trusted_queue():
    ran, dead = deliver(
        QueueOptions(trust_context=True), access=signed_for("bo"), signed=True
    )

    assert ran == []
    assert dead[0][DEAD_LETTER_KIND] == "permission_denied"


def test_the_refusal_names_the_option_that_fits():
    from sincpro_framework.context import EntrypointKind
    from sincpro_framework.plugins.tenancy import TenantNotAllowed

    ran: list[str | None] = []
    bus = dunning(ran, access=None)
    with bus.context({"tenant_id": "acme"}, kind=EntrypointKind.QUEUE):
        try:
            bus(CommandDun(customer="c-7"))
        except TenantNotAllowed as refusal:
            assert "QueueOptions(trust_context=True)" in str(refusal)
        else:
            raise AssertionError("a message with no user named acme and was not refused")
