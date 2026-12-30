"""What only macOS does: a program that opens by itself stays behind the windows of the others, and
one that does not say why it wants the microphone is ended."""

import subprocess
import sys

import pytest

from .installed_shop import until

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="it is of macOS")


def told_of_the_front() -> str:
    """The identifier of the program whose windows are before all the others, as macOS says it."""
    front = subprocess.check_output(["lsappinfo", "front"], text=True).strip()
    asked = ["lsappinfo", "info", "-only", "bundleid", front]
    return subprocess.check_output(asked, text=True)


def test_the_new_version_opens_before_the_windows_of_other_programs(shop, install):
    """The person asked for it on this window: it does not go away from their sight."""
    if "com.apple.loginwindow" in told_of_the_front():
        pytest.skip("the screen of this machine is locked, and no program is in front")
    shop.offer("4.0.0")
    installed = install("3.5.0")
    installed.open()
    installed.ask("look")
    installed.ask("download")
    installed.click("install_now")

    installed.opened_again("4.0.0")

    until(lambda: "com.example.shop" in told_of_the_front(), "the new window is in front")


def test_the_system_says_why_it_asks_as_the_person_speaks(install):
    resources = install("3.5.0").program_folder
    texts = [resources.parent / "Info.plist", resources / "es.lproj/InfoPlist.strings"]

    def said(about: str) -> list[str]:
        asked = ["plutil", "-extract", about, "raw"]
        return [subprocess.check_output([*asked, file], text=True).strip() for file in texts]

    assert said("NSMicrophoneUsageDescription") == [
        "The screens of this program use the microphone.",
        "Las pantallas de este programa usan el micrófono.",
    ]
    assert said("NSLocalNetworkUsageDescription") == [
        "This program uses the printers and the other devices of your network.",
        "Este programa usa las impresoras y los otros aparatos de tu red.",
    ]
