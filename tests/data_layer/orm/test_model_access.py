from contextvars import Context, copy_context
from unittest.mock import Mock

import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Condition, Criteria, Hook, Hooks, IRepository, Pagination
from sincpro_framework.exceptions import ProgrammingError

from .engines import fresh
from .ledger_models import Account, BankModel, Owner, bank, declare


class ReadBalances(DataTransferObject):
    pass


class Balances(DataTransferObject):
    total: int


def balances_bus(name: str, repository: IRepository | None = None, model: type = Account):
    bus = UseFramework(name, log_after_execution=False)
    if repository is not None:
        bus.add_dependency("repository", repository)
        bus.configure_active_record_model(model)

    @bus.feature(ReadBalances)
    class Read(Feature):
        def execute(self, dto: ReadBalances) -> Balances:
            return Balances(total=Account.measures({"total": ("sum", "balance")})["total"])

    return bus


@pytest.fixture(params=["memory", "sql"])
def ledger(request, engine_url):
    hooks = Hooks(package=None)

    @hooks.on(Account)
    class DefaultReference(Hook):
        def before_save(self, account: Account) -> None:
            account.reference = account.reference or account.id

    if request.param == "memory":
        repository = MemoryRepository(hooks=hooks)
    else:
        declare()
        repository = Repository(fresh(engine_url, bank.metadata), hooks=hooks)
    repository.save(Owner(id="ana", name="Ana"))
    return repository


def test_model_and_feature_use_the_same_repository_inside_the_existing_transaction(ledger):
    original = Account(owner_id="ana", balance=20)
    ledger.save(original)
    created = Account(owner_id="ana", balance=5)
    page = Criteria(pagination=Pagination(limit=1))
    bus = UseFramework("ledger_model_access", log_after_execution=False)
    bus.add_dependency("repository", ledger)
    bus.configure_active_record_model(BankModel)

    @bus.feature(ReadBalances)
    class ReadAndWrite(Feature):
        repository: Repository | MemoryRepository

        def execute(self, dto: ReadBalances) -> Balances:
            assert Account.repository is Owner.repository is self.repository
            with self.repository.context():
                account = Account.get(original.id)
                assert account is not None
                account.withdraw(1)
                account.save()
                created.save()
                assert account.version == 2 and created.version == 1
                assert created.reference == created.id
                assert Account.browse([created.id, "missing", account.id]).ids == [
                    created.id,
                    account.id,
                ]
                assert Account.search(page).ids == self.repository.search(Account, page).ids
                assert Account.count().value == 2
                raise ValueError("undo")

    with pytest.raises(ValueError, match="undo"):
        bus(ReadBalances(), Balances)
    assert ledger.get(Account, created.id) is None
    restored = ledger.get(Account, original.id)
    assert restored is not None and (restored.balance, restored.version) == (20, 1)


def test_model_queries_use_the_repository_configured_for_the_context(engine_url):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))
    store.save([Owner(id="ana", name="Ana"), Owner(id="bea", name="Bea")])
    store.save([Account(owner_id="ana", balance=10), Account(owner_id="bea", balance=30)])
    scoped = store.narrowed(Criteria(selection=Condition(field="owner_id", value="ana")))
    bank_bus = balances_bus("bank_balances", scoped, BankModel)
    other = balances_bus("other_balances", MemoryRepository(Account(balance=7)))
    without_repository = balances_bus("no_repository")
    without_account = balances_bus("owner_repository", store, Owner)

    assert bank_bus(ReadBalances(), Balances).total == 10
    assert other(ReadBalances(), Balances).total == 7
    with pytest.raises(ProgrammingError, match="configured for that model"):
        without_repository(ReadBalances(), Balances)
    with pytest.raises(ProgrammingError, match="configured for that model"):
        without_account(ReadBalances(), Balances)

    substitute = MemoryRepository(Account(balance=3))
    bank_bus.add_dependency("repository", substitute, replaces=scoped)
    assert bank_bus(ReadBalances(), Balances).total == 3
    assert bank_bus.fresh()(ReadBalances(), Balances).total == 3


def test_configured_models_require_an_injected_repository_at_build():
    bus = UseFramework("missing_store", log_after_execution=False)
    bus.configure_active_record_model(Account)
    with pytest.raises(ProgrammingError, match="register an IRepository"):
        bus.build_root_bus()


def test_model_analytics_requires_the_stores_optional_capability():
    repository = Mock(spec=IRepository)
    bus = balances_bus("no_analytics", repository)
    with pytest.raises(ProgrammingError, match="does not support analytics"):
        bus(ReadBalances(), Balances)
    repository.search.assert_not_called()


def test_copied_bus_execution_cannot_use_a_repository_after_the_feature_returns():
    captured: list[Context] = []
    repository = MemoryRepository(Account(balance=5))
    bus = UseFramework("copied_model_execution", log_after_execution=False)
    bus.add_dependency("repository", repository)
    bus.configure_active_record_model(Account)

    @bus.feature(ReadBalances)
    class Read(Feature):
        def execute(self, dto: ReadBalances) -> Balances:
            captured.append(copy_context())
            return Balances(total=Account.measures({"total": ("sum", "balance")})["total"])

    assert bus(ReadBalances(), Balances).total == 5
    with pytest.raises(ProgrammingError, match="configured for that model"):
        captured[0].run(Account.count)
