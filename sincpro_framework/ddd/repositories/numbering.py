"""`INumbering`: numbers without gaps, per series and scope — a fiscal invoice's correlative.

    with self.repository.context() as unit:
        numbers = self.numbering.take("F", count=len(invoices), scope="branch-1/2026")
        for invoice, number in zip(invoices, numbers):
            invoice.number = number
        unit.save(invoices)

**Taken inside the transaction that uses them, and given back by its rollback.** A database
sequence is fast and never gapless: `nextval` is not undone by a rollback, so a failed invoice
leaves a hole a tax authority asks about. A counter row is gapless because it is written in the
same transaction as what carries the numbers — committed with them, or undone with them.

**What it costs.** Two transactions taking from one series wait for each other: the counter's
row is held until the first commits. Take the numbers last, make that transaction short, and
give each point of sale or branch its own series — `scope` — so two tills never wait on one
row. Several numbers at once are one write, not several.

**One series per tenant, said once.** A store built with `owned_by=[ContextKey.TENANT_ID]` keeps
every tenant's numbers apart — acme's F-1 and globex's F-1 — and the `scope` a call asks for
lives inside it. Nothing owns a series by default: a service of one company numbers as before.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from sincpro_framework.context import Owner, use_context
from sincpro_framework.ddd import exceptions


def refuse_no_count(count: int) -> None:
    """Refuses `take` asked for fewer than one number — what every implementation checks
    before it touches the counter row."""
    if count < 1:
        raise exceptions.ProgrammingError(f"take at least one number, not {count}")


class INumbering(ABC):
    """Gapless numbers per series and scope."""

    owned_by: Sequence[str] = ()
    """The keys of the execution context that own a series — `[ContextKey.TENANT_ID]`: each
    tenant numbers on its own. None by default: one series for everybody."""

    def scope_of(self, scope: str) -> str:
        """Context: the scope a counter is held under — `scope` inside the owner the execution
        names by `owned_by` (`tenant_id=acme/branch-1`), as asked when nothing owns it. An owner
        the context leaves empty is a series of its own, never another owner's."""
        if not self.owned_by:
            return scope
        owner = Owner.of(use_context(), self.owned_by)
        return f"{owner}/{scope}" if scope else owner

    @abstractmethod
    def take(self, series: str, count: int = 1, scope: str = "") -> range:
        """The next `count` numbers of this series in this scope, in order — the first ever
        taken is 1."""

    def next_number(self, series: str, scope: str = "") -> int:
        """The next number of this series in this scope."""
        return self.take(series, 1, scope).start
