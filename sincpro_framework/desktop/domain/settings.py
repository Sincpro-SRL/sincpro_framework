"""What a person may change of the program itself: the `desktop` section of `desktop.yml`.

desktop:
  updates:
    channel: stable
    download: ask
"""

from enum import StrEnum

from sincpro_framework.settings import SincproConfig


class Channel(StrEnum):
    """Which published versions an installation is offered: the name of the file it reads,
    `stable.json` or `beta.json`."""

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


class DesktopSettings(SincproConfig):
    """The section `desktop`: what the framework reads of the file a project's settings are in."""

    updates: UpdateSettings = UpdateSettings()
