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
- The disk breaks one day, and with it go the sales of two years.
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
| The windows of the system: choosing a folder or a file, showing one | ✔ | |
| The settings, the log, the API and the screens | | ✔ |
| Copying the database, migrating it, putting the copy back | | ✔ |
| Making the backups and restoring one | | ✔ |
| The loops, and the programs in other languages | | ✔ |

In `sincpro_framework/entrypoints/desktop/` they are three parts, each with the layers of the framework:

| Part | What it is | Who has it |
|---|---|---|
| `core/` | Python: the backend, with its data, its backups and its API | The customer |
| `runtime/` | Rust: the window, which opens, closes and updates the program | The customer |
| `delivery/` | Python: what checks, builds, tests and releases the program | Our machines alone |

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
    B->>D: the backup somebody asked for, folders, log, desktop.yml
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
A version is downloaded when the person asks, or alone if they prefer so in `desktop.yml`; what is cut goes on
from where it was, that day or the next one. It is installed when they close the program, or now. Never in the
middle of a sale. Only the last version is downloaded: it is the whole program, with every migration since
the first.

**It is tested as it is delivered.** `test` installs what `build` made, opens it with an empty data
folder, and drives the real window over that same packed program with the project's own tests. `release`
refuses what was not tested, or changed afterwards. The tests, pytest and the tools of a delivery never
travel to a customer.

**It carries what the project asks for.** That is what `pyproject.toml` declares, what was loaded with the
project, and what each of them needs. Whatever else is installed on the machine that builds stays there. A
package that the project's code imports and does not declare stops `build`, which says its name and who
imports it: found by a customer, it would stop a sale.

### The day something goes wrong

| What happened | What the person sees | What is done |
|---|---|---|
| The power goes while they sell | It opens as always, with every sale it had confirmed | Each one is on the disk before the screen says so |
| A migration fails | The error with its number, and *Back to version 3.5.0* | The copy is already back. The runtime installs the previous package, with no internet |
| The power goes while it is updated | It opens a little later | The copy is put back, and the update runs again |
| The internet goes while it is downloaded | How much of it there is, and that nobody answers | It goes on from there by itself, when there is internet again |
| The new program does not start | The same page, which is the runtime's own | The previous package is installed. The data was not touched |
| The power goes while it is installed, or an antivirus deletes a file | That the program is not whole, and *Install version 4.0.0 again* | Half of a program is not started. Its package is installed again, with no internet |
| They open it while Windows installs it | *Installing version 4.0.0…* | The window waits for the installer, and then opens the screens |
| The backend ends while they work | The screens stay; for some seconds they do not answer | It is started again, on the same address. The fourth time in a minute, the runtime's page asks |
| Somebody broke `desktop.yml` | The file, the line, and what cannot be used | Nothing is overwritten; *Try again* reads it again |
| An older program finds newer data | Which version it needs, and *Open the copy of version 3.5.0* | The newer database is set aside, never deleted |
| The disk is full | That there is no room to update | Nothing was touched |
| The database cannot be read | That it cannot, and *Open the backup of 30 December* | The backup opens. What was there is set aside, for somebody may still save something of it |
| The computer breaks | In another one, the shop with nothing in it | The person chooses the disk of their [backups](#the-backups), and everything is there |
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

from sincpro_framework import DataTransferObject, Feature, BoundedContext, entrypoints
from sincpro_framework.data_layer.migrations import BoundedContextMigrations, Migrations
from sincpro_framework.data_layer.orm import Repository, map_aggregates, template_table
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)
from sincpro_framework.ddd import Entity, EntityReads, ResponsePaginatedQuery, Search
from sincpro_framework.entrypoints.desktop import (
    DesktopApplication,
    DesktopBackup,
    DesktopDatabase,
    desktop_backups,
    desktop_folders,
)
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

database = DesktopDatabase("main.sqlite3")
settings = build_config_obj(ShopSettings, str(desktop_folders().settings), "shop")

sales = BoundedContext("shop", log_after_execution=False)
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

### The backups, for its screens

Who may make one, and who may restore it, is of the product: it exposes them as anything else.

```python
class CommandBackUp(DataTransferObject):
    folder: Path


class ResponseBackUp(DataTransferObject):
    backups: list[DesktopBackup]


@sales.feature(CommandBackUp)
@entrypoints.rest.post("/backups")
class BackUp(Feature):
    def execute(self, dto: CommandBackUp) -> ResponseBackUp:
        backups = desktop_backups()
        backups.use_folder(dto.folder)       # it is remembered: from here on they are made alone
        backups.make()                       # and this one, now
        return ResponseBackUp(backups=backups.made())
```

### The application

This is the whole of what a product writes to be a program.

```python
shop_migrations = BoundedContextMigrations("shop", Path("migrations"))
shop_migrations.store("main", AlembicEngine(tables.metadata, database))
migrations = Migrations([shop_migrations])

application = DesktopApplication(
    gateway=entrypoints.RestGateway([sales]),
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

    another_disk = tempfile.mkdtemp()
    made = screens.post("/api/shop/backups", json={"folder": another_disk}).json()["backups"]
    assert Path(made[0]["file"]).parent == Path(another_disk)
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
python -m sincpro_framework.entrypoints.desktop run                      # in the browser, from the sources
python -m sincpro_framework.entrypoints.desktop check                    # what would stop a build or a customer
python -m sincpro_framework.entrypoints.desktop build                    # the installer of this system
python -m sincpro_framework.entrypoints.desktop test                     # that program, installed and driven
python -m sincpro_framework.entrypoints.desktop release --channel beta   # the files the installed ones read
```

**Develop** with `run`. It is the same start a customer has — the copy, the migrations, the log, the
programs — and needs no Rust. Its data is in a folder of its own, `com.example.shop.development`: the
same product installed on that machine finds what it saved as it left it. `--screens
http://127.0.0.1:5173` shows the screens of their development server, which sends `/api` to the port of
`--port`.

**Build** once on each system: an installer is made where it is used. `build --draft` makes one to try on
this same machine, with no key; it is never released.

What a customer installs has no file of the project's code: the backend is what it was compiled to. Of its
text only what the framework reads from it travels — each condition (`readonly_when=lambda sale: …`) and what
each `@compute` returns —, and the steps of the migrations. So it does for the packages that import
`sincpro_framework`; one of another package is written in the project instead.

**Release** once every system is built and tested. It writes `<version>/release.json` and the file of the
channel, `channels/stable.json` or `channels/beta.json`, beside the packages, and prints what to upload, in
order. Passing a version from `beta` to `stable` builds nothing, and offering an older one again withdraws
the later one.

### Where the versions are

`updates.address` is any server of static files over HTTPS: a bucket, a folder of a web server. One that knows
nothing of HTTP ranges, which is rare, gives a download that was cut from the beginning again. An open source
product needs no server, for the releases of GitHub are one: a tag for each version, with its files, and
another called `channels`.

```yaml
updates:
  address: https://github.com/example/shop/releases/download
  public_key: update.key.pub
```

A machine that never has internet is updated by hand, with the installer of the new version on a memory stick,
over the program that is there. Its next start is the one of any update: the copy, and then the migrations.

### From CI

The commands are called from the project's `Makefile`. CI calls `publish` on a machine of each system, and
`offer` once, when the packages of all of them are up:

```make
VERSION := $(shell poetry version --short)
PACKAGES := dist/desktop/packages

publish:
	poetry run python -m sincpro_framework.entrypoints.desktop build
	poetry run python -m sincpro_framework.entrypoints.desktop test
	gh release upload $(VERSION) $(PACKAGES)/$(VERSION)/*

offer:
	gh release download $(VERSION) --dir $(PACKAGES)/$(VERSION)
	poetry run python -m sincpro_framework.entrypoints.desktop release --channel stable --notes notes.md
	gh release upload $(VERSION) $(PACKAGES)/$(VERSION)/release.json --clobber
	gh release upload channels $(PACKAGES)/channels/stable.json --clobber
```

`build` leaves a `<system>.json` beside each package, and it travels with them: it is how `release` knows that
they were tested, and that nobody changed them since. The tag of a candidate is the name of its folder,
`4.0.0-rc.1`.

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
pytest_plugins = ["sincpro_framework.entrypoints.desktop.delivery.plugin"]

# tests/desktop/test_sales.py
from selenium.webdriver.common.by import By

def test_a_sale_is_there_the_next_day(desktop):
    desktop.open().find_element(By.ID, "sell").click()
    desktop.close()

    assert desktop.open().find_element(By.ID, "count").text == "1"
```

`python -m sincpro_framework.entrypoints.desktop test` runs them, and what follows it is for pytest: `test -k sale`. A
plain `pytest` skips them. One that fails says what the program wrote in its logs, and names the folder
where they are with its data and the picture of the window.

They open the same `backend/` and the same `web/` the customer gets. The window is compiled twice: the one
that is delivered has no way to be driven, because any program of the machine could use it. So `test`
also installs and opens the delivered one, as a person does, until its screens are there.

What a person chooses in a window of the system, no driver reaches: `desktop.chosen = tmp_path`, before
`open()`, is what `chooseFolder()` answers. On macOS the driver takes the place of the program when a page
opens another window or asks for a file, and nothing opens: those are tested on Windows and on Linux.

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
await program.chooseFolder();               // the path a person chooses in a window of the system, or null
await program.openDataFolder();             // the Finder or the Explorer, on the customer's files
await program.restart();                    // closes the backend, and opens the program again
```

While there is a version to install, `state().update` says which, its notes, its `stage` — `offered`,
`downloading`, `downloaded`, `waits_for_close` —, how much was `received`, from 0 to 100, and the `problem` of
the last attempt: `no_answer`, `not_verified`, `nothing_to_install` or `failed`. A refused call rejects with
`{ code, message }`.

**The rest is a browser with no bars.** Dragging a row or a file, copying and pasting, `Ctrl +` and `Ctrl -`
work as on the web. An outside address opens in the person's browser, and a file the screens export goes to
their *Downloads*. macOS asks the person the first time a screen wants the microphone or the camera, and the
first time the program looks for a printer or another device on the network.

**`window.open()` opens another window**: the one the customer sees, on the second screen of the till, where
what is charged arrives by the [live changes](changes.md), at `/api/changes`. Every window opens where the
person left it, and it is known by the path of its page: the first screen opens `/customer` each morning, with
nobody asking, and it is on its place. `window.close()` closes the window that asks for it; in the first one,
the program.

No page has an `await` outside of a function: `begin()`, and not `await begin()`. On Linux and on macOS, when
a window closes before that wait ends, the engine goes round it for ever, and the window that opened it stops
too.

Four things are not as in a browser:

- A page of outside is not shown inside, in an `iframe` either.
- `alert()`, `confirm()` and `prompt()` show nothing on macOS, and answer as who says no. A screen asks with a
  dialog of its own.
- `requestFullscreen()` is not on macOS: the green button of the window does it.
- What the screens bring from the internet to open — a font, a script — is missing the day there is none.
  `build` says what it is.

`window.print()` prints the page. What is only for the paper — a receipt, a report — is on the page with a
style for it, `@media print`, or in a window of its own, that prints itself and closes: `onload = () =>
print()` and `onafterprint = () => close()`. A hidden `iframe`, which some libraries use, prints nothing on
macOS.

## The customer's machine

The program is installed for one user and asks for no administrator. Its data is apart, so updating and
uninstalling leave it: `%LOCALAPPDATA%\com.example.shop` on Windows, `~/Library/Application
Support/com.example.shop` on macOS and `~/.local/share/com.example.shop` on Linux. The uninstaller of Windows
deletes it only when the person ticks its box, and says yes again when it is asked.

```text
desktop.yml            the customer's settings
main.sqlite3           a database of the project
files/                 its photos and its documents
installation.json      what the program remembers: its port, and the version that opened the data
windows.json           where the person left each window
updating.json          only while an update has not finished
copies/                main_of_3.5.0_before_4.0.0.sqlite3, and the ones of the two updates before
packages/              the next program and the previous one, to install with no internet
browser/               what the screens store by themselves
logs/                  what happened, to read or to send in a report
```

Once the program is closed, each database is one file with everything in it: who copies `main.sqlite3` by
hand has the sales of that day.

`desktop.yml` is written the first time, from the manifest's `settings`. A version that brings new sections
adds them below what the person wrote. An older Notepad saves it in the encoding of the machine: it is
understood, and saved as UTF-8 with the same text. The section `desktop` is the framework's:

```yaml
desktop:
  updates:
    channel: stable      # or beta
    download: ask        # or automatic: downloaded at once, installed when the person says
  backups:
    every_hours: 4       # one is made while the program is open, once its folder is chosen
    retained: 30         # the last ones of this machine that stay there
```

It is for who installs the program. What the shop changes by itself — its name, its printer — is a table of
the project with a screen, as any other.

To open with the machine, the program goes among the startup items of the system, as any other.

Every error has a number, the `trace_id`: it is on the screen and in every line of the log about it. Nobody
sees the console of a customer, so what fails in the screens is in the log too, each thing once an hour: an
error nobody caught, a file that did not load. *Save a report* puts the logs, the version and the system in
one file the person can send. It carries neither the data nor the settings.

**The API answers only to the window.** It listens on `127.0.0.1` and asks for the key of this start, which
the runtime gives the backend on its standard input and the page has in a cookie no script reads. The
page can call the functions above and nothing else of the runtime. A package is verified when it is
downloaded and again when it is installed.

### The backups

A **copy** is beside the data, for the day an update fails. A **backup** is for the day the computer does: one
file, `com.example.shop 4.0.0 TILL-1-7f3a 2026-12-30 081502.zip`, on another disk — a memory stick, a folder
of the network, or one that a program of the person takes to the internet. It has the databases, the settings
and the files of the project.

The person chooses the folder once, with `chooseFolder()`. From then on the program makes one every four hours
while it is open, and a product makes one more when it matters: when the cash is closed. The screens show
`last`, which is known also while the disk is not connected. That is how a person notices that the memory
stick was taken out in March.

**Restoring one is also how the data goes to another computer**: install the program there, choose the folder,
and restore. `restore(file)` takes everything out of it and changes nothing; the next start puts it in the
place of the data, which goes to `copies/`, and migrates it as an update does. So the screens end with
`restart()`:

```js
const folder = await program.chooseFolder();
if (folder) await shop.useBackupFolder({ folder });
...
await shop.restoreBackup({ file });
await program.restart();
```

A file that is no backup, one that is damaged, one of another program and one that a later version made are
refused, each with its reason, and nothing changes. When the data cannot be read there are no screens to ask
from, so the runtime's own page offers the last backup, or any other one the person chooses.

A backup is not encrypted: who has the file has the data. Several tills may write in one folder, and none
removes what is of another.

## Extend it

### What a server has beside it

A product that is also on the web finds each of those things on this machine:

| On a server | Here |
|---|---|
| A bucket, for the photos and the documents | [`files`](../application_components/object-storage.md): a folder of the data. A record answers the address of each one of its own, and the backups take them |
| Redis, for the drafts, the sessions and what is done once | The memory of the program, until it is closed. In a table of the project they are there the next day |
| A schedule at night | At night the machine is off: the closing of each day is a `Poll` that asks the database which ones are missing |
| Its users, and what each one may do | The same. The key says that the window is the one that asks; [`auth`](../application_components/identity/README.md) says who is at it |

```text
remembered = template_table.key_value_table("remembered", tables.metadata)
store_context_in(DatabaseKeyValue(database, remembered))

application = DesktopApplication(
    gateway=gateway,
    migrations=migrations,
    files=ObjectStorage(LocalObjectStore(desktop_folders().files), secrets.token_hex()),
)
```

### The machines of a shop

A device is an adapter in Python, called by a feature as any other:

| Device | How it is reached | With |
|---|---|---|
| A barcode scanner, a card reader that types | It is a keyboard: the field that has the focus reads it | Nothing |
| A ticket printer | Its own commands, over the network, USB, a serial port or the queue of the system | [python-escpos](https://python-escpos.readthedocs.io) |
| A cash drawer | It hangs from the ticket printer, which opens it | The same: `printer.cashdraw(2)` |
| Any other printer | The one of the system, with its own window | `window.print()` in the screens |
| A scale, a customer display, a sensor with a cable | A serial port | [pyserial](https://pyserial.readthedocs.io) |
| One whose maker gives a program or a library in another language | A program of the manifest | `programs`, below |
| A sensor of another machine, a Raspberry Pi | The API of a [service](README.md) on that one, with its own users | An [HTTP client](../application_components/reliability/http-client.md) |

```text
class NetworkTickets:
    """The ticket printer of the shop, by its address."""

    def print(self, receipt: Receipt) -> None:
        printer = Network(settings.printer, timeout=5, profile="TM-T20II")
        try:
            printer.textln(receipt.title)
            printer.qr(receipt.address)
            printer.cut()
        finally:
            printer.close()
```

A device that has to be read all day is a loop: `Poll(timedelta(seconds=1), read_the_scale)`. A library that
looks for its own files by name says, in the packed program, that one is missing: `python-escpos` is one of
them, and the manifest names it — `collected_packages: [escpos]`. So the test of the window prints a
receipt too.

### Work that waits, and programs in other languages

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

**A machine with no window** — a small server, a Raspberry Pi that reads sensors — runs the same backend from
a console: `example-shop-backend run`, with the options of `run` but `--screens`. Its loops work, and its API
answers on that machine. As a service that opens with it, on Linux:

```ini
[Service]
User=shop
ExecStart=/opt/example-shop/backend/example-shop-backend run --no-browser
Restart=always

[Install]
WantedBy=multi-user.target
```

**Another server.** `application.app()` answers the ASGI application, with its API at `/api` and the screens
it is given, for a project that serves it in its own way.

## Reference

### `sincpro_framework.entrypoints.desktop`

| Symbol | Role |
|---|---|
| `DesktopApplication(gateway, migrations=None, loops=(), programs=(), retained_copies=3, files=None)` | What a product declares. `gateway` is a gateway with an `app()`, or an ASGI application. |
| `.app(screens=None, key=None)` | The ASGI application: the API at `/api`, and the screens. With no key it asks nothing of who calls. |
| `DesktopDatabase(name, **options)` | The [`Database`](../core/persistence/README.md) of a file of this machine, with its options: what is saved is on the disk, and a moment is read with its zone. |
| `desktop_folders()` | `DesktopFolders` of this installation: `.data`, `.settings`, `.files`, `.copies`, `.logs`. |
| `desktop_backups()` | `DesktopBackups` of this installation: `.folder`, `.last`, `.use_folder(folder)`, `.make()`, `.made()`, `.restore(file)`. |
| `DesktopBackup`, `BackupFacts` | A backup and its file; what it is: `identifier`, `version`, `machine`, `moment`. |
| `desktop_program(name)` | `DesktopProgram` of the manifest: `.path`, `.address`, `.key`, `.run(arguments)`. |
| `UnknownInstallation`, `UnknownProgram` | Nobody said which program this is; no program of the manifest has that name. |
| `BackupRefused` | A backup was not made or not restored, with the reason: `BackupFolderMissing`, `BackupWithoutRoom`, `NotABackup`, `BackupIsNewer`. |

The name of a database ends in `.sqlite3` and has no folder: every file of the data folder that ends so is
copied before an update. One that would not be is refused.

### The command line

`python -m sincpro_framework.entrypoints.desktop [--project <folder>] <command>`. It ends with 1 when it is refused, with a
sentence for each reason.

| Command | Options | Answers |
|---|---|---|
| `run` | `--data-folder`, `--port`, `--use-copy`, `--restore <backup>`, `--no-browser`, `--screens <address>` | The address, with the key of this start |
| `check` | | A sentence for each problem: a model without its migration, one edited after it was sealed, a missing tool, a path with nothing in it, a packed file that asks for a newer system |
| `build` | `--draft` | The files of `dist/desktop/packages/<version>/`, or the package that is used and not declared |
| `test` | `<pytest arguments>` | What pytest says |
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

One machine, one database: several tills over the same data need a server. Two accounts of a machine are two
installations, each with its data.

`build` signs with no certificate of Microsoft or Apple.

On a Linux with Wayland the system decides where a window goes: only its size is remembered.

The oldest system a program opens on is also the one its Python and its libraries were made for: `build` reads
every packed file and refuses one that asks for more than `minimum_system`. A build for older machines runs on
a Python and on libraries made for them, as the installer of python.org. That one brings its SQLite too. A
Python that uses the one of macOS, as those of pyenv, does not wait for the disk in each sale: a cut of the
power may take the last ones, and never damages the database.

[Live changes](changes.md) · [Workers](workers.md) · [Migrations](../core/persistence/migrations.md) ·
[Entrypoints](README.md)
