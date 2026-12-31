"""Where a component of a bus finds its records: the repository of its bounded context."""

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.repositories.repository import IRepository


class UsesRepository:
    """What a built-in Feature that reads or writes records has: the reads of an entity, its forms,
    its imports, a conversation, an inbox."""

    def reads_from(self) -> IRepository:
        """The repository it reads and writes: the dependency named `repository`. Override it when
        the bounded context named it otherwise.

            def reads_from(self) -> IRepository:
                return self.accounts
        """
        repository = getattr(self, "repository", None)
        if not isinstance(repository, IRepository):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} needs the dependency named 'repository', and the bus has "
                "none: add it, or override reads_from()"
            )
        return repository
