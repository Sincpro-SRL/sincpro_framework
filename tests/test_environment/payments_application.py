"""An application with what a real one has — two bounded contexts, a database, a bank, a queue — and its
test environment. The application imports nothing of `sincpro_framework.test_environment`."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.orm import Database, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.entrypoints.entrypoint.decorators import queue, rest


class PaymentStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    REJECTED = "rejected"


@dataclass
class Payment(Entity):
    member_name: str = ""
    amount: int = 0
    status: str = PaymentStatus.PENDING


mapper = registry()
payment_table = entity_table(
    "payment",
    mapper.metadata,
    Column("member_name", Text),
    Column("amount", Integer),
    Column("status", Text),
)
map_aggregates(mapper, {Payment: payment_table})


class InsufficientFunds(Exception):
    """The card has not the money."""


class ChargePaymentRequest(DataTransferObject):
    payment_id: str
    amount: int
    token: str = "card-token"


class ChargePaymentResponse(DataTransferObject):
    is_approved: bool
    authorization_code: str = ""


class PaymentGateway:
    """The bank."""

    def __init__(self) -> None:
        self.charged: list[str] = []

    def charge_payment(self, request: ChargePaymentRequest) -> ChargePaymentResponse:
        """Charge a card."""
        self.charged.append(request.payment_id)
        return ChargePaymentResponse(is_approved=True, authorization_code="REAL")

    async def refund_payment(self, payment_id: str) -> ChargePaymentResponse:
        """Give the money back."""
        return ChargePaymentResponse(is_approved=True, authorization_code=payment_id)


class CommandCreatePayment(DataTransferObject):
    member_name: str
    amount: int


class CommandChargePayment(DataTransferObject):
    payment_id: str


class ResponsePayment(DataTransferObject):
    payment_id: str
    status: PaymentStatus
    authorization_code: str = ""


class CommandNotifyMember(DataTransferObject):
    payment_id: str


NOTIFICATIONS_CHANNEL = "notifications.notify_member"


class ResponseNotifyMember(DataTransferObject):
    is_sent: bool


class MailSender:
    def send_message(self, recipient: str, text: str) -> bool:
        """Send a message."""
        return True


class PaymentQueries:
    """What a test asks of the payments, beside the application's own use cases."""

    def __init__(self, repository: Repository) -> None:
        self.repository = repository

    def get_payment_status(self, payment_id: str) -> PaymentStatus:
        """The status the database holds."""
        with self.repository.context() as unit:
            return PaymentStatus(stored_payment(unit, payment_id).status)


@dataclass
class Application:
    payments: UseFramework
    notifications: UseFramework
    database: Database
    repository: Repository
    gateway: PaymentGateway


def stored_payment(unit: Any, payment_id: str) -> Payment:
    """The payment, which is there."""
    found: Payment | None = unit.get(Payment, payment_id)
    assert found is not None, f"no payment {payment_id}"
    return found


def build_application(database_url: str, queue_of_notifications: Any = None) -> Application:
    """The application as production builds it: with a queue, its worker notifies the member."""
    database = Database(database_url)
    repository = Repository(database)
    gateway = PaymentGateway()
    notifications = UseFramework("notifications", log_after_execution=False)
    notifications.add_dependency("mail_sender", MailSender())

    @notifications.feature(CommandNotifyMember)
    @queue.consumes(NOTIFICATIONS_CHANNEL)
    class NotifyMember(Feature):
        mail_sender: MailSender

        def execute(self, dto: CommandNotifyMember) -> ResponseNotifyMember:
            sent = self.mail_sender.send_message(dto.payment_id, "paid")
            return ResponseNotifyMember(is_sent=sent)

    payments = UseFramework("payments", log_after_execution=False)
    payments.add_dependency("repository", repository)
    payments.add_dependency("payment_gateway", gateway)
    payments.add_dependency("currency", "BOB")

    @payments.feature(CommandCreatePayment)
    @rest.post("/create")
    class CreatePayment(Feature):
        repository: Repository

        def execute(self, dto: CommandCreatePayment) -> ResponsePayment:
            payment = Payment(member_name=dto.member_name, amount=dto.amount)
            self.repository.save(payment)
            return ResponsePayment(payment_id=payment.id, status=PaymentStatus.PENDING)

    @payments.feature(CommandChargePayment)
    @rest.post("/{payment_id}/charge")
    class ChargePayment(Feature):
        repository: Repository
        payment_gateway: PaymentGateway

        def execute(self, dto: CommandChargePayment) -> ResponsePayment:
            with self.repository.context() as unit:
                payment = stored_payment(unit, dto.payment_id)
                answered = self.payment_gateway.charge_payment(
                    ChargePaymentRequest(payment_id=payment.id, amount=payment.amount)
                )
                approved = answered.is_approved
                payment.status = PaymentStatus.PAID if approved else PaymentStatus.REJECTED
                unit.save(payment)
                status = PaymentStatus(payment.status)
            if approved and queue_of_notifications is not None:
                queue_of_notifications.put(CommandNotifyMember(payment_id=dto.payment_id))
            elif approved:
                notifications(CommandNotifyMember(payment_id=dto.payment_id))
            return ResponsePayment(
                payment_id=dto.payment_id,
                status=status,
                authorization_code=answered.authorization_code,
            )

    return Application(payments, notifications, database, repository, gateway)


PAGE = """<!doctype html><title>Payments</title>
<button>Charge</button> <output></output>
<script>
  document.querySelector("button").onclick = async () => {
    const response = await fetch("/payments/" + location.hash.slice(1) + "/charge", {method: "POST"});
    const answered = response.ok ? (await response.json()).status : "the bank does not answer";
    document.querySelector("output").textContent = answered;
  };
</script>"""


def production_app(application: Application) -> Any:
    """Its REST API and its page."""
    from fastapi.responses import HTMLResponse

    from sincpro_framework.entrypoints import FastApiGateway

    app = FastApiGateway([application.payments]).app()
    app.get("/", response_class=HTMLResponse)(lambda: PAGE)
    app.get("/today")(
        lambda: datetime.now(UTC).isoformat()
    )  # no use case: as a session is checked
    return app
