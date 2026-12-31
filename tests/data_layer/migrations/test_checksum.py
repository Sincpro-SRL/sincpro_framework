"""A step's checksum is what the step does, not how it is laid out.

`make format` — autoflake, isort, black — rewrites generated bodies; the checksum must survive
that, and still change when the step does something else. Manifests hashed before, with `v1:`
checksums of the bytes, keep verifying.
"""

import hashlib
from pathlib import Path

import pytest

from sincpro_framework.data_layer.migrations import BoundedContextMigrations, Migrations
from sincpro_framework.data_layer.migrations.adapters.in_memory import InMemoryEngine
from sincpro_framework.data_layer.migrations.adapters.manifest import Manifest
from sincpro_framework.data_layer.migrations.domain import exceptions

GENERATED = '''"""create partner

Never import domain or ORM models here.
"""

import sqlalchemy as sa
from alembic import op


revision = "01a0"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('partner',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('partner')
'''

FORMATTED = '''"""create partner

    Never import domain or ORM models here.
"""

# reordered by isort, wrapped by black
from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text  # unused, as autoflake would remove it

revision = "01a0"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "partner",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("partner")  # the whole table
'''


WITH_DATA = '''"""keep the notes of a partner as a list

Never import domain or ORM models here.
"""

import sqlalchemy as sa
from alembic import op

revision = "01a1"
down_revision = "01a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from json import dumps

    connection = op.get_bind()
    for partner in connection.execute(sa.text("SELECT id, note FROM partner")):
        connection.execute(
            sa.text("UPDATE partner SET note = :note WHERE id = :id"),
            {"id": partner.id, "note": dumps([partner.note, None])},
        )


def downgrade() -> None:
    raise NotImplementedError()
'''

SEALED_BY = {
    "3.12": "v2:e47919b84cc739fb4451424e38aca270fa73261b04066717bc3745e326676dba",
    "3.13 and 3.14": "v2:1a3cc3f2a37783f3e96fb3065a04742e63c723b4f124a0a1cc4f30989bf4049e",
    "3.15": "v2:631698f41b04488e0433e88a78113136c5015c398afc488fb69e46a6192f0b91",
}
"""What the `ast.dump` of each Python made of `WITH_DATA`: the checksums services have stored."""


def _body(tmp_path: Path, source: str, name: str = "step.py") -> Path:
    path = tmp_path / name
    path.write_text(source)
    return path


def test_a_formatted_body_keeps_its_checksum(tmp_path):
    generated = Manifest.checksum(_body(tmp_path, GENERATED, "generated.py"))

    assert generated.startswith("v2:")
    assert Manifest.checksum(_body(tmp_path, FORMATTED, "formatted.py")) == generated


@pytest.mark.parametrize(
    "edit",
    [
        ("'name'", "'full_name'"),
        ("op.drop_table('partner')", "op.drop_column('partner', 'name')"),
        ("nullable=True", "nullable=False"),
        ("import sqlalchemy as sa", "import sqlmodel as sa"),
        ("Never import", "Always import"),
    ],
    ids=["column name", "op", "argument", "import", "docstring"],
)
def test_a_body_that_does_something_else_changes_its_checksum(tmp_path, edit):
    before, after = edit
    edited = GENERATED.replace(before, after)
    assert edited != GENERATED

    assert Manifest.checksum(_body(tmp_path, edited, "edited.py")) != Manifest.checksum(
        _body(tmp_path, GENERATED)
    )


def test_a_python_body_that_does_not_parse_is_refused_naming_it(tmp_path):
    body = _body(tmp_path, "def upgrade(:\n")

    with pytest.raises(exceptions.MigrationRefused, match="step.py"):
        Manifest.checksum(body)


def test_a_body_that_is_not_python_is_hashed_as_text(tmp_path):
    body = _body(tmp_path, "up: create inbox\n", "step.txt")
    windows = _body(tmp_path, "up: create inbox\r\n", "windows.txt")

    assert Manifest.checksum(body) == Manifest.checksum(windows)
    assert Manifest.checksum(body) != Manifest.checksum(
        _body(tmp_path, "up: create outbox\n", "other.txt")
    )


def test_a_body_has_one_checksum_on_every_python(tmp_path):
    assert Manifest.checksum(_body(tmp_path, WITH_DATA)) == SEALED_BY["3.13 and 3.14"]


@pytest.mark.parametrize("python", SEALED_BY)
def test_a_checksum_verifies_its_body_whichever_python_wrote_it(tmp_path, python):
    edited = WITH_DATA.replace("partner.note, None", "partner.note")

    assert Manifest.matches(_body(tmp_path, WITH_DATA), SEALED_BY[python])
    assert not Manifest.matches(_body(tmp_path, edited, "edited.py"), SEALED_BY[python])


def _v1(path: Path) -> str:
    content = path.read_bytes().replace(b"\r\n", b"\n")
    return f"v1:{hashlib.sha256(content).hexdigest()}"


def _project(tmp_path: Path) -> Migrations:
    common = BoundedContextMigrations("common", tmp_path / "common")
    common.store("main", InMemoryEngine())
    return Migrations([common])


@pytest.mark.parametrize("python", SEALED_BY)
def test_a_service_upgrades_on_another_python_than_the_one_that_sealed_its_steps(
    tmp_path, python
):
    migrations = _project(tmp_path)
    context, chain = migrations.bounded_contexts["common"], migrations.chain("common", "main")
    step = migrations.revision("common", "main", "keep the notes")
    body = _body(chain.folder, WITH_DATA, "keep_the_notes.py")
    manifest = Manifest.read(context.folder, "common")
    manifest.stores["main"].steps = [
        step.model_copy(update={"file": body.name, "checksum": SEALED_BY[python]})
    ]
    manifest.write(context.folder)

    assert [one.id for one in migrations.upgrade()] == [step.id]
    assert context.engines["main"].checksums(chain) == {step.id: SEALED_BY[python]}

    assert migrations.hash() == []  # the manifest sealed on this Python, the store as it was
    assert migrations.check() == []
    assert migrations.upgrade() == []


def _hashed_with_v1(migrations: Migrations) -> None:
    context = migrations.bounded_contexts["common"]
    manifest = Manifest.read(context.folder, "common")
    entry = manifest.stores["main"]
    entry.steps = [
        step.model_copy(update={"checksum": _v1(context.folder / "main" / step.file)})
        for step in entry.steps
    ]
    manifest.write(context.folder)


def test_a_manifest_hashed_with_v1_still_verifies(tmp_path):
    migrations = _project(tmp_path)
    step = migrations.revision("common", "main", "create partner")
    _hashed_with_v1(migrations)
    body = migrations.chain("common", "main").folder / step.file

    assert Manifest.matches(body, _v1(body))
    assert migrations.check() == []
    assert [one.id for one in migrations.upgrade()] == [step.id]


def test_hash_rewrites_v1_checksums_as_v2_even_for_an_applied_step(tmp_path):
    migrations = _project(tmp_path)
    migrations.revision("common", "main", "create partner")
    migrations.upgrade()
    _hashed_with_v1(migrations)

    assert migrations.hash() == []  # nothing changed, only the algorithm
    steps = Manifest.read(tmp_path / "common", "common").stores["main"].steps
    assert all(one.checksum.startswith("v2:") for one in steps)
    assert migrations.check() == []


def test_a_v1_checksum_of_an_edited_body_fails_the_check(tmp_path):
    migrations = _project(tmp_path)
    step = migrations.revision("common", "main", "create partner")
    _hashed_with_v1(migrations)

    (migrations.chain("common", "main").folder / step.file).write_text("edited\n")

    assert any("changed since it was hashed" in one for one in migrations.check())
