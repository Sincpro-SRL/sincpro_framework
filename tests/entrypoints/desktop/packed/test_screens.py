"""What the screens can do inside of the window, as they do in a browser."""

import os
import sys
from contextlib import suppress
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Thread

import pytest
from selenium.webdriver.remote.webdriver import WebDriver

from .hands import Hands
from .installed_shop import until

A_ROW_AND_A_CART = """
document.body.innerHTML = `
  <div id="row" draggable="true" style="position: fixed; left: 60px; top: 90px; width: 130px; height: 44px">row 7</div>
  <div id="cart" style="position: fixed; left: 330px; top: 90px; width: 220px; height: 110px"></div>`;
const [row, cart] = ["row", "cart"].map((id) => document.getElementById(id));
row.ondragstart = (event) => event.dataTransfer.setData("text/plain", row.textContent);
cart.ondragover = (event) => event.preventDefault();
cart.ondrop = (event) => {
  event.preventDefault();
  cart.textContent = event.dataTransfer.getData("text/plain");
};
addEventListener("mousemove", (event) => {
  window.corner = [event.screenX - event.clientX, event.screenY - event.clientY];
});
"""
EMBEDDED = """
const embedded = document.body.appendChild(document.createElement("iframe"));
embedded.src = arguments[0];
document.addEventListener("securitypolicyviolation", (event) => {
  window.refused = event.violatedDirective;
});
"""
RECEIPTS = {
    "a page that closes itself": """
        const page = "<h1>Receipt 7</h1><script>onload = () => close();</script>";
        window.receipt = window.open(URL.createObjectURL(new Blob([page], { type: "text/html" })));
    """,
    "one that the screens write, and close": """
        window.receipt = window.open("", "receipt");
        window.receipt.document.write("<h1>Receipt 7</h1>");
        window.receipt.document.close();
        window.receipt.close();
    """,
}
FORTY_RECEIPTS = """
const answered = arguments[0];
const until = (isDone) => new Promise((resolve) => {
  const look = () => (isDone() ? resolve() : setTimeout(look, 2));
  look();
});
(async () => {
  for (let sale = 1; sale <= 40; sale++) {
    const receipt = window.open(`/receipt?sale=${sale}`, `receipt ${sale}`);
    await until(() => receipt.location.pathname === "/receipt" && receipt.document.readyState === "complete");
    receipt.close();
    await until(() => receipt.closed);
  }
  answered("all of them");
})();
"""
OPENS_OTHER_WINDOWS = pytest.mark.skipif(
    sys.platform == "darwin",
    reason="on macOS the driver answers the page in place of the window, and opens no other",
)


@pytest.mark.skipif("CI" not in os.environ, reason="it takes the mouse of who works here")
def test_a_person_drags_a_row_and_makes_the_screens_smaller(shop, install):
    """Tauri takes what is dragged, and answers no key, unless the window says otherwise."""
    installed = install("3.5.0")
    driver = installed.open()
    driver.execute_script(A_ROW_AND_A_CART)
    hands = Hands()

    def corner() -> list[int] | None:
        hands.move((400, 330), steps=2)
        hands.move((410, 340), steps=2)
        return driver.execute_script("return window.corner")

    until(corner, "the mouse is over the page")
    left, top = corner() or (0, 0)
    hands.drag((left + 125, top + 112), (left + 440, top + 145))
    until(lambda: installed.text("cart") == "row 7", "the row was dropped in the cart")

    before = driver.execute_script("return innerWidth")
    hands.zoom_out()
    until(lambda: driver.execute_script("return innerWidth") > before, "more is seen")


@OPENS_OTHER_WINDOWS
def test_a_receipt_closes_its_window(shop, install):
    """The system ends the page, and would leave its window there with nothing in it: one more for
    each sale."""
    installed = install("3.5.0")
    driver = installed.open()

    for way, opens in RECEIPTS.items():
        driver.execute_script(opens)
        until(
            lambda: driver.execute_script("return window.receipt.closed")
            and len(driver.window_handles) == 1,
            f"the window of {way} is closed",
        )

    driver.set_script_timeout(60)
    assert driver.execute_async_script(FORTY_RECEIPTS) == "all of them", "one after the other"
    installed.sell()


@OPENS_OTHER_WINDOWS
def test_each_window_opens_where_the_person_left_it(shop, install):
    """The one the customer sees is on its screen every morning, and nobody clicks to open it."""
    installed = install("3.5.0")

    def open_both() -> tuple[WebDriver, str, str]:
        driver = installed.open()
        first = driver.current_window_handle
        driver.execute_script(
            "setTimeout(() => { window.other = window.open('/customer'); }, 4000)"
        )
        until(lambda: len(driver.window_handles) == 2, "the other window opened by itself")
        return driver, first, next(each for each in driver.window_handles if each != first)

    driver, first, other = open_both()
    left = {}
    for window, place in ((other, (300, 200, 500, 400)), (first, (60, 40, 900, 700))):
        driver.switch_to.window(window)
        driver.set_window_rect(*place)
        left[window] = driver.get_window_rect()
    driver.execute_script("window.other.close()")
    until(lambda: len(driver.window_handles) == 1, "the other one was closed before")
    installed.close()

    driver, first_today, other_today = open_both()
    for window, before in ((first_today, first), (other_today, other)):
        driver.switch_to.window(window)
        until(lambda: driver.get_window_rect() == left[before], "it is where it was")


def test_a_page_of_outside_that_is_embedded_opens_nothing(shop, install):
    """The window of macOS would open it in the person's browser, with nobody asking for it.

    The engine of Windows connects before it decides, and asks for nothing.
    """
    asked = []

    class Outside(BaseRequestHandler):
        def handle(self) -> None:
            with suppress(ConnectionError):
                asked.append(self.request.recv(1024))

    with ThreadingTCPServer(("127.0.0.1", 0), Outside) as outside:
        Thread(target=outside.serve_forever, daemon=True).start()
        installed = install("3.5.0")
        driver = installed.open()
        driver.execute_script(EMBEDDED, f"http://127.0.0.1:{outside.server_address[1]}/map")

        until(lambda: driver.execute_script("return window.refused"), "it was refused")
        installed.sell()
        installed.close()
        outside.shutdown()
    assert not any(asked)
