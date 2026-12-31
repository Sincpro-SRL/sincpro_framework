"""A small billing context the recording tests run: paying calls the rate (cached) and issues the
receipt (idempotent by the payment's key); a refund needs a permission nobody in these tests
holds."""

from datetime import timedelta

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.data_layer.caching import IdempotencyPolicy
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.data_layer.caching.services.idempotency import Idempotency
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.entrypoints import rest
from sincpro_framework.plugins.auth import AccessControl, Permission


class BillingPermission(Permission):
    REFUND = "billing.refund"


class CommandRate(DataTransferObject):
    currency: str


class ResponseRate(DataTransferObject):
    rate: float


class CommandPay(DataTransferObject):
    payment_key: str
    amount: float


class ResponsePay(DataTransferObject):
    total: float


class CommandRefund(DataTransferObject):
    payment_key: str


def billing_context() -> BoundedContext:
    """A fresh billing context — its own cache, its own idempotency records."""
    access = AccessControl[BillingPermission]()
    billing = BoundedContext("billing", log_after_execution=False)
    rates = Cache(namespace="rates")
    receipts = Idempotency(InMemoryKeyValue(), namespace="receipts")

    @billing.feature(CommandRate)
    class Rate(Feature):
        def execute(self, dto: CommandRate) -> ResponseRate:
            return ResponseRate(rate=rates.get_or_compute(dto.currency, lambda: 6.96))

    @billing.app_service(CommandPay)
    @rest.post("/payments")
    class Pay(ApplicationService):
        def execute(self, dto: CommandPay) -> ResponsePay:
            if dto.amount <= 0:
                raise ValueError("a payment is more than zero")
            rate = self.feature_bus.execute(CommandRate(currency="USD"), ResponseRate)
            return receipts.run(
                dto.payment_key,
                lambda: ResponsePay(total=dto.amount * rate.rate),
                IdempotencyPolicy(expires_after=timedelta(minutes=2)),
                JsonCodec(ResponsePay),
                payload=dto.amount,
            )

    @billing.feature(CommandRefund)
    @access.requires(BillingPermission.REFUND)
    @rest.post("/refunds")
    class Refund(Feature):
        def execute(self, dto: CommandRefund) -> None:
            return None

    access.on(billing)
    return billing
