"""Characters Postgres cannot store. Damaged PDFs and odd fonts do produce them."""

import re

# NUL is refused in text and jsonb; a lone surrogate cannot be encoded as UTF-8 at all.
_UNSTORABLE = re.compile("[\\x00\\ud800-\\udfff]")


def db_safe(value: str) -> str:
    return _UNSTORABLE.sub("", value)
