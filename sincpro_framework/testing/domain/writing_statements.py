"""`writing_statement`: what tells an SQL statement that writes from one that reads.

writing_statement().match("UPDATE stock SET value = 2")                      ->  a match
writing_statement("stock").match("WITH chosen AS (…) DELETE FROM stock …")   ->  a match
writing_statement("stock").match("INSERT INTO stock_move …")                 ->  None
"""

import re

_BEFORE_THE_VERB = r"(?:\s|--[^\n]*\n|/\*.*?\*/)*(?:WITH\b.*?[()]\s*)?"
"""Comments, and the queries a statement names before what it does — one of which may write."""


def writing_statement(table: str | None = None) -> re.Pattern[str]:
    """What a statement that writes matches: on `table` alone, or on any."""
    if table is None:
        writes = r"(?:INSERT|UPDATE|DELETE|MERGE)\b"
    else:
        name = re.escape(table)
        writes = (
            r"(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO)\s+(?:[\w\"`]+\.)?"
            rf"(?:[\"`]{name}[\"`]|{name}(?![\w$\"`]))"
        )
    return re.compile(_BEFORE_THE_VERB + writes, re.IGNORECASE | re.DOTALL)
