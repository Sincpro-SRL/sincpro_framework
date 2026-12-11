# Record conversations

A conversation attaches messages and activity to a business record. `EntityConversation`
provides typed operations for reading the timeline and changing messages. The host defines
the model, membership and policy for reading, posting, editing, reacting and related actions.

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
