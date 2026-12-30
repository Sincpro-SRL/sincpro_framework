"""What a person sees, and can do, the day something goes wrong: each row of the table of
`docs/entrypoints/desktop.md`, provoked on an installed program."""

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

from .installed_shop import until


def test_a_migration_that_fails_goes_back_to_the_version_that_worked(shop, install):
    """The data is as it was, the previous program is installed with no internet, and the one that
    failed is not offered again."""
    shop.offer("4.1.0")
    installed = install("4.0.0")
    installed.open()
    installed.sell(times=3)
    installed.ask("look")
    installed.ask("download")
    installed.click("install_now")

    installed.opened_again("4.1.0")
    assert installed.title == "The update could not prepare your data"
    assert "3 sales have no discount" in installed.text("message")
    assert installed.actions == ["go_back", "again", "look", "report"]
    shop.go_offline()
    installed.choose("go_back")

    installed.opened_again("4.0.0")
    until(lambda: installed.text("count") == "3", "the sales are there")
    shop.go_online()
    assert installed.ask("look") == '"done"'
    assert installed.text("update") == ""


def test_a_program_that_does_not_open_says_so_and_can_be_repaired(shop, install):
    installed = install("4.0.0")
    shop.offer("4.0.0")
    installed.open()
    installed.sell()
    installed.close()
    [backend] = installed.program_folder.rglob("example-shop-backend*")
    aside = backend.rename(backend.with_name("moved_by_an_antivirus"))

    installed.open(allows_failure=True)
    assert installed.title == "The program could not start"
    assert backend.name in installed.text("message")
    assert installed.actions == ["again", "look", "report"]

    aside.rename(backend)
    installed.choose("again")
    until(lambda: installed.text("count") == "1", "it works again, and the sale is there")


def test_an_installation_that_was_cut_is_told_and_done_again_with_no_internet(shop, install):
    """The installer of Windows copies file by file. The power that goes meanwhile leaves half of a
    program, and the file the installer was holding. An antivirus leaves the half and no file.
    """
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.sell(times=2)
    installed.ask("look")
    installed.ask("download")
    installed.click("install_now")
    installed.opened_again("4.0.0")
    installed.end_everything()
    shop.go_offline()
    being_installed = installed.program_folder / "being_installed"
    being_installed.touch()
    shutil.rmtree(installed.program_folder / "backend")

    installed.open(allows_failure=True)
    assert installed.title == "The installation of this version did not finish"
    assert installed.actions == ["install_again", "go_back", "again", "look", "report"]
    being_installed.unlink()
    installed.choose("again")
    until(lambda: installed.title == "The program could not start", "a file is missing")
    assert installed.actions == ["install_again", "go_back", "again", "look", "report"]
    installed.choose("install_again")

    installed.opened_again("4.0.0")
    assert installed.text("version") == "4.0.0"
    until(lambda: installed.text("count") == "2", "the sales are there")


def test_a_backend_that_ends_is_started_again_and_the_screens_go_on(shop, install):
    """A person who is writing a sale does not lose it; the fourth time in a minute, they decide."""
    installed = install("3.5.0")
    installed.open()
    installed.sell()
    installed.driver.execute_script("window.is_the_same_page = true")
    for number in range(1, 4):
        installed.end_at_once("example-shop-backend")
        ready = "the backend 3.5.0 is ready"
        until(lambda: installed.log().count(ready) == number + 1, "it was started again")
        installed.sell()
    assert installed.driver.execute_script("return window.is_the_same_page")

    installed.end_at_once("example-shop-backend")
    until(lambda: installed.title == "The program could not start", "the person decides")
    installed.choose("again")
    until(lambda: installed.text("count") == "4", "the sales are there")


def test_the_shop_sells_without_the_scale_while_it_is_started_again(shop, install):
    installed = install("3.5.0")
    installed.open()
    installed.click("weigh")
    until(lambda: installed.text("grams") == "250 g", "the scale weighs")

    installed.end_at_once("scale")
    installed.sell()
    installed.driver.execute_script("document.getElementById('grams').textContent = ''")

    def weighs() -> bool:
        installed.click("weigh")
        return installed.text("grams") == "250 g"

    until(weighs, "the scale weighs again")
    assert "the backend ended by itself" not in installed.log()


def test_a_setting_that_cannot_be_used_is_told_with_its_line(shop, install):
    installed = install("3.5.0")
    installed.data_folder.mkdir(parents=True)
    settings = installed.data_folder / "desktop.yml"
    settings.write_text("shop:\n  title: Corner\n  highest_sale: a lot\n")

    installed.open(allows_failure=True)
    assert installed.title == "A setting cannot be used"
    assert installed.actions == ["folder", "again", "look", "report"]
    assert "desktop.yml" in installed.text("message") and "line 3" in installed.text(
        "message"
    )

    settings.write_text("shop:\n  title: Corner\n  highest_sale: 5000\n")
    installed.choose("again")
    until(lambda: installed.text("count") == "0", "it opened")


def test_an_older_program_opens_the_copy_of_that_day_and_deletes_nothing(shop, install):
    older, newer = install("3.5.0"), install("4.0.0")
    older.open()
    older.sell()
    older.close()
    newer.open()
    newer.sell(times=2)
    newer.close()

    older.open(allows_failure=True)
    assert older.title == "Your data was saved by version 4.0.0"
    assert older.actions == ["copy", "again", "look", "report"]
    older.choose("copy")
    until(lambda: older.text("count") == "1", "the data of that day is open")
    older.close()

    [aside] = (older.data_folder / "copies").glob("main_of_4.0.0_set_aside_*.sqlite3")
    assert aside.stat().st_size > 0


def test_nothing_is_left_running_when_the_window_is_killed(shop, install):
    installed = install("3.5.0")
    installed.open()
    installed.sell()
    installed.end_at_once("example-shop")

    until(lambda: not installed.is_running, "the backend and its programs ended", 20)
    installed.open()
    until(lambda: installed.text("count") == "1", "the sale is there")


def test_opening_it_twice_shows_the_window_there_is(shop, install):
    installed = install("3.5.0")
    installed.open()

    again = subprocess.run([installed.tested.window], timeout=30)

    assert again.returncode == 0
    installed.sell()


def test_the_page_goes_nowhere_a_file_of_the_disk_is(shop, install):
    installed = install("3.5.0")
    driver = installed.open()
    before = driver.current_url

    driver.execute_script("location.href = 'file:///etc/hosts'")

    installed.sell()
    assert driver.current_url == before


def test_a_report_has_the_logs_and_never_the_data(shop, install):
    installed = install("3.5.0")
    driver = installed.open()
    installed.sell()
    failure = "the total is not a number"
    driver.execute_script(f"setTimeout(() => {{ throw new TypeError('{failure}') }})")
    until(lambda: failure in installed.log(), "what fails in the screens is written")

    report = Path(json.loads(installed.ask("report")))

    with zipfile.ZipFile(report) as saved:
        names = set(saved.namelist())
        facts = json.loads(saved.read("report.json"))
        assert failure in saved.read("window.log").decode()
    report.unlink()  # on Windows it is in the folder of who runs the tests
    assert {"report.json", "program.log", "window.log"} <= names
    assert not {name for name in names if "sqlite" in name or name.endswith(".yml")}
    assert (facts["version"], facts["backend"]["state"]) == ("3.5.0", "ready")


def test_what_fails_all_day_does_not_hide_what_fails_once(shop, install):
    """A till is one page from the morning to the night, and with no internet it may ask each minute."""
    installed = install("3.5.0")
    driver = installed.open()
    driver.execute_script(
        "for (let minute = 0; minute < 600; minute++)"
        " console.error('nobody answers', Object.create(null))"
    )
    driver.execute_script("setTimeout(() => { throw new TypeError('the sale is lost') })")

    until(lambda: "the sale is lost" in installed.log(), "what fails at night is written")
    assert installed.log().count("nobody answers") == 1


def test_what_the_screens_export_is_in_the_downloads_of_the_person(shop, install):
    installed = install("3.5.0")
    installed.open()
    installed.sell()
    downloads = installed.downloads

    names = ("example-sales.csv", "example-sales (1).csv")
    for name in names:
        installed.click("export")
        until(lambda: (downloads / name).exists(), f"{name} was saved")
        assert (downloads / name).read_text() == "sales,1\n"
    for name in names:  # on Windows it is the folder of who runs the tests
        (downloads / name).unlink()
