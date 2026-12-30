"""What Tauri is asked for, without compiling anything."""

from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.adapters import window
from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.adapters.window import SIGNING_KEY, Window


def test_the_key_of_the_project_is_found_where_the_window_is_compiled(shop, monkeypatch):
    """A short path is of the folder of the project, and Tauri runs in another one."""
    given: dict[str, str] = {}

    def draw_the_icons(command, folder, log, environment) -> None:
        (folder / "icons").mkdir()
        given.update(environment)

    monkeypatch.setattr(window, "tool", lambda name: name)
    monkeypatch.setattr(window, "run_tool", draw_the_icons)
    monkeypatch.chdir(shop)
    (shop / "update.key").write_text("the key")
    monkeypatch.setenv(SIGNING_KEY, "update.key")

    Window(read_project(shop)).prepare()

    assert Path(given[SIGNING_KEY]).is_absolute()
    assert Path(given[SIGNING_KEY]).samefile(shop / "update.key")
