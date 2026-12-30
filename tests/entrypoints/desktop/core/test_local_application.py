"""Who the backend answers, and what: the API to who has the key of this start, the screens as the
files they are."""

from contextlib import asynccontextmanager

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from sincpro_framework.entrypoints.desktop import DesktopApplication
from tests.entrypoints.desktop.core.runtime_stand_in import EXAMPLE

SCREENS = EXAMPLE / "web" / "src"


async def echo(socket):
    await socket.accept()
    await socket.send_text("open")
    await socket.close()


def product() -> Starlette:
    """A project's own ASGI application."""
    return Starlette(
        routes=[
            Route(
                "/where",
                lambda request: JSONResponse(str(request.url_for("where"))),
                name="where",
            ),
            WebSocketRoute("/changes", echo),
        ]
    )


def browser_of(app, host: str = "127.0.0.1") -> TestClient:
    return TestClient(app, base_url=f"http://{host}", follow_redirects=False)


@pytest.fixture
def browser():
    return browser_of(DesktopApplication(product()).app(SCREENS, key="k3y"))


def test_the_first_address_gives_the_key_and_goes_to_the_screens(browser):
    answered = browser.get("/start/k3y")

    assert (answered.status_code, answered.headers["location"]) == (303, "/")
    cookie = answered.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert browser.get("/api/where").json() == "http://127.0.0.1/api/where"


def test_the_api_refuses_who_has_no_key_or_the_one_of_another_day(browser):
    for brought in (
        "another=k3y",
        f"{browser.app.cookie}=yesterday",
        f"{browser.app.cookie}=ñ",
    ):
        refused = browser.get("/api/where", headers={"cookie": brought.encode("latin-1")})
        assert refused.status_code == 403
        assert refused.headers["content-type"] == "application/problem+json"


def test_a_socket_needs_the_key_too(browser):
    with pytest.raises(WebSocketDisconnect) as refused:
        with browser.websocket_connect("ws://127.0.0.1/api/changes"):
            pass
    assert refused.value.code == 1008

    browser.get("/start/k3y")
    with browser.websocket_connect("ws://127.0.0.1/api/changes") as socket:
        assert socket.receive_text() == "open"


def test_a_page_of_the_internet_that_resolves_here_is_refused(browser):
    assert browser_of(browser.app, "evil.example").get("/").status_code == 400


def test_two_products_open_at_once_do_not_take_each_others_cookie():
    one, other = (
        DesktopApplication(product()).app(SCREENS, key=key) for key in ("k3y", "0th3r")
    )

    assert one.cookie != other.cookie


def test_the_screens_that_are_open_go_on_when_the_backend_is_started_again(browser):
    browser.get("/start/k3y")
    browser.app = DesktopApplication(product()).app(SCREENS, key="k3y")

    assert browser.get(
        "/api/where", headers={"cookie": f"{browser.app.cookie}=k3y"}
    ).is_success


def test_every_address_that_is_a_screen_opens_the_first_page_never_from_a_cache(browser):
    first = browser.get("/")
    deep = browser.get("/sales/01a2/edit")

    assert first.status_code == deep.status_code == 200
    assert first.text == deep.text
    assert first.headers["cache-control"] == deep.headers["cache-control"] == "no-cache"
    assert browser.get("/shop.js").headers["cache-control"] == "no-cache"
    assert (
        browser.get("/gone.js").status_code == 404
    ), "a file that is not there is not a screen"
    assert browser.get("/../desktop.build.yml").status_code != 200


def test_a_page_of_outside_is_not_embedded(browser):
    """macOS and Linux ask the window about every frame of a page as if the whole page went there: it
    would open in the browser of the person by itself, and on Windows inside. No system shows it.
    """
    answered = browser.get("/")

    assert answered.headers["content-security-policy"] == "frame-src 'self' blob: data:"


def test_the_screens_of_a_development_server_get_the_key_too():
    app = DesktopApplication(product()).app("http://127.0.0.1:5173", key="k3y")
    browser = browser_of(app)

    assert browser.get("/start/k3y").headers["location"] == "http://127.0.0.1:5173"
    assert browser.get("/api/where").status_code == 200


def test_with_no_key_the_project_serves_it_its_own_way():
    browser = browser_of(DesktopApplication(product()).app(), "till.example")

    assert browser.get("/api/where").status_code == 200
    assert browser.get("/").status_code == 404


def test_the_start_and_the_end_of_the_server_reach_the_project():
    heard = []

    @asynccontextmanager
    async def lifespan(app):
        heard.append("opened")
        yield
        heard.append("closed")

    with browser_of(DesktopApplication(Starlette(lifespan=lifespan)).app()):
        assert heard == ["opened"]
    assert heard == ["opened", "closed"]
