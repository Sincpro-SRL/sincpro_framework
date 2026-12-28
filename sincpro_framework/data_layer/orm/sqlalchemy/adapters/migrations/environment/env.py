"""The Alembic environment every `AlembicEngine` chain runs in — no `alembic.ini`.

The engine hands over, in `config.attributes`, the connection, the context's `MetaData` and the
options it compares with: the chain's version table, which objects are its own and how a column
type is written in a step body.
"""

from alembic import context
from alembic.config import Config

config: Config = context.config
connection = config.attributes["connection"]

context.configure(
    connection=connection,
    target_metadata=config.attributes["metadata"],
    render_as_batch=connection.dialect.name == "sqlite",
    sqlalchemy_module_prefix="sqlalchemy.",
    **config.attributes["options"],
)
with context.begin_transaction():
    context.run_migrations()
