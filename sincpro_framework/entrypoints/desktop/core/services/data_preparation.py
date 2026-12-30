"""The data of an installation, taken to the version of the program that opens it.

    DataPreparation(folders, migrations, "4.0.0").prepare(say)
        ->  says each step; copies/main_of_3.5.0_before_4.0.0.sqlite3 is there

Context: it runs at every start and not in an installer. On macOS no code of a program runs while it
is installed, and an installer could neither show nor repair a step that fails. An installation by
hand, a memory stick and an automatic update all end here.
"""

from collections.abc import Callable, Sequence

from sincpro_framework.data_layer.migrations import ChainState, Migrations, Step
from sincpro_framework.entrypoints.desktop.core.adapters.database_copies import (
    DatabaseCopies,
    failure_code_of,
)
from sincpro_framework.entrypoints.desktop.core.adapters.installation_records import (
    InstallationRecords,
)
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.contract import (
    Failed,
    FailureCode,
    Preparing,
)
from sincpro_framework.entrypoints.desktop.core.domain.database_copy import (
    UNKNOWN,
    UnfinishedUpdate,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DATABASE, DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.version import ProgramVersion
from sincpro_framework.sincpro_logger import logger


class DataPreparation:
    """What a start does with the data before anything is served."""

    def __init__(
        self,
        folders: DesktopFolders,
        migrations: Migrations | None,
        version: str,
        retained_copies: int = 3,
    ) -> None:
        """`migrations` are the project's own, over databases of these folders; none when it has no
        database. `version` is the program that opens the data."""
        self.migrations = migrations
        self.version = version
        self.retained_copies = retained_copies
        self.copies: DatabaseCopies = DatabaseCopies(folders)
        self.records: InstallationRecords = InstallationRecords(folders)

    def _put_back_what_did_not_finish(self) -> None:
        """An update that was cut leaves its mark: its copies are put back before anything reads the
        data."""
        unfinished = self.records.unfinished_update()
        if unfinished is None:
            return
        logger.warning(
            f"version {unfinished.version} did not finish: its copies are put back"
        )
        self.copies.put_back(unfinished.copies, unfinished.version)
        if unfinished.of != UNKNOWN:
            self.records.remember(version=unfinished.of)
        self.records.update_finished()

    def _stands(self, migrations: Migrations) -> set[ChainState]:
        return {status.state for status in migrations.status().chains.values()}

    def _refusal_of_newer_data(self) -> exceptions.StartRefused:
        """What the page needs to help: the version that opens this data, and the one whose copy
        this program can."""
        written_by = self.records.memory().version
        known = self.copies.known_by(self.version)
        is_later = written_by is not None and (
            ProgramVersion.read(written_by) > ProgramVersion.read(self.version)
        )
        return exceptions.StartRefused(
            Failed(
                code=FailureCode.DATA_IS_NEWER,
                message=f"version {self.version} does not know this data",
                needs=written_by if is_later else None,
                copy_of=known[0].of if known else None,
            )
        )

    def _go_back_to_a_copy(self) -> None:
        """The data as the last version this program knows left it, and the newer one set aside.

        1. Refused as newer data is, when there is no such copy.
        2. What there is, set aside; from then on a cut puts it back.
        Final: the copy is the data, as if its version had been the last one to open it.
        """
        known = self.copies.known_by(self.version)
        if not known:
            raise self._refusal_of_newer_data()
        written_by = self.records.memory().version or UNKNOWN
        aside = self.copies.set_aside(written_by)
        self.records.update_starts(
            UnfinishedUpdate(version=self.version, of=written_by, copies=aside)
        )
        self.copies.put_back(
            {f"{copy.database}{DATABASE}": copy.file for copy in known}, written_by
        )
        self.records.remember(version=known[0].of)
        self.records.update_finished()
        logger.info(
            f"opened the copy of {known[0].of}; {', '.join(aside.values())} set aside"
        )

    def _run(self, steps: Sequence[Step], say: Callable[[Preparing], None]) -> None:
        """The pending steps, over a copy that a cut or a failure puts back.

        1. The databases copied, and the mark that names the copies.
        2. Each step, said before it runs. One that fails puts the copies back.
        Final: the mark is removed, and only then the copies that are too old.
        """
        assert self.migrations is not None
        written_by = self.records.memory().version or UNKNOWN
        made = self.copies.make(written_by, self.version)
        self.records.update_starts(
            UnfinishedUpdate(version=self.version, of=written_by, copies=made)
        )
        try:
            for number, step in enumerate(steps, 1):
                say(Preparing(step=step.message, number=number, of=len(steps)))
                self.migrations.upgrade(to=step.id)
        except Exception as error:
            logger.exception(f"version {self.version} did not prepare its data")
            self.copies.put_back(made, self.version)
            self.records.update_finished()
            raise exceptions.StartRefused(
                Failed(
                    code=failure_code_of(error, FailureCode.MIGRATION_FAILED),
                    message=str(error),
                    restored=", ".join(made.values()) or None,
                )
            ) from error
        self.records.update_finished()
        self.copies.remove_old(self.retained_copies)

    def _prepare(self, say: Callable[[Preparing], None], use_copy: bool) -> None:
        self._put_back_what_did_not_finish()
        if self.migrations is not None:
            if use_copy and ChainState.AHEAD in self._stands(self.migrations):
                self._go_back_to_a_copy()
            standing = self._stands(self.migrations)
            if ChainState.AHEAD in standing:
                raise self._refusal_of_newer_data()
            if ChainState.DIRTY in standing:
                raise exceptions.StartRefused(
                    Failed(
                        code=FailureCode.DATA_IS_DAMAGED,
                        message="a step was left half-way, with no copy to put back",
                    )
                )
            pending = self.migrations.upgrade_plan()
            if pending:
                self._run(pending, say)
        self.copies.write_ahead()
        self.records.remember(version=self.version)

    def prepare(self, say: Callable[[Preparing], None], use_copy: bool = False) -> None:
        """Take the data to this version; `StartRefused` says why it cannot, and then the data is as
        it was.

        1. An update that did not finish: its copies put back.
        2. `use_copy`, over data of a later version: the copy this program knows takes its place.
        3. Refused when a later version wrote it, or a step left it half-way.
        4. The steps it has pending, over a copy. On an ordinary day there are none.
        Final: each database writes while it is read, and the version that opened it is remembered.
        """
        try:
            self._prepare(say, use_copy)
        except exceptions.StartRefused:
            raise
        except Exception as error:
            logger.exception(f"version {self.version} did not open its data")
            raise exceptions.StartRefused(
                Failed(
                    code=failure_code_of(error, FailureCode.MIGRATION_FAILED),
                    message=str(error),
                )
            ) from error
