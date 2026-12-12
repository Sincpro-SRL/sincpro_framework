import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import ActiveRecordMixin, Condition, Criteria
from sincpro_framework.exceptions import ProgrammingError

from .engines import fresh
from .ledger_models import Account, BankModel, Owner, bank, declare


class ReadBalance(DataTransferObject):
    identity: str


class Balance(DataTransferObject):
    amount: int


@pytest.fixture(params=["memory", "sql"])
def ledger(request, engine_url, monkeypatch):
    monkeypatch.setattr(BankModel, "repository", None, raising=False)
    if request.param == "memory":
        repository = MemoryRepository()
    else:
        declare()
        repository = Repository(fresh(engine_url, bank.metadata))
    repository.save(Owner(id="ana", name="Ana"))
    return repository


def test_repository_assigned_to_a_mixin_is_the_same_on_classes_and_instances(ledger):
    bus = UseFramework("ledger", log_after_execution=False)
    bus.add_dependency("repository", ledger)
    bus.configure_active_record_model(BankModel)
    bus.configure_active_record_model(BankModel)
    account = Account(owner_id="ana", balance=20)
    account.save()

    @bus.feature(ReadBalance)
    class Read(Feature):
        repository: Repository | MemoryRepository

        def execute(self, dto: ReadBalance) -> Balance:
            assert Account.repository is self.repository
            found = Account.get(dto.identity)
            assert found is not None
            return Balance(amount=found.balance)

    assert (
        BankModel.repository is Owner.repository is Account.repository is account.repository
    )
    assert account.repository is ledger
    assert bus(ReadBalance(identity=account.id), Balance).amount == 20
    assert Account.search(
        Criteria(selection=Condition(field="owner_id", value="ana"))
    ).ids == [account.id]
    assert Account.measures({"total": ("sum", "balance")}) == {"total": 20}


def test_nested_model_contexts_share_the_repository_transaction(ledger):
    bus = UseFramework("ledger", log_after_execution=False)
    bus.add_dependency("repository", ledger)
    bus.configure_active_record_model(BankModel)
    account = Account(owner_id="ana", balance=20)

    with pytest.raises(ValueError, match="rollback"):
        with Account.context():
            with Owner.context():
                account.save()
            assert Account.get(account.id) is not None
            raise ValueError("rollback")

    assert Account.get(account.id) is None


def test_model_binding_requires_a_repository_and_rejects_reassignment():
    class PaymentsModel(ActiveRecordMixin):
        pass

    payments = UseFramework("payments")
    with pytest.raises(ProgrammingError, match="register an IRepository"):
        payments.configure_active_record_model(PaymentsModel)

    repository = MemoryRepository()
    payments.add_dependency("repository", repository)
    payments.configure_active_record_model(PaymentsModel)

    other = UseFramework("other")
    other.add_dependency("repository", MemoryRepository())
    with pytest.raises(ProgrammingError, match="already has a repository"):
        other.configure_active_record_model(PaymentsModel)
    assert PaymentsModel.repository is repository
