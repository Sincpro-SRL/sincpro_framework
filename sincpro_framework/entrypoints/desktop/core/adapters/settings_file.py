"""`desktop.yml`: the one file a person edits, with the project's settings and the framework's."""

import locale
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from contextlib import suppress
from pathlib import Path

import yaml

from sincpro_framework.entrypoints.desktop.core.domain.settings import DesktopSettings
from sincpro_framework.entrypoints.desktop.core.infrastructure.whole_files import write_whole
from sincpro_framework.settings import build_config_obj
from sincpro_framework.settings.adapters.yaml_file import load_yaml_file

OWN_SECTION = """\
# How this program gets its new versions, and how often it makes a backup.
desktop:
  updates:
    channel: stable     # stable, or beta: what is about to be released
    download: ask       # ask before downloading one, or automatic
  backups:
    every_hours: 4      # while the program is open, in the folder that was chosen in it
    retained: 30        # the last ones stay: these are the ones of some ten days
"""


def _sections(text: str) -> dict[str, str]:
    """Each section of a YAML document as it is written, with the comment above it.

    "# What it prints.\\nshop:\\n  title: A\\n"  ->  {"shop": "# What it prints.\\nshop:\\n  title: A\\n"}
    """
    document = yaml.compose(text)
    if not isinstance(document, yaml.MappingNode):
        return {}
    lines = text.splitlines(keepends=True)
    starts: dict[str, int] = {}
    for key, _ in document.value:
        first = key.start_mark.line
        while first and lines[first - 1].startswith("#"):
            first -= 1
        starts[key.value] = first
    ends = [*list(starts.values())[1:], len(lines)]
    return {
        name: "".join(lines[first:end]).strip() + "\n"
        for (name, first), end in zip(starts.items(), ends, strict=True)
    }


class SettingsFile:
    """The customer's file: created whole, completed after an update, and never rewritten."""

    def __init__(self, path: Path, template: Path | None = None) -> None:
        """`template` has the project's own sections, as its developers wrote them."""
        self.path = path
        self.template = template

    def _bring_to_utf_8(self) -> None:
        """Save the same text as UTF-8 when an editor saved it in another encoding.

        Context: until 2019 the Notepad of Windows saved in the one of the machine, and many tills have
        that Notepad. With one `ñ` nothing would read the file, and the program would not open.
        """
        written = self.path.read_bytes()
        try:
            written.decode("utf-8")
        except UnicodeDecodeError:
            is_utf_16 = written.startswith((BOM_UTF16_LE, BOM_UTF16_BE))
            saved_in = "utf-16" if is_utf_16 else locale.getencoding()
            with suppress(UnicodeDecodeError):  # who reads it next says in which line
                write_whole(self.path, self.path.read_text(encoding=saved_in))

    def complete(self) -> None:
        """Write the sections that are not there: all of them the first time, and later the ones an
        update brought.

        Context: a project reads its own section when it is imported, and a missing one is an
        error. The new text goes at the end, so nothing a person wrote changes.
        """
        ours = _sections(OWN_SECTION)
        if self.template is not None:
            ours |= _sections(self.template.read_text(encoding="utf-8"))
        if not self.path.exists():
            write_whole(self.path, "\n".join(ours.values()))
            return
        self._bring_to_utf_8()
        theirs = load_yaml_file(str(self.path)) or {}
        missing = [text for name, text in ours.items() if name not in theirs]
        if missing:
            written = self.path.read_text(encoding="utf-8").rstrip("\n")
            write_whole(self.path, "\n".join([f"{written}\n", *missing]).lstrip("\n"))

    def read(self) -> DesktopSettings:
        """What the person set of the program itself; what is not there is as it comes."""
        if "desktop" not in (load_yaml_file(str(self.path)) or {}):
            return DesktopSettings()
        return build_config_obj(DesktopSettings, str(self.path), "desktop")
