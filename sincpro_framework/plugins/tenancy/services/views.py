"""An isolated view of one repository: every call of the view runs isolated, the rest of the use
case does not.

    invoices = IsolatedRepository(self.repository, isolating)
    invoices.get(Invoice, id)                 the tenant's, or None
    invoices.narrowed(c).fetch_all(Invoice)   still isolated
    with invoices.context() as unit: ...      the whole unit of work isolated
"""

from collections.abc import Callable, Generator, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from sincpro_framework.ddd.repositories import AggregateRepository, IRepository
from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext

type Isolating = Callable[[], AbstractContextManager[TenantContext]]

_END = object()


class IsolatedRepository:
    """Any repository — a database's, the one in memory, an aggregate's view, a project's own —
    whose every call runs isolated.

    Context: what Python asks of the object itself — a special name such as `__deepcopy__` — is
    never passed to the repository, and a copy is the same view."""

    def __init__(self, repository: Any, isolating: Isolating) -> None:
        self.repository = repository
        self._isolating = isolating

    @property
    def __class__(self) -> type:  # type: ignore[override]
        """Context: a transparent proxy — `isinstance` answers for the repository it wraps."""
        return self.repository.__class__

    def _streamed(self, found: Iterator[Any]) -> Generator[Any]:
        """Context: each page is read inside the isolation and handed out of it — the loop's
        body is the rest of the use case, never isolated."""
        while True:
            with self._isolating():
                page = next(found, _END)
            if page is _END:
                return
            yield page

    def _isolated_answer(self, answered: Any) -> Any:
        """Context: what a call answers may be a repository again (`narrowed`, a unit of work)
        or a stream — each stays isolated."""
        if isinstance(answered, (IRepository, AggregateRepository)):
            return IsolatedRepository(answered, self._isolating)
        if isinstance(answered, Iterator):
            return self._streamed(answered)
        return answered

    @contextmanager
    def context(self, *args: Any, **kwargs: Any) -> Generator["IsolatedRepository"]:
        """The repository's unit of work, isolated as a whole."""
        with self._isolating(), self.repository.context(*args, **kwargs) as unit:
            yield IsolatedRepository(unit, self._isolating)

    def __copy__(self) -> "IsolatedRepository":
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> "IsolatedRepository":
        return self

    def __getattr__(self, name: str) -> Any:
        if name in ("repository", "_isolating") or (
            name.startswith("__") and name.endswith("__")
        ):
            raise AttributeError(name)
        found = getattr(self.repository, name)
        if not callable(found):
            return found

        def isolated_call(*args: Any, **kwargs: Any) -> Any:
            with self._isolating():
                return self._isolated_answer(found(*args, **kwargs))

        return isolated_call
