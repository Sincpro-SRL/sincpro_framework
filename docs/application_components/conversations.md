# Record conversations

A conversation attaches messages and activity to a business record. `EntityConversation`
provides typed operations for reading the timeline and changing messages. The host defines
the model, membership and policy for reading, posting, editing, reacting and related actions.

## Why attach activity to a record?

A delivery receipt identifies a transport attempt. A reader opening an invoice wants the history of that invoice across attempts and channels. Attaching activity to the record provides a stable subject for that history. Publishing an update to participants introduces a second lifecycle with its own delivery and retry behavior.

Store the messages and message events using the configured mappings. Follow the record's
access policy when deriving timeline visibility. Followers, mentions, unread indicators
and delivery channels describe different pieces of the communication flow. An outbound
channel is a provider, while the messages remain recorded under the ownership of the
conversation.

Separate the write of a message from publication to recipients. A delivery retry must be
able to identify the same message, and a live notice tells a viewer to reread its authorized
timeline. See [events](events.md) and [change notices](../entrypoints/changes.md).

[Conversations implementation](../../sincpro_framework/conversations/) ·
[Shared message vocabulary](../../sincpro_framework/messages/)
