"""What a person may change of the program itself: the `desktop` section of `desktop.yml`.

desktop:
  updates:
    channel: stable
    download: ask
  backups:
    every_hours: 4
    retained: 30
"""

from enum import StrEnum

from pydantic import Field

from sincpro_framework.settings import SincproConfig


class Channel(StrEnum):
    """Which published versions an installation is offered: the name of the file it reads,
    `channels/stable.json` or `channels/beta.json`."""

    STABLE = "stable"
    BETA = "beta"


class DownloadMode(StrEnum):
    """What is done with a new version when one is found."""

    ASK = "ask"
    """Nothing until the person says so: it is some forty megabytes, which matters on the
    connection of a phone."""
    AUTOMATIC = "automatic"
    """Downloaded at once; when it is installed is still the person's to say."""


class UpdateSettings(SincproConfig):
    """How this installation gets its new versions."""

    channel: Channel = Channel.STABLE
    download: DownloadMode = DownloadMode.ASK


class BackupSettings(SincproConfig):
    """How many backups there are, once a person chose their folder in the program."""

    every_hours: float = Field(default=4, gt=0)
    """One is made this often while the program is open."""
    retained: int = Field(default=30, gt=0)
    """The last ones stay: these are the ones of some ten days."""


class DesktopSettings(SincproConfig):
    """The section `desktop`: what the framework reads of the file a project's settings are in."""

    updates: UpdateSettings = UpdateSettings()
    backups: BackupSettings = BackupSettings()
