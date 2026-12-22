"""The flow recorder: every use case of a flow in order, with its caller, what the cache and the
idempotency did inside it, and how it ended — in the process, and for a REST request by the
correlation id it sent."""

from datetime import timedelta

import pytest

from sincpro_framework.runtime.testing import granting
from sincpro_framework.testing import FlowRecorder, StepOutcome

from .billing import CommandPay, CommandRefund, ResponsePay, billing_context


def test_a_flow_records_each_use_case_with_its_caller_and_what_the_cache_did():
    billing = billing_context()
    recorder = FlowRecorder()

    with recorder.recording():
        billing(CommandPay(payment_key="P-1", amount=10), ResponsePay)
        billing(CommandPay(payment_key="P-2", amount=20), ResponsePay)

    flow = recorder.flow()
    assert flow.use_cases == [
        "billing.CommandPay",
        "billing.CommandRate",
        "billing.CommandPay",
        "billing.CommandRate",
    ]
    first_payment, first_rate, _, second_rate = flow.steps
    assert first_rate.causation_id == first_payment.execution_id
    assert first_rate.cache == [("rates", "computed")]
    assert second_rate.cache == [("rates", "hit")]
    assert first_payment.idempotency == [("receipts", "claimed")]
    assert first_payment.response == {"total": 69.6}
    assert all(step.outcome is StepOutcome.COMPLETED for step in flow.steps)


def test_a_payment_sent_twice_with_its_key_is_seen_replayed():
    billing = billing_context()
    recorder = FlowRecorder()

    with recorder.recording():
        billing(CommandPay(payment_key="P-1", amount=10), ResponsePay)
        billing(CommandPay(payment_key="P-1", amount=10), ResponsePay)

    payments = recorder.flow().of(CommandPay)
    assert [step.idempotency for step in payments] == [
        [("receipts", "claimed")],
        [("receipts", "replayed")],
    ]


def test_a_refused_and_a_failed_step_are_told_apart():
    billing = billing_context()
    recorder = FlowRecorder()

    with recorder.recording():
        with granting(), pytest.raises(Exception):
            billing(CommandRefund(payment_key="P-1"))
        with pytest.raises(ValueError):
            billing(CommandPay(payment_key="P-9", amount=0), ResponsePay)

    flow = recorder.flow()
    assert [step.use_case for step in flow.denied] == ["billing.CommandRefund"]
    assert flow.denied[0].failure_kind == "permission_denied"
    (failed_payment,) = flow.of(CommandPay)
    assert failed_payment.outcome is StepOutcome.FAILED
    assert failed_payment.failure == "ValueError: a payment is more than zero"
    assert not failed_payment.denied


def test_what_runs_while_nothing_records_is_not_recorded():
    billing = billing_context()
    recorder = FlowRecorder()

    billing(CommandPay(payment_key="P-1", amount=10), ResponsePay)
    with recorder.recording():
        billing(CommandPay(payment_key="P-2", amount=10), ResponsePay)
    billing(CommandPay(payment_key="P-3", amount=10), ResponsePay)

    assert [step.command["payment_key"] for step in recorder.flow().of(CommandPay)] == ["P-2"]


def test_a_rest_request_is_read_back_by_the_correlation_id_it_sent():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway

    client = TestClient(FastApiGateway([billing_context()]).app())
    recorder = FlowRecorder()

    with recorder.recording():
        client.post(
            "/billing/payments",
            json={"payment_key": "P-1", "amount": 10},
            headers={"x-correlation-id": "regression-pay-1"},
        )
        client.post(
            "/billing/payments",
            json={"payment_key": "P-2", "amount": 10},
            headers={"x-correlation-id": "another-request"},
        )

    flow = recorder.flow("regression-pay-1")
    assert flow.use_cases == ["billing.CommandPay", "billing.CommandRate"]
    assert flow.steps[0].command == {"payment_key": "P-1", "amount": 10.0}
    assert flow.correlation_ids == ["regression-pay-1"]


def test_the_snapshot_of_a_flow_is_the_same_on_every_run():
    snapshots = []
    for _ in range(2):
        billing = billing_context()
        recorder = FlowRecorder()
        with recorder.recording():
            billing(CommandPay(payment_key="P-1", amount=10), ResponsePay)
        snapshots.append(recorder.flow().for_snapshot())

    assert snapshots[0] == snapshots[1]
    assert [one["called_by"] for one in snapshots[0]] == [None, 0]


def test_a_failure_inside_leaves_the_caller_interrupted_and_names_where_it_failed():
    from sincpro_framework import (
        ApplicationService,
        DataTransferObject,
        Feature,
        UseFramework,
    )

    class CommandCheckStock(DataTransferObject):
        sku: str

    class CommandPlaceOrder(DataTransferObject):
        sku: str

    orders = UseFramework("orders", log_after_execution=False)

    @orders.feature(CommandCheckStock)
    class CheckStock(Feature):
        def execute(self, dto: CommandCheckStock) -> None:
            raise LookupError(f"{dto.sku} is not stocked")

    @orders.app_service(CommandPlaceOrder)
    class PlaceOrder(ApplicationService):
        def execute(self, dto: CommandPlaceOrder) -> None:
            self.feature_bus.execute(CommandCheckStock(sku=dto.sku))

    recorder = FlowRecorder()
    with recorder.recording(), pytest.raises(LookupError):
        orders(CommandPlaceOrder(sku="X-1"))

    placing, checking = recorder.flow().steps
    assert placing.outcome is StepOutcome.INTERRUPTED
    assert checking.outcome is StepOutcome.FAILED
    assert checking.failure == "LookupError: X-1 is not stocked"
    assert [step.use_case for step in recorder.flow().failed] == [
        "orders.CommandPlaceOrder",
        "orders.CommandCheckStock",
    ]


def test_waiting_for_a_use_case_ends_with_the_failure_inside_it():
    from sincpro_framework import (
        ApplicationService,
        DataTransferObject,
        Feature,
        UseFramework,
    )

    class CommandCheckStock(DataTransferObject):
        sku: str

    class CommandPlaceOrder(DataTransferObject):
        sku: str
        goes_on_without_stock: bool = False

    orders = UseFramework("orders", log_after_execution=False)

    @orders.feature(CommandCheckStock)
    class CheckStock(Feature):
        def execute(self, dto: CommandCheckStock) -> None:
            raise LookupError(f"{dto.sku} is not stocked")

    @orders.app_service(CommandPlaceOrder)
    class PlaceOrder(ApplicationService):
        def execute(self, dto: CommandPlaceOrder) -> None:
            try:
                self.feature_bus.execute(CommandCheckStock(sku=dto.sku))
            except LookupError:
                if not dto.goes_on_without_stock:
                    raise

    recorder = FlowRecorder()
    with recorder.recording():
        with orders.context({"correlation_id": "refused"}), pytest.raises(LookupError):
            orders(CommandPlaceOrder(sku="X-1"))
        with orders.context({"correlation_id": "goes on"}):
            orders(CommandPlaceOrder(sku="X-1", goes_on_without_stock=True))

    def ended(use_case: type, correlation_id: str) -> StepOutcome:
        return recorder.wait_for(use_case.__name__, correlation_id, timedelta()).outcome

    assert ended(CommandPlaceOrder, "refused") is StepOutcome.INTERRUPTED
    assert ended(CommandCheckStock, "refused") is StepOutcome.FAILED
    assert ended(CommandPlaceOrder, "goes on") is StepOutcome.COMPLETED
    assert ended(CommandCheckStock, "goes on") is StepOutcome.INTERRUPTED


def test_waiting_for_a_use_case_whose_error_was_handled_ends():
    from sincpro_framework import DataTransferObject, Feature, UseFramework

    class CommandCheckStock(DataTransferObject):
        sku: str

    orders = UseFramework("orders", log_after_execution=False)
    orders.add_global_error_handler(lambda error: None)

    @orders.feature(CommandCheckStock)
    class CheckStock(Feature):
        def execute(self, dto: CommandCheckStock) -> None:
            raise LookupError(f"{dto.sku} is not stocked")

    recorder = FlowRecorder()
    with recorder.recording(), orders.context({"correlation_id": "handled"}):
        orders(CommandCheckStock(sku="X-1"))

    step = recorder.wait_for("CommandCheckStock", "handled", timedelta(seconds=2))
    assert step.outcome is StepOutcome.INTERRUPTED
