import asyncio
from contextvars import copy_context
from copy import deepcopy

import pytest
from dependency_injector import containers, providers

from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    AggregateRepository,
    Condition,
    Criteria,
    EntityCollection,
    Hook,
    Hooks,
    ModelRepositories,
    Pagination,
    StaleAggregate,
)
from sincpro_framework.exceptions import ProgrammingError

from .engines import fresh
from .ledger_models import Account, Owner, bank, declare


@pytest.fixture
def models():
    return ModelRepositories().register(Account)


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


def test_reads_and_save_use_the_existing_pipeline_and_roll_back(models, ledger):
    original = Account(owner_id="ana", balance=20)
    ledger.save(original)
    created = Account(owner_id="ana", balance=5)
    page = Criteria(pagination=Pagination(limit=1))

    with pytest.raises(ValueError, match="undo"):
        with ledger.context() as unit, models.activate(unit):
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
            assert Account.repository.count().value == 2
            raise ValueError("undo")

    assert ledger.get(Account, created.id) is None
    restored = ledger.get(Account, original.id)
    assert (restored.balance, restored.version) == (20, 1)


def test_model_save_still_rejects_a_stale_version(models, ledger):
    account = Account(owner_id="ana", balance=10)
    ledger.save(account)
    with ledger.context() as unit, models.activate(unit):
        stale = deepcopy(Account.get(account.id))
    assert stale is not None
    with ledger.context() as unit, models.activate(unit):
        current = Account.get(account.id)
        assert current is not None
        current.withdraw(2)
        current.save()
    with pytest.raises(StaleAggregate):
        with ledger.context() as unit, models.activate(unit):
            stale.withdraw(3)
            stale.save()


def test_named_repository_is_rebound_to_the_authorized_sql_unit(engine_url):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))
    store.save([Owner(id="ana", name="Ana"), Owner(id="bea", name="Bea")])
    mine = Account(owner_id="ana", balance=10)
    theirs = Account(owner_id="bea", balance=30)
    store.save([mine, theirs])
    scoped = store.narrowed(Criteria(selection=Condition(field="owner_id", value="ana")))

    class Accounts(AggregateRepository[Account]):
        def with_a_balance(self) -> EntityCollection[Account]:
            return self.search(Criteria(selection=Condition(field="balance", value=10)))

    class Container(containers.DeclarativeContainer):
        accounts = providers.Factory(Accounts, repository=providers.Object(store))

    models = ModelRepositories().register(Account, Container().accounts)
    with scoped.context(read_only=True) as unit, models.activate(unit):
        repository = Account.repository
        assert isinstance(repository, Accounts)
        assert repository.repository is unit
        assert repository.with_a_balance().ids == [mine.id]
        assert Account.get(theirs.id) is None
        assert Account.browse([mine.id, theirs.id]).ids == [mine.id]
        with pytest.raises(ProgrammingError, match="read_only"):
            mine.save()

    with scoped.context() as unit, models.activate(unit):
        with pytest.raises(ProgrammingError, match="outside what this repository"):
            theirs.save()

    with store.context(), scoped.context() as narrower, models.activate(narrower):
        with pytest.raises(ProgrammingError, match="same SQL scope"):
            Account.search()


def test_nested_bindings_and_copied_context_expire(models, ledger):
    with pytest.raises(ProgrammingError, match="active model repository scope"):
        Account.get("missing")
    with pytest.raises(ProgrammingError, match="already has"):
        models.register(Account)
    with ledger.context() as unit, models.activate(unit):
        outer = Account.repository
        saved_context = copy_context()
        with ModelRepositories().activate():
            with pytest.raises(ProgrammingError, match="no provider"):
                Account.search()
        assert Account.repository is outer
    with pytest.raises(ProgrammingError, match="active model repository scope"):
        saved_context.run(Account.get, "missing")


def test_task_inherits_neither_the_model_scope_nor_the_sql_session(engine_url, models):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))

    async def parent():
        async def child():
            with pytest.raises(ProgrammingError, match="active model repository scope"):
                Account.get("missing")
            with store.context() as child_unit, models.activate(child_unit):
                assert child_unit.session is not parent_unit.session
                assert Account.get("missing") is None

        with store.context() as parent_unit, models.activate(parent_unit):
            await asyncio.create_task(child())
            assert Account.repository.repository is parent_unit

    asyncio.run(parent())


def test_scope_cannot_keep_using_a_closed_sql_unit(engine_url, models):
    declare()
    store = Repository(fresh(engine_url, bank.metadata))
    with store.context() as unit:
        pass
    with models.activate(unit):
        with pytest.raises(ProgrammingError, match="live SQL unit"):
            Account.search()
