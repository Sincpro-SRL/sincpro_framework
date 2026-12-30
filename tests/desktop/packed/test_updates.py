"""A shop that is working when a new version arrives."""

import contextlib
import json
import sqlite3

from sincpro_framework.entrypoints.desktop.core.domain.settings import Channel

from .installed_shop import InstalledShop, until


def customers(installed: InstalledShop) -> list[str]:
    """The column 4.0.0 brings, read from the file of the data."""
    file = installed.data_folder / "main.sqlite3"
    with contextlib.closing(sqlite3.connect(file)) as database:
        return [name for (name,) in database.execute("SELECT customer FROM sale")]


def set_updates(
    installed: InstalledShop, channel: str = "stable", download: str = "ask"
) -> None:
    """Write what a person would in `desktop.yml`."""
    installed.data_folder.mkdir(parents=True, exist_ok=True)
    (installed.data_folder / "desktop.yml").write_text(
        f"desktop:\n  updates:\n    channel: {channel}\n    download: {download}\n"
    )


def packages_of(installed: InstalledShop) -> set[str]:
    return {file.name for file in (installed.data_folder / "packages").glob("*")}


def test_the_person_updates_now_and_goes_on_selling(shop, install):
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.sell(times=2)
    installed.driver.find_element("id", "notes").send_keys("ring the bell")

    found = json.loads(installed.ask("look"))
    assert found == {"version": "4.0.0", "notes": "What is new in 4.0.0"}
    assert installed.text("update") == "4.0.0 offered"
    assert installed.ask("download") == '"done"'
    assert installed.text("update") == "4.0.0 downloaded"
    installed.click("install_now")

    installed.opened_again("4.0.0")
    assert installed.title == "Example Shop, the new one"
    assert installed.text("version") == "4.0.0"
    until(lambda: installed.text("count") == "2", "the sales are there")
    assert (
        installed.driver.find_element("id", "notes").get_property("value") == "ring the bell"
    )
    installed.sell()
    assert customers(installed) == ["", "", ""]
    assert (installed.data_folder / "copies/main_of_3.5.0_before_4.0.0.sqlite3").exists()


def test_nothing_of_the_version_before_stays_beside_the_new_one(shop, install):
    """A library of the Python of before, loaded by the one of now, would stop the program."""
    shop.offer("4.0.0")
    installed = install("3.5.0")
    left = [
        installed.program_folder / name
        for name in ("backend/of_before.txt", "web/of_before.js")
    ]
    for file in left:
        file.write_text("of 3.5.0")
    installed.open()
    installed.ask("look")
    installed.ask("download")
    installed.click("install_now")

    installed.opened_again("4.0.0")

    assert [file for file in left if file.exists()] == []


def test_it_is_installed_when_the_person_closes_with_no_internet_by_then(shop, install):
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.sell()
    installed.ask("look")
    installed.ask("download")
    shop.go_offline()

    assert installed.ask("install_on_close") == '"done"'
    assert installed.text("update") == "4.0.0 waits_for_close"
    installed.sell()
    installed.close()
    installed.until_its_window_is("4.0.0")

    installed.open()  # on Windows its installer is still at work, and it is waited for
    assert installed.text("version") == "4.0.0"
    until(lambda: installed.text("count") == "2", "the sales are there")


def test_what_was_downloaded_is_offered_the_next_day_with_no_internet(shop, install):
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    assert installed.ask("install_now") == "nothing_to_install"
    installed.ask("look")
    installed.ask("download")
    installed.close()
    shop.go_offline()

    installed.open()
    assert installed.text("update") == "4.0.0 downloaded"
    installed.click("install_now")

    installed.opened_again("4.0.0")
    assert installed.text("version") == "4.0.0"


def test_a_download_the_internet_cut_goes_on_by_itself_the_next_day(shop, install):
    """A shop with a bad line would never have the new version if each time began from nothing."""
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.ask("look")
    shop.cuts_after = 5_000_000
    installed.click("download")
    until(lambda: shop.asked_from, "it began")
    shop.go_offline()
    until(lambda: installed.state()["update"]["problem"] == "no_answer", "the line was cut")
    assert installed.state()["update"]["stage"] == "offered"
    assert 0 < installed.state()["update"]["received"] < 100
    installed.sell()
    installed.close()

    shop.go_online()
    installed.open()
    until(lambda: "4.0.0.json" in packages_of(installed), "it went on by itself")
    assert shop.asked_from[0] >= 5_000_000


def test_with_no_internet_the_shop_works_and_says_nobody_answered(shop, install):
    shop.go_offline()
    installed = install("3.5.0")
    installed.open()

    assert installed.ask("look") == "no_answer"
    assert installed.text("update") == ""
    installed.sell()


def test_beta_is_only_for_who_asked_for_it(shop, install):
    shop.offer("3.5.0")
    shop.offer("4.0.0", Channel.BETA)
    installed = install("3.5.0")
    installed.open()
    assert installed.ask("look") == '"done"'
    installed.close()

    set_updates(installed, channel="beta")
    installed.open()
    assert json.loads(installed.ask("look"))["version"] == "4.0.0"


def test_it_is_downloaded_alone_for_who_asked_for_it_and_never_installed(shop, install):
    shop.offer("4.0.0")
    installed = install("3.5.0")
    set_updates(installed, download="automatic")
    installed.open()

    until(lambda: "4.0.0.json" in packages_of(installed), "it was downloaded alone")
    installed.close()
    installed.open()
    assert (installed.text("version"), installed.text("update")) == (
        "3.5.0",
        "4.0.0 downloaded",
    )


def test_a_version_that_is_withdrawn_is_not_installed(shop, install):
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.ask("look")
    installed.ask("download")
    assert packages_of(installed) == {
        "3.5.0.json",
        "3.5.0.package",
        "4.0.0.json",
        "4.0.0.package",
    }

    shop.offer("3.5.0")
    assert installed.ask("look") == '"done"'
    assert installed.text("update") == ""
    assert packages_of(installed) == {"3.5.0.json", "3.5.0.package"}


def test_a_package_somebody_changed_is_refused_and_can_be_downloaded_again(shop, install):
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.sell()
    installed.ask("look")
    installed.ask("download")
    package = installed.data_folder / "packages/4.0.0.package"
    content = bytearray(package.read_bytes())
    content[len(content) // 2] ^= 1
    package.write_bytes(content)

    installed.click("install_now")

    until(lambda: "4.0.0 was not installed" in installed.log(), "it was refused")
    until(lambda: installed.text("count") == "1", "the shop is open again")
    assert installed.state()["update"]["problem"] == "not_verified"
    assert installed.text("version") == "3.5.0"
    installed.sell()
    assert packages_of(installed) == {"3.5.0.json", "3.5.0.package"}
    installed.ask("look")
    assert installed.ask("download") == '"done"'
    assert installed.state()["update"]["stage"] == "downloaded"
