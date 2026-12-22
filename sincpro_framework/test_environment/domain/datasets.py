"""`Dataset`: the data a test starts from, declared as a Command is — what it takes, typed, and
what it answers.

    class PendingPaymentDataset(Dataset[PendingPaymentData]):
        member_name: str = "María"

        def create(self) -> PendingPaymentData: ...

    environment.data.populate(PendingPaymentDataset(member_name="Juan"))   ->  PendingPaymentData
"""

from sincpro_framework.sincpro_abstractions import DataTransferObject


class Dataset[Result](DataTransferObject):
    """Data a test needs, created through the application's own use cases."""

    def create(self) -> Result:
        """Create it, and answer what the test needs to know of it."""
        raise NotImplementedError(f"{type(self).__name__} does not say how it is created")
