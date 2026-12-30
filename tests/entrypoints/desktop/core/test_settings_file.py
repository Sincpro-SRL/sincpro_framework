"""`desktop.yml` as a person leaves it, with the editor their system brings."""

import locale

import pytest

from sincpro_framework.entrypoints.desktop.core.adapters.settings_file import SettingsFile
from sincpro_framework.settings.adapters.yaml_file import load_yaml_file

THEIRS = "# mía\nshop:\n  title: Doña Ana\n"
OWN = {
    "updates": {"channel": "stable", "download": "ask"},
    "backups": {"every_hours": 4, "retained": 30},
}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "desktop.yml"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252", "utf-16"])
@pytest.mark.parametrize("lines_end_in", ["\n", "\r\n"])
def test_what_an_editor_of_windows_saved_is_read(path, monkeypatch, encoding, lines_end_in):
    """Until 2019 its Notepad saved in the encoding of the machine, and many tills have that one."""
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1252")
    path.write_bytes(THEIRS.replace("\n", lines_end_in).encode(encoding))

    for _ in range(2):  # the day it was saved, and the next one
        SettingsFile(path).complete()

        assert load_yaml_file(str(path)) == {
            "shop": {"title": "Doña Ana"},
            "desktop": OWN,
        }
        assert path.read_text(encoding="utf-8").lstrip("\ufeff").startswith(THEIRS)
        assert b"\r\r" not in path.read_bytes()


def test_what_nobody_can_read_is_left_as_it_is(path, monkeypatch):
    monkeypatch.setattr(locale, "getencoding", lambda: "utf-8")
    written = THEIRS.encode("cp1252")
    path.write_bytes(written)

    with pytest.raises(UnicodeDecodeError) as refused:
        SettingsFile(path).complete()

    assert refused.value.__notes__ == [f"{path}, line 1: it is not saved as UTF-8"]
    assert path.read_bytes() == written
