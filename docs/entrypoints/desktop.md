# Desktop

The desktop entrypoint takes an application made with the web and Python to the customer's own
machine: one installer for each system, a window, and the data beside the program. It works with
or without internet. A new version is offered, never imposed, and an update that fails leaves the
version and the data that worked.

## The problem

A shop sells all day in a street where the internet comes and goes. The product it needs already
exists: it is the one the company serves on the web, with its sales, its customers and its
receipts. Here it has to live on the till, and the person who installs it knows how to double-click
a file and nothing else.

The usual first version is the server, copied. Somebody installs Python and Node on the machine,
starts a script and opens `localhost` in the browser. It sells on the first day. Then:

- An update is a visit. Files of two versions end up mixed in one folder.
- The new version adds a column, the migration stops half-way, and the shop does not open. Nobody
  copied the database before.
- The power goes during that migration. The next start finds a database that is neither the old
  one nor the new one.
- It fails, and what the person can say on the phone is "it does not open".
- Any other program of the machine can call the API, because it listens on a port and asks nothing.
- Every test passed. They ran on the sources, and the customer received something else: a packed
  program, with another Python, that nobody had opened.

## The engineering concept

A **local-first** product owns its data where it is used; the network is a convenience. Three ideas
make one that lasts:

**A shell and a sidecar.** A small native program owns what the operating system cares about: the
window, the icon, one instance, replacing files. The product runs beside it, in a process of its
own. Either can end without taking the other with it.

**Immutable releases.** A version is one package with everything it needs. Updating replaces it
whole, so there is nothing to upgrade on the machine of a customer, and going back is installing the
previous package. The package is signed, and the program verifies it before it trusts it.

**Migration at the start.** What the installer did is not known: a double click, a USB stick, an
automatic update. The program that opens compares itself with its data, copies it, and brings it to
its version before it serves anything.

## How the industry solves it, and the alternatives

| Approach | What it gives | What it costs |
|---|---|---|
| [Electron](https://www.electronjs.org) | One browser and one Node in every program, the same on every system | 100 MB more in each, a backend in JavaScript, or Python as a second runtime nobody helps with |
| [Tauri](https://tauri.app) with its backend in Rust | A window of some 10 MB over the browser of the system, an updater with signatures | The business written again in Rust |
| [pywebview](https://pywebview.flowrl.com) and [PyInstaller](https://pyinstaller.org) | A window opened from Python | The process that updates the program is the program: no updater, no way back, and with Python broken there is no window to say so |
| A progressive web app | Nothing to install, offline screens | The business has to run in the browser, over a storage the browser may delete |
| The server on the machine, and a browser | Nothing new to build | Everything of the list above |

All of them put a window on a screen. What separates them is what happens on the day of an update.

## How Sincpro does it, and why

**The product is the one of the web.** Its buses, its gateway, its migrations and its screens do not
change. `DesktopApplication` joins them, a manifest says what is packed, and five commands take it to
the customers. Rust appears where Python cannot reach, inside the framework: no product writes any.

**What has to work while Python is off, broken or being replaced belongs to the runtime; everything
else belongs to Python.** The runtime is a Rust program made with Tauri, the same for every product.
It never touches the database. Python never replaces the program.

| Responsibility | Runtime | Python |
|---|:---:|:---:|
| The window; opening the program twice shows the one already open | ✔ | |
| Starting and closing the backend, and starting it again when it ends by itself | ✔ | |
| Looking for a version, downloading it, verifying it, replacing the program, going back | ✔ | |
| Telling what went wrong when the screens cannot open; saving the report | ✔ | |
| The settings, the log, the API and the screens | | ✔ |
| Copying the database, migrating it, putting the copy back | | ✔ |
| The loops, and the programs in other languages | | ✔ |

**There is one start.** The first opening, an ordinary morning and the opening after an update are the
same steps; on an ordinary morning there is nothing to migrate.

```mermaid
sequenceDiagram
    participant P as Person
    participant R as Runtime (Rust)
    participant B as Backend (Python)
    participant D as Data

    P->>R: opens the program
    R->>R: shows its own page: "Preparing…"
    R->>B: starts it, with the key of this start
    B->>D: folders, log, desktop.yml
    opt an update did not finish
        B->>D: puts its copy back
    end
    opt there are migrations
        B->>D: copies each database, writes updating.json
        B-->>R: preparing "add currency" (2 of 3)
        B->>D: migrations.upgrade(), removes updating.json
    end
    B->>B: loops, programs, API and screens
    B-->>R: ready, on its port
    R->>P: the screens
```

**The data is copied before it is touched.** `updating.json` names the copy, and it is there only while
an update has not finished. A start that finds it puts the copy back before anything else: the cut of
power between two steps leaves a database that looks clean and is half-way. The copies are made and put
back with SQLite's own backup, so they hold what was still in its write-ahead log.

**An update is an offer.** The program looks for one when it opens and every six hours. No answer from the
server of the updates is an ordinary day: it looks again in some minutes, for the internet comes and goes.
A version is downloaded when the person asks, or alone if they prefer so in `desktop.yml`; it is installed
when they close the program, or now. Never in the middle of a sale. Only the last version is downloaded: it
is the whole program, with every migration since the first.

**It is tested as it is delivered.** `test` installs what `build` made, opens it with an empty data
folder, and drives the real window over that same packed program with the project's own tests. `release`
refuses what was not tested, or changed afterwards. The tests, pytest and the tools of a delivery never
travel to a customer.

### The day something goes wrong

| What happened | What the person sees | What is done |
|---|---|---|
| A migration fails | The error with its number, and *Back to version 3.5.0* | The copy is already back. The runtime installs the previous package, with no internet |
| The power goes half-way | It opens a little later | The copy is put back, and the update runs again |
| The new program does not start | The same page, which is the runtime's own | The previous package is installed. The data was not touched |
| The power goes while it is installed, or an antivirus deletes a file | That the program is not whole, and *Install version 4.0.0 again* | Half of a program is not started. Its package is installed again, with no internet |
| They open it while Windows installs it | *Installing version 4.0.0…* | The window waits for the installer, and then opens the screens |
| The backend ends while they work | The screens stay; for some seconds they do not answer | It is started again, on the same address. The fourth time in a minute, the runtime's page asks |
| Somebody broke `desktop.yml` | The file, the line, and what cannot be used | Nothing is overwritten; *Try again* reads it again |
| An older program finds newer data | Which version it needs, and *Open the copy of version 3.5.0* | The newer database is set aside, never deleted |
| The disk is full | That there is no room to update | Nothing was touched |
| It was noticed days later | | A corrected version is released: going back would lose the work |

## Executable example

Install the `desktop` extra. The blocks run top to bottom as one module, and a project splits them in
its files. A test gives the program a data folder of its own with one variable; without it, the
folder is the one `run` uses for the program that `desktop.build.yml` names.

### The context, over a database of this machine

```python
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Column, Integer
from sqlalchemy.orm import registry
from starlette.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework, entrypoints
from sincpro_framework.data_layer.migrations import ContextMigrations, Migrations
from sincpro_framework.data_layer.orm import (
    AlembicEngine,
    Database,
    Repository,
    map_aggregates,
    template_table,
)
from sincpro_framework.ddd import Entity, EntityReads, ResponsePaginatedQuery, Search
from sincpro_framework.desktop import DesktopApplication, desktop_folders
from sincpro_framework.settings import SincproConfig, build_config_obj

data = Path(tempfile.mkdtemp())
(data / "desktop.yml").write_text("shop:\n  title: Corner Shop\n")      # what a customer wrote
os.environ["SINCPRO_DESKTOP_DATA_FOLDER"] = str(data)


class ShopSettings(SincproConfig):
    """The section `shop` of the customer's desktop.yml."""

    title: str = "Shop"


@dataclass
class Sale(Entity):
    """One sale, in cents."""

    number: int = 0
    total: int = 0


tables = registry()
sale_table = template_table.entity_table(
    "sale",
    tables.metadata,
    Column("number", Integer, nullable=False),
    Column("total", Integer, nullable=False),
)
map_aggregates(tables, {Sale: sale_table})

folders = desktop_folders()
database = Database(folders.database("main.sqlite3"))
settings = build_config_obj(ShopSettings, str(folders.settings), "shop")

sales = UseFramework("shop", log_after_execution=False)
sales.add_dependency("repository", Repository(database))


class CommandSell(DataTransferObject):
    number: int
    total: int


class ResponseSell(DataTransferObject):
    title: str


@sales.feature(CommandSell)
@entrypoints.rest.post("/sales")
class Sell(Feature):
    repository: Repository

    def execute(self, dto: CommandSell) -> ResponseSell:
        self.repository.save(Sale(number=dto.number, total=dto.total))
        return ResponseSell(title=settings.title)


class ResponseSales(ResponsePaginatedQuery):
    sales: list[Sale]


class QuerySales(Search[Sale, ResponseSales]): ...


@sales.feature(QuerySales)
@entrypoints.rest.get("/sales")
class SaleReads(EntityReads[Sale]): ...
```

### The application

This is the whole of what a product writes to be a program.

```python
shop_migrations = ContextMigrations("shop", Path("migrations"))
shop_migrations.store("main", AlembicEngine(tables.metadata, database))
migrations = Migrations([shop_migrations])

application = DesktopApplication(
    gateway=entrypoints.FastApiGateway([sales]),
    migrations=migrations,
)
```

### A fast test of it

Most of a product is tested without a window. A test prepares the data as the start does, and speaks to
the same API the screens speak to.

```python
migrations.revision("shop", "main", "sales")          # what a developer runs after a model changes
migrations.upgrade()

with TestClient(application.app()) as screens:
    sold = screens.post("/api/shop/sales", json={"number": 1, "total": 1500})
    assert sold.json() == {"title": "Corner Shop"}
    assert [sale["total"] for sale in screens.get("/api/shop/sales").json()["sales"]] == [1500]
```

## The manifest

`desktop.build.yml`, in the folder of the repository. Every path is written from there, and a key nobody
reads is refused.

```yaml
name: Example Shop                     # the window, the icon and the installed program
identifier: com.example.shop           # names the folder of the data: it never changes
icon: icon.png                         # a square PNG of 1024 pixels, or an SVG
backend: shop_desktop:application      # module:name of the DesktopApplication
backend_folder: backend                # what its modules are imported from
frontend_folder: web
frontend_output: web/dist              # static files, with an index.html
settings: settings.yml                 # the project's sections of desktop.yml, with their comments
minimum_system: { windows: "10.0.17763", macos: "14.0" }
updates:
  address: https://downloads.example.com/shop
  public_key: update.key.pub
programs:
  - name: scale
    path: tools/scale
tests: tests/desktop                   # the ones that open the window
```

**The version is the one of the Python project**, in its `pyproject.toml`: one number for the backend, the
screens and the window, which always travel together. A candidate is written for each reader in its own
way: `4.0.0rc1` in Python is `4.0.0-rc.1` in the installers.

The screens are **static files**: there is no Node on the customer's machine. Their build may be of any
framework that writes an `index.html`, and they speak to the API at `/api`, on their own address.

## From the sources to a customer

```text
python -m sincpro_framework.desktop run                      # in the browser, from the sources
python -m sincpro_framework.desktop check                    # what would stop a build or a customer
python -m sincpro_framework.desktop build                    # the installer of this system
python -m sincpro_framework.desktop test                     # that program, installed and driven
python -m sincpro_framework.desktop release --channel beta   # the files the installed ones read
```

**Develop** with `run`. It is the same start a customer has — the copy, the migrations, the log, the
programs — and needs no Rust. Its data is in a folder of its own, `com.example.shop.development`: the
same product installed on that machine finds what it saved as it left it. `--screens
http://127.0.0.1:5173` shows the screens of their development server, which sends `/api` to the port of
`--port`.

**Build** once on each system: an installer is made where it is used. `build --draft` makes one to try on
this same machine, with no key; it is never released.

**Release** once every system is built and tested. It writes `<version>/release.json` and the file of the
channel, `stable.json` or `beta.json`, beside the packages, and prints what to upload, in order. The
address is any server of static files over HTTPS. Passing a version from `beta` to `stable` builds nothing,
and offering an older one again withdraws the later one.

The commands are called from the project's `Makefile`, and CI calls that, on a machine of each system:

```make
desktop:
	poetry run python -m sincpro_framework.desktop build
	poetry run python -m sincpro_framework.desktop test
```

### The signing key

The installed programs accept only what one key signed. It costs nothing, and it is made once:

```text
npx @tauri-apps/cli signer generate --write-keys update.key
```

`update.key.pub` goes in the repository, and the manifest names it. The other half is a secret of the CI,
given to `build` as `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`, and stored in one
more place: **without it, the installed programs accept no other version, ever.**

It is not the certificate of Microsoft or Apple. Without one of those the system warns the person who
installs: on Windows, *More info* and *Run anyway*; on macOS, *Open Anyway* in *Privacy & Security*. The
updates that come after ask nothing.

## Test the window

A test of the window is an ordinary pytest test, in Python, with the driver of
[Selenium](https://www.selenium.dev/documentation/webdriver/). `desktop` opens the packed program, on a
data folder of the test:

```text
# tests/conftest.py
pytest_plugins = ["sincpro_framework.desktop.delivery.plugin"]

# tests/desktop/test_sales.py
from selenium.webdriver.common.by import By

def test_a_sale_is_there_the_next_day(desktop):
    desktop.open().find_element(By.ID, "sell").click()
    desktop.close()

    assert desktop.open().find_element(By.ID, "count").text == "1"
```

`python -m sincpro_framework.desktop test` runs them, and what follows `--` is for pytest. A plain `pytest`
skips them. One that fails says what the program wrote in its logs, and names the folder where they are
with its data and the picture of the window.

They open the same `backend/` and the same `web/` the customer gets. The window is compiled twice: the one
that is delivered has no way to be driven, because any program of the machine could use it. So `test`
also installs and opens the delivered one, as a person does, until its screens are there.

Test here what only the window has: that it opens, that the data stays, that a file is exported. And the
update your customers will go through: copy the data an older version left into `desktop.data_folder` before
`open()`, and look for it on the screens. The rest of the product is faster to test through its API, as above.

## What the screens may ask the program

The screens have two doors: Python, for the business; and the runtime, for the program itself.
`window.sincproDesktop` is there only inside the window, so a screen that is also served on the web shows
its *Updates* section when it exists.

```js
const program = window.sincproDesktop;

await program.state();                      // { version: "3.5.0", channel: "stable", update: null }
await program.updates.check();              // { version: "4.0.0", notes: "Faster receipts" }, or null
await program.updates.download();           // verified and stored: installing it needs no internet
await program.updates.installOnClose();
await program.updates.installNow();         // closes, replaces the program and opens it again
await program.saveReport();                 // the path of a zip in the person's Downloads
```

While there is a version to install, `state().update` says which, its notes, its `stage` — `offered`,
`downloading`, `downloaded`, `waits_for_close` —, how much was `received`, from 0 to 100, and the `problem` of
the last attempt: `no_answer`, `not_verified`, `nothing_to_install` or `failed`. A refused call rejects with
`{ code, message }`.

An outside address opens in the person's browser, and a file the screens export goes to their *Downloads*.

`window.print()` prints the page. What is only for the paper — a receipt, a report — is on the page with a
style for it, `@media print`, or in a window of its own that the page opens and prints. A hidden `iframe`,
which some libraries use, prints nothing on macOS.

## The customer's machine

The program is installed for one user and asks for no administrator. Its data is apart, so updating and
uninstalling leave it: `%LOCALAPPDATA%\com.example.shop` on Windows, `~/Library/Application
Support/com.example.shop` on macOS and `~/.local/share/com.example.shop` on Linux. The uninstaller of Windows
deletes it only when the person ticks its box, and says yes again when it is asked.

```text
desktop.yml            the customer's settings
main.sqlite3           a database of the project
installation.json      what the program remembers: its port, and the version that opened the data
updating.json          only while an update has not finished
copies/                main_of_3.5.0_before_4.0.0.sqlite3, and the ones of the two updates before
packages/              the next program and the previous one, to install with no internet
browser/               what the screens store by themselves
logs/                  what happened, to read or to send in a report
```

**To take the data to another machine**, close the program, copy that folder whole to its place there, and
install the program: the version that wrote it or a later one, which migrates it as an update does. The same
copy, on another disk, is the backup for the day this one breaks.

`desktop.yml` is written the first time, from the manifest's `settings`. A version that brings new sections
adds them below what the person wrote. An older Notepad saves it in the encoding of the machine: it is
understood, and saved as UTF-8 with the same text. The section `desktop` is the framework's:

```yaml
desktop:
  updates:
    channel: stable      # or beta
    download: ask        # or automatic: downloaded at once, installed when the person says
```

Every error has a number, the `trace_id`: it is on the screen and in every line of the log about it.
*Save a report* puts the logs, the version and the system in one file the person can send. It carries
neither the data nor the settings.

**The API answers only to the window.** It listens on `127.0.0.1` and asks for the key of this start, which
the runtime gives the backend on its standard input and the page has in a cookie no script reads. The
page can call the functions above and nothing else of the runtime. A package is verified when it is
downloaded and again when it is installed.

## Extend it

**Work that waits for the internet** is a [loop](workers.md), which runs while the program is open:

```text
application = DesktopApplication(
    gateway=gateway,
    migrations=migrations,
    loops=[Poll(timedelta(minutes=1), send_what_waited)],
    programs=["scale"],
    retained_copies=3,
)
```

**A program in another language** — a printer, a sensor, a fast calculation — is joined by what it is:

| What it is | How it is joined |
|---|---|
| A calculation | A Python package, installed with `pip` |
| A task that starts and ends | `desktop_program("converter").run(["in.tiff", "out.png"])` |
| Something always on | `programs=["scale"]`; Python starts it, starts it again if it ends, and ends it |

One that is always on reads one line of JSON on its standard input — `contract`, `key`, `port` and
`data_folder` —, listens on that port of `127.0.0.1`, asks for that key, and ends when its input closes. The
project calls it with an [HTTP client](../application_components/reliability/http-client.md):

```text
scale = desktop_program("scale")
sales.add_dependency("scale", HttpClient("scale", scale.address))
...
self.scale.get("/weight", headers={"authorization": f"Bearer {scale.key}"})
```

If it fails, the product goes on without it.

**A machine with no window** — a small server, a Raspberry Pi — runs the same backend from a console:
`example-shop-backend run`, with the options of `run` but `--screens`.

**Another server.** `application.app()` answers the ASGI application, with its API at `/api` and the screens
it is given, for a project that serves it in its own way.

## Reference

### `sincpro_framework.desktop`

| Symbol | Role |
|---|---|
| `DesktopApplication(gateway, migrations=None, loops=(), programs=(), retained_copies=3)` | What a product declares. `gateway` is a gateway with an `app()`, or an ASGI application. |
| `.app(screens=None, key=None)` | The ASGI application: the API at `/api`, and the screens. With no key it asks nothing of who calls. |
| `desktop_folders()` | `DesktopFolders` of this installation: `.data`, `.settings`, `.copies`, `.logs`, `.database(name)`. |
| `desktop_program(name)` | `DesktopProgram` of the manifest: `.path`, `.address`, `.key`, `.run(arguments)`. |
| `UnknownInstallation`, `UnknownProgram` | Nobody said which program this is; no program of the manifest has that name. |

A database has to end in `.sqlite3`: every file of the data folder that ends so is copied before an update.

### The command line

`python -m sincpro_framework.desktop [--project <folder>] <command>`. It ends with 1 when it is refused, with a
sentence for each reason.

| Command | Options | Answers |
|---|---|---|
| `run` | `--data-folder`, `--port`, `--use-copy`, `--no-browser`, `--screens <address>` | The address, with the key of this start |
| `check` | | A sentence for each problem: a model without its migration, one edited after it was sealed, a missing tool, a path with nothing in it, a packed file that asks for a newer system |
| `build` | `--draft` | The files of `dist/desktop/packages/<version>/` |
| `test` | `-- <pytest arguments>` | What pytest says |
| `release` | `--channel`, `--version`, `--notes <file>`, `--untested` | The files to upload, in order |

### The manifest

| Key | Meaning |
|---|---|
| `name`, `identifier`, `icon` | What the person sees, and the name of the folder of the data |
| `backend`, `backend_folder` | `module:name` of the application, and where its modules are |
| `backend_files` | Files of the backend that are not Python: a template, a certificate |
| `collected_packages` | Installed packages whose files travel whole, because they are looked for by name |
| `frontend_folder`, `frontend_output`, `frontend_command` | Where the screens are, where they are built, and with what: `npm run build` |
| `contract_folder` | Where the contract of each context is written before the screens are built, for the [generator of their client](contracts.md) |
| `settings` | The project's sections of `desktop.yml` |
| `minimum_system` | The oldest `windows` and `macos` it opens on. An older machine is not offered this version |
| `updates` | `address` and `public_key`. Without it, every version is installed by hand |
| `brings_webview` | The Windows installer carries WebView2, some 180 MB more, for a machine that never had internet |
| `programs` | `name` and `path` of each executable in another language |
| `tests` | The tests that open the window |

### Environment

| Variable | Meaning |
|---|---|
| `SINCPRO_DESKTOP_DATA_FOLDER` | The data folder, for a test or a second installation |
| `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | The key `build` signs with: its content, or its path |

### What is made on each system

| System | Built with | Installer | Updated with |
|---|---|---|---|
| Windows 10 and later | Rust, Node, Python | `-setup.exe` | The same installer, with no questions |
| macOS, Apple silicon | Rust, Node, Python | `.dmg` | `.app.tar.gz` |
| Linux | The same, and `webkit2gtk-4.1` | `.AppImage` and `.deb` | The same file it was installed with |

## Limits

One machine, one database: several tills over the same data need a server. The copies protect from an
update, not from a broken disk. The oldest system a program opens on is also the one its Python and its
libraries were made for: `build` reads every packed file and refuses one that asks for more than
`minimum_system`. A build for older machines runs on a Python and on libraries made for them, as the installer
of python.org.

On macOS, a version that was just installed opens behind the windows of the other programs, when there are
any: the person finds it in the Dock.

[Live changes](changes.md) · [Workers](workers.md) · [Migrations](../core/persistence/migrations.md) ·
[Entrypoints](README.md)
