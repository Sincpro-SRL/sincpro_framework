"""What the screens would miss on a machine with no internet."""

from sincpro_framework.entrypoints.desktop.delivery.adapters.frontend import (
    asked_of_the_internet,
)

PAGE = """
<!doctype html>
<link rel="canonical" href="https://shop.example.com/">
<link rel="stylesheet" href="/styles/shop.css">
<link rel="stylesheet" href="https://fonts.example.com/css?family=Inter">
<script type="module" src="/shop.js"></script>
<script src="//cdn.example.com/chart.js"></script>
<a href="https://example.com/help">Help</a>
"""
STYLE = """
@import "https://fonts.example.com/roboto.css";
.logo { background: url(data:image/png;base64,iVBORw0KGgo=); }
.till { background: url('/till.svg'); }
.map { background: url(https://maps.example.com/tile.png) }
"""


def test_what_the_screens_ask_of_the_internet_by_themselves(tmp_path):
    (tmp_path / "styles").mkdir()
    (tmp_path / "index.html").write_text(PAGE)
    (tmp_path / "styles" / "shop.css").write_text(STYLE)

    assert asked_of_the_internet(tmp_path) == [
        "//cdn.example.com/chart.js",
        "https://fonts.example.com/css?family=Inter",
        "https://fonts.example.com/roboto.css",
        "https://maps.example.com/tile.png",
    ]
