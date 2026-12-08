"""One comment of a record, looked up by its id with its amendments — what a reply quotes and an
amendment changes. A comment of another record, or a note the caller does not read, is the same
miss as a comment that is not there: the caller learns nothing of it.
"""

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import Condition, Criteria, Sort
from sincpro_framework.discussion.domain import exceptions
from sincpro_framework.discussion.domain.comment import CommentAmended, CommentPosted
from sincpro_framework.discussion.domain.discussion_mixin import DiscussionMixin


def stored_comment(
    repository: IRepository, record: DiscussionMixin, comment_id: str, reads_notes: bool
) -> tuple[CommentPosted, list[CommentAmended]]:
    """The comment `comment_id` of `record`, as stored, and its amendments, oldest first.

        stored_comment(repository, order, "0193…", True)   ->  (ShopComment(…), [ShopCommentAmended(…)])
        stored_comment(repository, order, "nope", True)    ->  raises AggregateNotFound
        stored_comment(repository, order, note.id, False)  ->  raises AggregateNotFound

    1. Read by its id as the record's comment class; refused unless it is a comment of this
       record the caller reads.
    Final: with every amendment that names it — none when the record's discussion is
    append-only.
    """
    entity = type(record)
    wanted = comment_id.strip()
    found = repository.get(entity.comment_event, wanted) if wanted else None  # type: ignore[arg-type]
    if (
        not isinstance(found, CommentPosted)
        or not record.holds(found)
        or (found.internal and not reads_notes)
    ):
        raise exceptions.AggregateNotFound(f"{entity.__name__} has no comment {comment_id}")
    if entity.amendment_event is None:
        return found, []
    amendments = repository.fetch_all(
        entity.amendment_event,
        Criteria(
            selection=Condition(field="target_id", value=found.id), order=Sort.parse("id")
        ),
    )
    return found, list(amendments.items)
