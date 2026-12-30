"""What the screens can do inside of the window, as they do in a browser."""

import os
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Thread

import pytest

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


def test_a_page_of_outside_that_is_embedded_opens_nothing(shop, install):
    """The window of macOS would open it in the person's browser, with nobody asking for it."""
    asked = []

    class Outside(BaseRequestHandler):
        def handle(self) -> None:
            asked.append(self.client_address)

    with ThreadingTCPServer(("127.0.0.1", 0), Outside) as outside:
        Thread(target=outside.serve_forever, daemon=True).start()
        installed = install("3.5.0")
        driver = installed.open()
        driver.execute_script(EMBEDDED, f"http://127.0.0.1:{outside.server_address[1]}/map")

        until(lambda: driver.execute_script("return window.refused"), "it was refused")
        installed.sell()
        installed.close()
        outside.shutdown()
    assert not asked
