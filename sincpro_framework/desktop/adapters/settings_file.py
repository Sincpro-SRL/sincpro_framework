"""`desktop.yml`: the one file a person edits, with the project's settings and the framework's."""

from pathlib import Path

import yaml

from sincpro_framework.desktop.domain.settings import DesktopSettings
from sincpro_framework.desktop.infrastructure.whole_files import write_whole
from sincpro_framework.settings import build_config_obj, load_yaml_file

OWN_SECTION = """\
# How this program gets its new versions.
desktop:
  updates:
    channel: stable     # stable, or beta: what is about to be released
    download: ask       # ask before downloading one, or automatic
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
        theirs = load_yaml_file(str(self.path)) or {}
        missing = [text for name, text in ours.items() if name not in theirs]
        if missing:
            written = self.path.read_text(encoding="utf-8").rstrip("\n")
            write_whole(self.path, "\n".join([f"{written}\n", *missing]).lstrip("\n"))

    def read(self) -> DesktopSettings:
        """What the person set of the program itself."""
        return build_config_obj(DesktopSettings, str(self.path), "desktop")
