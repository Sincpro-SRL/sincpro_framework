"""The runtime's side of a start: opens the backend of the example as the window does."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).parents[3]
EXAMPLE = Path(__file__).parents[1] / "example"
PROGRAM = """
import sys
from pathlib import Path
from sincpro_framework.entrypoints.desktop.core.entrypoint.packed import main
sys.exit(main(Path(sys.argv.pop(1)), sys.argv[1:]))
"""
"""What `build` writes as the first file of the packed program."""

SCALE = f"""#!{sys.executable}
import http.server, json, socketserver, sys, threading
launch = json.loads(sys.stdin.readline())
class Weight(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        allowed = self.headers.get("authorization") == f"Bearer {{launch['key']}}"
        self.send_response(200 if allowed else 403); self.end_headers()
        if self.path == "/break" and allowed: import os; os._exit(3)
        self.wfile.write(b'{{"grams": 250}}' if allowed else b"{{}}")
    def log_message(self, *arguments): print("weighed")
socketserver.TCPServer.allow_reuse_address = True
server = socketserver.TCPServer(("127.0.0.1", launch["port"]), Weight)
threading.Thread(target=server.serve_forever, daemon=True).start()
sys.stdin.read()
"""
"""A program in another language, as far as the backend can tell: it is told its port and its key in
one line, and ends when its input closes. An `HTTPServer` asks the network for the name of the machine
before it listens, and on the macOS of a CI that takes longer than a test waits."""


PATIENCE = 30
"""Seconds a test waits for what takes a moment here and several in a busy machine of a CI."""


def install_example(
    folder: Path, version: str = "3.5.0", backend: Path | None = None
) -> Path:
    """The package of the example as the build arranges it, its modules left as they are."""
    folder.mkdir(parents=True)
    (folder / "web").symlink_to(EXAMPLE / "web" / "src")
    (folder / "programs").mkdir()
    scale = folder / "programs" / "scale"
    scale.write_text(SCALE)
    scale.chmod(0o755)
    (folder / "backend").symlink_to(backend or EXAMPLE / "backend")
    facts = {
        "name": "Example Shop",
        "identifier": "com.example.shop",
        "version": version,
        "backend": "shop_desktop:application",
        "programs": ["scale"],
    }
    (folder / "application.json").write_text(json.dumps(facts))
    (folder / "settings.yml").write_text((EXAMPLE / "settings.yml").read_text())
    return folder


class OpenedBackend:
    """One start, from the first line to the last."""

    def __init__(
        self,
        program: Path,
        data: Path,
        key: str = "k3y",
        use_copy: bool = False,
        restore: Path | None = None,
    ):
        self.key = key
        environment = {**os.environ, "PYTHONPATH": f"{program / 'backend'}:{ROOT}"}
        self.process = subprocess.Popen(
            [sys.executable, "-c", PROGRAM, program / "application.json"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
        launch = {
            "contract": 1,
            "key": key,
            "program_folder": str(program),
            "data_folder": str(data),
            "use_copy": use_copy,
        }
        self.write(launch | ({"restore": str(restore)} if restore else {}))
        self.said: list[dict[str, Any]] = []

    def write(self, line: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(line).encode() + b"\n")
        self.process.stdin.flush()

    def until(self, *states: str) -> dict[str, Any]:
        """Read lines until one of those states; every line has to be of the contract."""
        assert self.process.stdout is not None and self.process.stderr is not None
        for line in self.process.stdout:
            self.said.append(json.loads(line))
            if self.said[-1]["state"] in states:
                return self.said[-1]
        raise AssertionError(self.process.stderr.read().decode()[-3000:])

    def browser(self) -> httpx.Client:
        """A browser that went through the first address, with its cookie."""
        browser = httpx.Client(
            base_url=f"http://127.0.0.1:{self.until('ready')['port']}", timeout=PATIENCE
        )
        answered = browser.get(f"/start/{self.key}")
        assert (answered.status_code, answered.headers["location"]) == (303, "/")
        return browser

    def end(self, within: float = 12) -> tuple[int, str]:
        """Close its input: how it ended, and what it had printed."""
        assert self.process.stdin is not None and self.process.stderr is not None
        if not self.process.stdin.closed:
            self.process.stdin.close()
        printed = self.process.stderr.read().decode()
        return self.process.wait(within), printed
