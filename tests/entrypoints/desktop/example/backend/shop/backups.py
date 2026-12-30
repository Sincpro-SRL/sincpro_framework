"""The backups of the shop, as its screens ask for them: who may do each thing is the shop's to say."""

from pathlib import Path

from shop.sales import sales

from sincpro_framework import DataTransferObject, Feature, ReadOnly
from sincpro_framework.entrypoints import rest
from sincpro_framework.entrypoints.desktop import BackupFacts, DesktopBackup, desktop_backups


class QueryBackups(ReadOnly):
    pass


class ResponseBackups(DataTransferObject):
    folder: Path | None
    last: BackupFacts | None
    backups: list[DesktopBackup]


class CommandUseBackupFolder(DataTransferObject):
    folder: Path | None


class CommandMakeBackup(DataTransferObject):
    pass


class CommandRestoreBackup(DataTransferObject):
    file: Path


class BackupFeature(Feature):
    """What each one answers: where they go, the last one, and the ones there are."""

    def there_are(self) -> ResponseBackups:
        backups = desktop_backups()
        return ResponseBackups(
            folder=backups.folder, last=backups.last, backups=backups.made()
        )


@sales.feature(QueryBackups)
@rest.get("/backups")
class ReadBackups(BackupFeature):
    def execute(self, dto: QueryBackups) -> ResponseBackups:
        return self.there_are()


@sales.feature(CommandUseBackupFolder)
@rest.put("/backups/folder")
class UseBackupFolder(BackupFeature):
    def execute(self, dto: CommandUseBackupFolder) -> ResponseBackups:
        desktop_backups().use_folder(dto.folder)
        return self.there_are()


@sales.feature(CommandMakeBackup)
@rest.post("/backups")
class MakeBackup(BackupFeature):
    def execute(self, dto: CommandMakeBackup) -> ResponseBackups:
        desktop_backups().make()
        return self.there_are()


@sales.feature(CommandRestoreBackup)
@rest.post("/backups/restore")
class RestoreBackup(BackupFeature):
    """The data is the one of that backup once the program opens again."""

    def execute(self, dto: CommandRestoreBackup) -> ResponseBackups:
        desktop_backups().restore(dto.file)
        return self.there_are()
