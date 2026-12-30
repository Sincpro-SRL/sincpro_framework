"""The versions of the example shop, made as its developer makes them.

3.5.0   a sale has a number and a total
4.0.0   and who bought: its migration adds the column
4.1.0   its migration fails on the machine of the customer
"""

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.adapters.window import TAURI
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.tools import tool

EXAMPLE = Path(__file__).parents[1] / "example"
FAILS_WITH_SALES = """\
def upgrade() -> None:
    removed = op.get_bind().exec_driver_sql("DELETE FROM sale").rowcount
    if removed:
        raise RuntimeError(f"{removed} sales have no discount")


def downgrade() -> None:
    pass
"""


def replace(file: Path, old: str, new: str) -> None:
    """Change what is once in `file`."""
    text = file.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{file} has {text.count(old)} times {old!r}"
    file.write_text(text.replace(old, new), encoding="utf-8")


def new_key(folder: Path) -> Path:
    """A pair of signing keys with no password: `update.key`, and its public half beside it."""
    key = folder / "update.key"
    command = [tool("npx"), "--yes", TAURI, "signer", "generate", "--ci", "-w", str(key)]
    subprocess.run([*command, "-p", ""], check=True, capture_output=True, cwd=folder)
    return key


def copy_of_the_shop(folder: Path, address: str, key: Path) -> Path:
    """The example in a folder of its own, with its scale compiled and its updates at `address`."""
    left = shutil.ignore_patterns("dist", "__pycache__", "node_modules", "scale", "scale.exe")
    shutil.copytree(EXAMPLE, folder, ignore=left)
    shutil.copy2(key.with_name(f"{key.name}.pub"), folder / "update.key.pub")
    manifest = folder / "desktop.build.yml"
    replace(manifest, "https://downloads.example.com/shop", address)
    if sys.platform == "darwin" and "CI" not in os.environ:
        # the libraries a developer installs with Homebrew are made for this very system
        replace(manifest, 'macos: "14.0"', f'macos: "{platform.mac_ver()[0]}"')
    ending = ".exe" if sys.platform == "win32" else ""
    program = f"tools/scale{ending}"
    subprocess.run(
        ["rustc", "--edition", "2024", "-O", "tools/scale.rs", "-o", program],
        check=True,
        cwd=folder,
    )
    return folder


def _with_the_migrations(folder: Path, code: str) -> str:
    """Run `code` with the `migrations` of the shop, in its folder; answers what it printed."""
    environment = {**os.environ, "SINCPRO_DESKTOP_DATA_FOLDER": str(folder / "dist" / "data")}
    ended = subprocess.run(
        [sys.executable, "-c", f"from shop_desktop import migrations; {code}"],
        capture_output=True,
        text=True,
        cwd=folder / "backend",
        env=environment,
    )
    assert ended.returncode == 0, ended.stderr
    return ended.stdout


def _write_migration(folder: Path, message: str) -> Path:
    """A step the framework writes from what changed in the models; answers its file."""
    written = f"migrations.revision('shop', 'main', {message!r})"
    code = f"migrations.upgrade(); print({written}.file)"
    name = _with_the_migrations(folder, code).split()[-1]
    return folder / "backend/shop/migrations/main" / name


def next_version(folder: Path) -> Project:
    """3.5.0 to 4.0.0: a sale has who bought, and the heading of the screens is another."""
    replace(folder / "pyproject.toml", 'version = "3.5.0"', 'version = "4.0.0"')
    sales = folder / "backend/shop/sales.py"
    replace(
        sales, "    total: int = 0\n\n\n", '    total: int = 0\n    customer: str = ""\n\n\n'
    )
    replace(
        sales,
        "from sqlalchemy import Column, Integer\n",
        "from sqlalchemy import Column, Integer, Text\n",
    )
    column = '            Column("total", Integer, nullable=False),\n'
    replace(
        sales,
        column,
        f'{column}            Column("customer", Text, nullable=False, server_default=""),\n',
    )
    replace(
        folder / "web/src/index.html",
        "<h1>Example Shop</h1>",
        "<h1>Example Shop, the new one</h1>",
    )
    _write_migration(folder, "who bought")
    return read_project(folder)


def broken_version(folder: Path) -> Project:
    """4.0.0 to 4.1.0: its migration runs with no data, and fails with the one of a customer."""
    replace(folder / "pyproject.toml", 'version = "4.0.0"', 'version = "4.1.0"')
    step = _write_migration(folder, "discounts")
    before, _, _ = step.read_text(encoding="utf-8").partition("def upgrade() -> None:")
    step.write_text(f"{before}{FAILS_WITH_SALES}", encoding="utf-8")
    _with_the_migrations(folder, "migrations.hash()")
    return read_project(folder)
