import asyncio
from contextvars import Context, copy_context
from copy import deepcopy
from unittest.mock import Mock

import pytest
from dependency_injector import containers, providers

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Hook,
    Hooks,
    IRepository,
    Pagination,
    StaleAggregate,
)
from sincpro_framework.exceptions import ProgrammingError

from .engines import fresh
from .ledger_models import Account, BankModel, Owner, bank, declare


@pytest.fixture(params=["memory", "sql"])
def ledger(request, engine_url):
    hooks = Hooks(package=None)

    @hooks.on(Account)
    class DefaultReference(Hook):
        def before_save(self, account: Account) -> None:
            account.reference = account.reference or account.id

    if request.param == "memory":
        store = MemoryRepository(hooks=hooks)
    else:
        declare()
        store = Repository(fresh(engine_url, bank.metadata), hooks=hooks)
    store.save(Owner(id="ana", name="Ana"))
    return store


def test_reads_and_save_use_the_existing_pipeline_and_roll_back(ledger):
    original = Account(owner_id="ana", balance=20)
    ledger.save(original)
    created = Account(owner_id="ana", balance=5)
    page = Criteria(pagination=Pagination(limit=1))

    with pytest.raises(ValueError, match="undo"):
        with ledger.context() as unit:
            assert Owner.repository is unit
            assert Owner.get("ana") is not None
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
            assert Account.search(page).ids == unit.search(Account, page).ids
            assert Account.repository.count(Account).value == 2
            raise ValueError("undo")

    assert ledger.get(Account, created.id) is None
    restored = ledger.get(Account, original.id)
    assert (restored.balance, restored.version) == (20, 1)


def test_model_save_still_rejects_a_stale_version(ledger):
    account = Account(owner_id="ana", balance=10)
    ledger.save(account)
    with ledger.context():
        stale = deepcopy(Account.get(account.id))
    assert stale is not None
    with ledger.context():
        current = Account.get(account.id)
        assert current is not None
        current.withdraw(2)
        current.save()
    with pytest.raises(StaleAggregate):
        with ledger.context():
            stale.withdraw(3)
            stale.save()


def test_the_common_repository_is_injected_with_its_sql_scope(engine_url):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))
    store.save([Owner(id="ana", name="Ana"), Owner(id="bea", name="Bea")])
    mine = Account(owner_id="ana", balance=10)
    theirs = Account(owner_id="bea", balance=30)
    store.save([mine, theirs])
    scoped = store.narrowed(Criteria(selection=Condition(field="owner_id", value="ana")))

    class Container(containers.DeclarativeContainer):
        repository = providers.Dependency(instance_of=Repository)

    container = Container(repository=scoped)

    with container.repository().context(read_only=True) as unit:
        assert Account.repository is unit
        assert Account.repository.count(Account).value == 1
        assert Account.get(theirs.id) is None
        assert Account.browse([mine.id, theirs.id]).ids == [mine.id]
        assert Account.fetch_all().ids == [mine.id]
        assert Account.distinct("owner_id") == ["ana"]
        assert Account.count().value == 1
        assert Account.group_by(["owner_id"]) == unit.group_by(Account, ["owner_id"])
        grouping = Criteria.model_validate(
            {
                "grouping": {
                    "group_by": [{"field": "owner_id"}],
                    "measures": {"total": {"function": "sum", "field": "balance"}},
                }
            }
        )
        [group] = Account.group_by_levels(grouping)
        assert group.value == "ana" and group.measures["total"] == 10
        assert Account.count_groups(grouping) == 1
        with pytest.raises(ProgrammingError, match="read_only"):
            mine.save()

    with scoped.context():
        with pytest.raises(ProgrammingError, match="outside what this repository"):
            theirs.save()

    with store.context(), scoped.context():
        with pytest.raises(ProgrammingError, match="same SQL scope"):
            Account.search()


def test_nested_context_uses_its_own_common_repository_and_restores_the_outer(ledger):
    outer = Account(owner_id="ana", balance=10)
    ledger.save(outer)
    inner = MemoryRepository(Account(id=outer.id, owner_id="ana", balance=30))
    with ledger.context() as unit:
        saved_context = copy_context()
        with inner.context():
            assert Account.repository is inner
            found = Account.get(outer.id)
            assert found is not None and found.balance == 30
        assert Account.repository is unit
        found = Account.get(outer.id)
        assert found is not None and found.balance == 10
    with pytest.raises(ProgrammingError, match="active repository context"):
        saved_context.run(Account.get, outer.id)


def test_task_inherits_neither_the_model_scope_nor_the_sql_session(engine_url):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))

    async def parent():
        async def child():
            with pytest.raises(ProgrammingError, match="active repository context"):
                Account.get("missing")
            with store.context() as child_unit:
                assert child_unit.session is not parent_unit.session
                assert Account.get("missing") is None

        with store.context() as parent_unit:
            await asyncio.create_task(child())
            assert Account.repository is parent_unit

    asyncio.run(parent())


class ReadBalances(DataTransferObject):
    pass


class Balances(DataTransferObject):
    total: int


def balances_bus(name, repository=None, model: type = Account):
    framework = UseFramework(name, log_after_execution=False)
    if repository is not None:
        framework.add_dependency("repository", repository)
        framework.configure_active_record_model(model)

    @framework.feature(ReadBalances)
    class Read(Feature):
        def execute(self, dto: ReadBalances) -> Balances:
            return Balances(total=Account.measures({"total": ("sum", "balance")})["total"])

    return framework


def test_bus_uses_its_injected_repository_and_keeps_the_authorized_unit(engine_url):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))
    store.save([Owner(id="ana", name="Ana"), Owner(id="bea", name="Bea")])
    store.save([Account(owner_id="ana", balance=10), Account(owner_id="bea", balance=30)])
    bus = balances_bus("bank_balances", store, model=BankModel)
    other = balances_bus("other_balances", MemoryRepository(Account(balance=7)))
    without_repository = balances_bus("no_repository")
    without_account = balances_bus("owner_repository", store, model=Owner)
    assert bus(ReadBalances(), Balances).total == 40

    scoped = store.narrowed(Criteria(selection=Condition(field="owner_id", value="ana")))
    with scoped.context():
        assert bus(ReadBalances(), Balances).total == 10
        assert other(ReadBalances(), Balances).total == 7
        with pytest.raises(ProgrammingError, match="active repository context"):
            without_repository(ReadBalances(), Balances)
        with pytest.raises(ProgrammingError, match="provisions this model"):
            without_account(ReadBalances(), Balances)
        assert bus(ReadBalances(), Balances).total == 10

    substitute = MemoryRepository(Account(balance=3))
    bus.add_dependency("repository", substitute, replaces=store)
    assert bus(ReadBalances(), Balances).total == 3
    assert bus.fresh()(ReadBalances(), Balances).total == 3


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
    with pytest.raises(ProgrammingError, match="active repository context"):
        captured[0].run(Account.count)
