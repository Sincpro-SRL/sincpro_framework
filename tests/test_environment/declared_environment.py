"""The test environment of the payments application: what the project writes once."""

from typing import Any

from sincpro_framework import DataTransferObject
from sincpro_framework.test_environment import (
    DataPolicy,
    Dataset,
    EnvironmentTarget,
    TestEnvironment,
    TestEnvironmentConfiguration,
)
from sincpro_framework.test_environment.adapters.database import TestDatabase

from .payments_application import (
    Application,
    CommandCreatePayment,
    Payment,
    PaymentQueries,
    ResponsePayment,
    mapper,
)


class PendingPaymentData(DataTransferObject):
    payment_id: str
    member_name: str


def declare_environment(
    application: Application,
    target: EnvironmentTarget = EnvironmentTarget.LOCAL,
    data_policy: DataPolicy = DataPolicy.CLEAN_AFTER_EACH_TEST,
    storage: Any = None,
    allows_python_functions: bool = True,
    allowed_hosts: frozenset[str] | None = None,
) -> TestEnvironment:
    def no_payment_is_negative() -> list[str]:
        with application.repository.context() as unit:
            return [one.id for one in unit.fetch_all(Payment) if one.amount < 0]

    return TestEnvironment(
        TestEnvironmentConfiguration(
            target=target,
            data_policy=data_policy,
            bounded_contexts=[application.payments, application.notifications],
            databases=[TestDatabase(application.database, mapper.metadata)],
            datasets=[pending_payment_dataset(application)],
            business_rules=[no_payment_is_negative],
            additional_dependencies={
                "payment_queries": PaymentQueries(application.repository)
            },
            storage=storage,
            allows_python_functions=allows_python_functions,
            allowed_hosts=allowed_hosts,
        )
    )


def pending_payment_dataset(application: Application) -> type[Dataset[PendingPaymentData]]:
    class PendingPaymentDataset(Dataset[PendingPaymentData]):
        """A payment that waits to be charged."""

        member_name: str = "María"
        amount: int = 150

        def create(self) -> PendingPaymentData:
            created = application.payments(
                CommandCreatePayment(member_name=self.member_name, amount=self.amount),
                ResponsePayment,
            )
            return PendingPaymentData(
                payment_id=created.payment_id, member_name=self.member_name
            )

    return PendingPaymentDataset
