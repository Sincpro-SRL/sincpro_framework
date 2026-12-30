"""The tables of a conversation: its messages and their events — and, for its event-driven side,
who follows it, what each one was told and through which channels, how far each one read, and
what it is now in one row.

    messages = message_table("messages", metadata)               one table for every context
    message_events = message_event_table("message_events", metadata)
    map_aggregates(registry, {Message: messages})
    map_events(registry, MessageEvent, message_events)

    sales_messages = message_table("sales_messages", metadata)   or one per context, mapped to
    sales_message_events = message_event_table("sales_message_events", metadata)
    map_aggregates(registry, {SalesMessage: sales_messages})     its own two classes
    map_events(registry, SalesMessageEvent, sales_message_events)

Map `Message` once for the shared tables, or a subclass per context for their own — not both:
a mapped class's subclass is mapped as its extension.

A page of a record's messages — or of one thread — is one read of the
`(subject_type, subject_id, thread_id, id)` index; the revisions of one message one read of the
events' `(entity_id, id)` index.
"""

from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)

from sincpro_framework.data_layer.orm.sqlalchemy.domain.custom_fields import TypedJson
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.archive import (
    archive_columns,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.entity import (
    entity_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.events import (
    event_table,
)
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.plugins.conversations.domain.chat import ChatKind
from sincpro_framework.plugins.conversations.domain.message import (
    APP,
    DeliveryStatus,
    MessageChange,
    Quote,
    Reaction,
)
from sincpro_framework.plugins.conversations.domain.subscription import (
    NotificationLevel,
    SubscriptionReason,
)
from sincpro_framework.plugins.conversations.messages.blocks import Block
from sincpro_framework.plugins.conversations.messages.content import BodyFormat


def message_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """One row per message, as its changes left it.

        out     the entity's columns (id — a UUID v7 —, created_at, updated_at, version)
                subject_type · subject_id — the record it is about
                author · author_display · internal · reply_to · thread_id
                body · format · files · blocks · mentions — what it says
                channel · external_id · delivery — where it was said, and how it went
                pinned · edited_at · deleted_at · redacted_at · reactions
                extension_type — which message class the row is
                INDEX (subject_type, subject_id, thread_id, id) — a page of the main timeline
                or of one thread
                UNIQUE (subject_type, subject_id, channel, external_id) WHERE external_id <> ''
                — a message a provider brought, taken once however many webhooks race for it
                (Postgres and SQLite; on another engine, the project's migration says its own)

    `columns` are the context's own, beside these — a field its message class adds.

    One table for the deployment: map the shared message class and each context's own on it —
    `map_aggregates(registry, {Message: messages, SalesMessage: messages, BillingMessage:
    messages})`. Each row stores its class (`extension_type`), so a context reads only its own
    messages, typed, and a lookup by id never answers another context's.
    """
    moment = DateTime(timezone=True)
    return entity_table(
        name,
        metadata,
        Column("subject_type", Text, nullable=False),
        Column("subject_id", Text, nullable=False),
        Column("author", Text, nullable=False, default=""),
        Column("author_display", Text, nullable=False, default=""),
        Column("internal", Boolean, nullable=False, default=False),
        Column("reply_to", TypedJson(Quote | None)),
        Column("thread_id", Text, nullable=False, default=""),
        Column("body", Text, nullable=False, default=""),
        Column(
            "format",
            Enum(
                BodyFormat,
                native_enum=False,
                values_callable=lambda formats: [member.value for member in formats],
            ),
            nullable=False,
            default=BodyFormat.TEXT,
        ),
        Column("files", TypedJson(list[StoredFile]), nullable=False, default=list),
        Column("blocks", TypedJson(list[Block]), nullable=False, default=list),
        Column("mentions", TypedJson(list[EntityRef]), nullable=False, default=list),
        Column("channel", Text, nullable=False, default=APP),
        Column("external_id", Text, nullable=False, default=""),
        Column(
            "delivery",
            Enum(
                DeliveryStatus,
                native_enum=False,
                values_callable=lambda formats: [member.value for member in formats],
            ),
        ),
        Column("pinned", Boolean, nullable=False, default=False),
        Column("edited_at", moment),
        Column("deleted_at", moment),
        Column("redacted_at", moment),
        Column("reactions", TypedJson(list[Reaction]), nullable=False, default=list),
        Column("extension_type", Text),
        Index(f"{name}_by_subject", "subject_type", "subject_id", "thread_id", "id"),
        Index(
            f"{name}_one_per_provider_id",
            "subject_type",
            "subject_id",
            "channel",
            "external_id",
            unique=True,
            postgresql_where=text("external_id <> ''"),
            sqlite_where=text("external_id <> ''"),
        ),
        *columns,
    )


def message_event_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """The events of the messages: an event table, with the change and the record the message
    is about as columns — what a subscriber and a read of revisions filter by.

        out     event_table's columns + change · subject_type · subject_id
                INDEX (subject_type, subject_id, id)
    """
    return event_table(
        name,
        metadata,
        Column(
            "change",
            Enum(
                MessageChange,
                native_enum=False,
                values_callable=lambda e: [m.value for m in e],
            ),
            nullable=False,
        ),
        Column("subject_type", Text, nullable=False, default=""),
        Column("subject_id", Text, nullable=False, default=""),
        Index(f"{name}_by_subject", "subject_type", "subject_id", "id"),
        *columns,
    )


def subscription_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """Who follows each record's conversation: one row per person and record.

    out     the entity's columns + subject_type · subject_id · subscriber · reason · level
            UNIQUE (subject_type, subject_id, subscriber) · INDEX (subscriber) — a person's list
    """
    return entity_table(
        name,
        metadata,
        Column("subject_type", Text, nullable=False),
        Column("subject_id", Text, nullable=False),
        Column("subscriber", Text, nullable=False),
        Column(
            "reason",
            Enum(
                SubscriptionReason,
                native_enum=False,
                values_callable=lambda e: [m.value for m in e],
            ),
            nullable=False,
        ),
        Column(
            "level",
            Enum(
                NotificationLevel,
                native_enum=False,
                values_callable=lambda e: [m.value for m in e],
            ),
            nullable=False,
            default=NotificationLevel.ALL,
        ),
        UniqueConstraint("subject_type", "subject_id", "subscriber", name=f"{name}_one"),
        Index(f"{name}_by_subscriber", "subscriber"),
        *columns,
    )


def notification_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """What each person was told: one row per recipient and message event.

    out     the entity's columns + recipient · subject_type · subject_id · message_id
            thread_id · event_id · change · reason · actor · excerpt · read_at
            INDEX (recipient, id) — an inbox's page · INDEX (recipient, read_at) — its badge
            UNIQUE (recipient, event_id) — one per person and event
    """
    return entity_table(
        name,
        metadata,
        Column("recipient", Text, nullable=False),
        Column("subject_type", Text, nullable=False),
        Column("subject_id", Text, nullable=False),
        Column("message_id", Text, nullable=False),
        Column("thread_id", Text, nullable=False, default=""),
        Column("event_id", Text, nullable=False, default=""),
        Column(
            "change",
            Enum(
                MessageChange,
                native_enum=False,
                values_callable=lambda e: [m.value for m in e],
            ),
            nullable=False,
        ),
        Column(
            "reason",
            Enum(
                SubscriptionReason,
                native_enum=False,
                values_callable=lambda e: [m.value for m in e],
            ),
            nullable=False,
        ),
        Column("actor", Text, nullable=False, default=""),
        Column("excerpt", Text, nullable=False, default=""),
        Column("read_at", DateTime(timezone=True)),
        Index(f"{name}_by_recipient", "recipient", "id"),
        Index(f"{name}_unread", "recipient", "read_at"),
        UniqueConstraint("recipient", "event_id", name=f"{name}_once"),
        *columns,
    )


def read_marker_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """How far each person read each record's conversation.

    out     the entity's columns + subject_type · subject_id · reader · last_read
            UNIQUE (subject_type, subject_id, reader)
    """
    return entity_table(
        name,
        metadata,
        Column("subject_type", Text, nullable=False),
        Column("subject_id", Text, nullable=False),
        Column("reader", Text, nullable=False),
        Column("last_read", Text, nullable=False, default=""),
        UniqueConstraint("subject_type", "subject_id", "reader", name=f"{name}_one"),
        *columns,
    )


def summary_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """Each record's conversation summed up: one row per record.

    out     the entity's columns + subject_type · subject_id · messages · last_message_id
            last_author · last_excerpt · last_at · awaiting_reply · awaiting_since
            last_event_id · taken — the last events it took
            UNIQUE (subject_type, subject_id)
            INDEX (subject_type, awaiting_reply, awaiting_since) — «Por responder»
            INDEX (last_message_id) — a list of conversations, the newest first
    """
    return entity_table(
        name,
        metadata,
        Column("subject_type", Text, nullable=False),
        Column("subject_id", Text, nullable=False),
        Column("messages", Integer, nullable=False, default=0),
        Column("last_message_id", Text, nullable=False, default=""),
        Column("last_author", Text, nullable=False, default=""),
        Column("last_excerpt", Text, nullable=False, default=""),
        Column("last_at", DateTime(timezone=True)),
        Column("awaiting_reply", Boolean, nullable=False, default=False),
        Column("awaiting_since", DateTime(timezone=True)),
        Column("last_event_id", Text, nullable=False, default=""),
        Column("taken", TypedJson(list[str]), nullable=False, default=list),
        UniqueConstraint("subject_type", "subject_id", name=f"{name}_one"),
        Index(f"{name}_awaiting", "subject_type", "awaiting_reply", "awaiting_since"),
        Index(f"{name}_by_activity", "last_message_id"),
        *columns,
    )


def delivery_table(name: str, metadata: MetaData, *columns: Any) -> Table:
    """Each notification through each channel: one row per notification and channel.

    out     the entity's columns + notification_id · recipient · channel · address
            subject_type · subject_id · message_id · status · external_id · detail · attempts
            UNIQUE (notification_id, channel) — one per notification and channel
            INDEX (channel, external_id) — the delivery a provider's receipt names
            INDEX (status, id) — what is still queued or failed, the oldest first
    """
    return entity_table(
        name,
        metadata,
        Column("notification_id", Text, nullable=False),
        Column("recipient", Text, nullable=False),
        Column("channel", Text, nullable=False),
        Column("address", Text, nullable=False, default=""),
        Column("subject_type", Text, nullable=False, default=""),
        Column("subject_id", Text, nullable=False, default=""),
        Column("message_id", Text, nullable=False, default=""),
        Column(
            "status",
            Enum(
                DeliveryStatus,
                native_enum=False,
                values_callable=lambda e: [m.value for m in e],
            ),
            nullable=False,
        ),
        Column("external_id", Text, nullable=False, default=""),
        Column("detail", Text, nullable=False, default=""),
        Column("attempts", Integer, nullable=False, default=0),
        UniqueConstraint("notification_id", "channel", name=f"{name}_one"),
        Index(f"{name}_by_external_id", "channel", "external_id"),
        Index(f"{name}_by_status", "status", "id"),
        *columns,
    )


def chat_table(
    name: str,
    metadata: MetaData,
    *columns: Any,
    direct_unique: tuple[str, ...] = ("direct_key",),
) -> Table:
    """The chats: one row per direct message, group or channel — its members are rows of the
    subscriptions, its messages rows of the messages.

    out     the entity's columns + kind · name · topic · created_by · direct_key · archived_at
            UNIQUE (direct_key) — one direct chat per two people

    `direct_unique` is what that uniqueness holds over: a service whose people's ids repeat in
    each tenant makes it the tenant's — `chat_table("chats", metadata, *tenant_columns(),
    direct_unique=("tenant_id", "direct_key"))`.
    """
    return entity_table(
        name,
        metadata,
        Column(
            "kind",
            Enum(ChatKind, native_enum=False, values_callable=lambda e: [m.value for m in e]),
            nullable=False,
        ),
        Column("name", Text, nullable=False, default=""),
        Column("topic", Text, nullable=False, default=""),
        Column("created_by", Text, nullable=False, default=""),
        Column("direct_key", Text),
        *archive_columns(),
        UniqueConstraint(*direct_unique, name=f"{name}_direct"),
        *columns,
    )
