---
name: sincpro-framework-desktop
description: Take a sincpro_framework application to the customer's own machine as a program — DesktopApplication, desktop.build.yml, `python -m sincpro_framework.entrypoints.desktop run|check|build|test|release`, the data folder with its copies and migrations, backups on another disk, updates and going back, window.sincproDesktop, ticket printers and scales, programs in other languages, and tests that drive the real window. Use whenever a task makes, packs, installs, updates, tests or releases a desktop or offline program (a point of sale, a till, a kiosk, a Raspberry Pi), or asks where such a program stores its SQLite database, settings or logs.
---

# sincpro-framework-desktop

The product is the one of the web — buses, a `RestGateway`, migrations and a single-page frontend —
installed on one machine, with SQLite and with or without internet. This skill stands alone; the deep doc
lives in the framework repository, not in the package: `docs/entrypoints/desktop.md`.

## Context

- **Two processes run on the customer's machine.** The *runtime*, a window made with Tauri that comes
  inside the framework, opens, closes and updates the program. The *backend* is the project's Python,
  packed. What has to work while Python is off, broken or being replaced belongs to the runtime;
  everything else to Python.
- **There is one start, and no update mode**: folders, log and settings; a copy of the data and its
  migrations when there are any; programs, loops, API and screens. The first opening, an ordinary day and
  the opening after an update are the same.
- **A project writes no Rust and no installer.** It writes a manifest and a `DesktopApplication`.
- **What it is not**: several machines over one database, or a way to synchronise with a server. A till that
  shares data needs a service.

## Abstractions

| Term | What it is | Import |
|---|---|---|
| `DesktopApplication` | What a product declares: its gateway, migrations, loops, always-on programs and how many copies stay | `sincpro_framework.entrypoints.desktop` |
| `DesktopDatabase` | The `Database` of a file of this machine: what is saved is on the disk, and a moment is read with its zone | `sincpro_framework.entrypoints.desktop` |
| `desktop_folders` | The folders of this installation: `.data`, `.settings`, `.files`, `.logs`, `.copies` | `sincpro_framework.entrypoints.desktop` |
| `desktop_backups` | Everything of the customer in one file on another disk: `.use_folder(folder)`, `.last`, `.make()`, `.made()`, `.restore(file)` | `sincpro_framework.entrypoints.desktop` |
| `desktop_program` | A program in another language of the manifest: `.address`, `.key`, `.run(arguments)` | `sincpro_framework.entrypoints.desktop` |
| `desktop.build.yml` | The manifest: what is packed, its name, its identifier, the oldest system, where updates are | — |
| `window.sincproDesktop` | What a screen may ask the program: `state()`, `updates.check/download/installOnClose/installNow()`, `saveReport()`, `chooseFolder()`, `openDataFolder()`, `restart()` | — |
| `desktop` | The pytest fixture that opens the packed program: `.open()` answers Selenium's driver, `.close()` closes as a person does | — |

## Where each file goes

```text
desktop.build.yml                 the manifest
icon.png                          a square PNG of 1024 pixels
update.key.pub                    the public half of the signing key; the other one is a secret of the CI
settings.yml                      the project's sections of the customer's desktop.yml, with comments
backend/shop_desktop.py           application = DesktopApplication(gateway=…, migrations=…)
backend/shop/                     the bounded contexts, as in any service
web/                              the frontend; its build writes static files
tools/                            programs in other languages, already compiled
tests/                            use cases and API: fast, no window
tests/desktop/                    the few that open the window
```

## Recipe

**1. The database and the settings live where the installation says.** Asked while the modules are
imported, in `infrastructure/`:

```python
database = DesktopDatabase("main.sqlite3")     # has to end in .sqlite3; it takes the options of Database
settings = build_config_obj(ShopSettings, str(desktop_folders().settings), "shop")
```

**2. Declare the application** in a module of its own, `backend/shop_desktop.py`:

```python
application = DesktopApplication(gateway=RestGateway([sales]), migrations=Migrations([shop_migrations]))
```

**3. Write the manifest.**

```yaml
name: Example Shop
identifier: com.example.shop          # names the data folder: it never changes
icon: icon.png
backend: shop_desktop:application
backend_folder: backend
frontend_folder: web
frontend_output: web/dist
settings: settings.yml
minimum_system: { windows: "10.0.17763", macos: "14.0" }
updates: { address: https://downloads.example.com/shop, public_key: update.key.pub }
tests: tests/desktop
```

**4. Develop in the browser**: `python -m sincpro_framework.entrypoints.desktop run --port 8000 --no-browser` beside the
frontend's development server with `/api` sent to it; open what `run --screens http://127.0.0.1:5173`
prints. It needs no Rust.

**To print** on the printer of the system, `window.print()` with a style for paper, `@media print`. Never from
a hidden `iframe`: on macOS it prints nothing. A ticket printer, its drawer and a scale are adapters in Python:
`python-escpos`, with `collected_packages: [escpos]` in the manifest, and `pyserial`. A barcode scanner is a
keyboard.

**5. Test first, at the right level.** A rule: a use case test. An answer: `TestClient(application.app())`,
with `SINCPRO_DESKTOP_DATA_FOLDER` pointing at a folder of the test. Only what the window alone has — the
data stays after closing, it prints, it updates — opens it:

```python
# tests/conftest.py
pytest_plugins = ["sincpro_framework.entrypoints.desktop.delivery.plugin"]

# tests/desktop/test_sales.py
def test_a_sale_is_there_the_next_day(desktop):
    desktop.open().find_element(By.ID, "sell").click()
    desktop.close()

    assert desktop.open().find_element(By.ID, "count").text == "1"
```

**6. A model changed?** Write its migration — `migrations.revision("shop", "main", "add currency")` — and never
edit or delete one that was released: a customer may jump from any version. `check` names what is missing.

**7. Give the person their backups.** The framework makes them; the product exposes them, with its own
permissions, and calls `make()` when the cash is closed:

```python
desktop_backups().use_folder(dto.folder)     # from chooseFolder(); from here on there is one every four hours
desktop_backups().restore(dto.file)          # nothing changes until the next start: the screen calls restart()
```

Show `desktop_backups().last` where everybody looks. In a test of the window, `desktop.chosen = tmp_path`
before `open()` is what the person chooses. Restoring is also how the data goes to another computer.

**8. What a server has beside it.** Photos and documents: `files=ObjectStorage(LocalObjectStore(
desktop_folders().files), secrets.token_hex())` in the `DesktopApplication`. Drafts that are there the next day:
`store_context_in(DatabaseKeyValue(database, table))`. The closing of each day: a `Poll` that asks which ones are
missing, for at night the machine is off.

**9. Another window.** The one the customer sees: the first screen opens `window.open("/customer")` when it
starts, and it is where the person left it. A receipt is a page of its own that prints itself and closes:
`onload = () => print()`, `onafterprint = () => close()`. What fails in a screen is in `logs/window.log`.
No screen has an `await` outside of a function: on Linux and macOS, a window that closes meanwhile stops the
one that opened it.

**10. Deliver**, on a machine of each system, from the `Makefile`:

```bash
python -m sincpro_framework.entrypoints.desktop build       # the installer and the signed package
python -m sincpro_framework.entrypoints.desktop test        # installs it, opens it, runs tests/desktop on it
python -m sincpro_framework.entrypoints.desktop release --channel beta    # once every system is there; prints what to upload
```

`build --draft` makes one to try here, with no key; it is never released. The address of the updates may be the
releases of GitHub: a tag for each version, and one called `channels`.

## Mistakes an agent makes

- **Opening the database with `Database`, or beside the program.** Updating replaces the program whole, and
  SQLite answers a moment with no zone: the screens show another hour. Use `DesktopDatabase`.
- **Changing `identifier`.** It is another program, with no data.
- **Importing a package that `pyproject.toml` does not declare.** What travels is what it declares, what was
  loaded with the project and what each one needs, never what happens to be installed. `build` refuses and
  names it: add it to the dependencies. An import inside `try`/`except ImportError` is an option and passes.
- **Creating the tables with `metadata.create_all`.** The start runs `migrations.upgrade()`; without
  migrations the customer has no tables.
- **A frontend that needs Node to run.** Its build must write static files with an `index.html`; it speaks to
  `/api` on its own address, with no host and no key written.
- **Calling an update from Python, or writing one.** The screens ask the runtime with `window.sincproDesktop`; in
  a browser it is `undefined`, so hide that section.
- **Installing in the middle of the work.** Offer `installOnClose()`; `installNow()` is the person's word.
- **Driving the delivered window in a test.** It has no way to be driven, on purpose. `test` compiles another
  window over the same packed program.
- **Shipping a printer or a scale inside the window in Rust.** It is an adapter in Python. When its maker only
  gives a program or a library in another language, it is one of the manifest: `programs`, with
  `desktop_program(name)`.
- **`confirm()`, `alert()` or `prompt()` in a screen.** On macOS they show nothing and answer no. Use a dialog of
  the design system.
- **A font, a script or a style brought from the internet**, or a page of outside in an `iframe`. The first is
  missing on the day there is none, and `build` says which; the second is never shown.
- **Copying `main.sqlite3` while the program is open, and calling it a backup.** Its last sales are in another
  file. `desktop_backups().make()` has them.
- **Losing or committing `update.key`.** Without it no installed program accepts another version; with it public,
  anybody can sign one.

## References

- `docs/entrypoints/desktop.md` in the framework repository: why it is so, what happens on the day something goes
  wrong, every key of the manifest.

## Related

- Migrations and loops: `sincpro-framework-operations`
- The API of the screens: `sincpro-framework-entrypoints`
- Tests of the whole application with no window: `sincpro-framework-testing`
