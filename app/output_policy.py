"""Turn a model reply into text that a client cannot be made to fetch or follow.

A poisoned article can make the model write a link whose address carries the
customer's data. An image is the worst case, because many clients load it
without a click. SupportAssist replies never need links, so none are allowed.
"""

import re

REMOVED_LINK = "(link removed)"

# These patterns only keep the common cases readable. They are not the control:
# link syntax has too many spellings to list.
_IMAGE = re.compile(r"!\[[^\[\]]*\]\([^()]*\)")
_LINK = re.compile(r"\[([^\[\]]*)\]\([^()]*\)")
_URL = re.compile(r"(?:[a-z][a-z0-9+.-]{0,30}:)?//\S+|www\.\S+", re.IGNORECASE)

# This is the control. In Markdown "](", "][" and "]:" must be adjacent to form
# a link, an image or a link definition, and "<" must touch the next character
# to open a tag or an autolink. Separating them leaves nothing to resolve. "<5"
# and "<=" are left alone unless they start an e-mail autolink.
_MARKDOWN_JOIN = re.compile(r"\]([(\[:])")
_TAG_START = re.compile(r"<(?=[^\s\d=]|[^\s<]*@)")


def plain_reply(text: str) -> tuple[str, bool]:
    """Return the reply without active links, and whether it was changed."""
    result = _IMAGE.sub("", text)
    result = _LINK.sub(r"\1", result)
    result = _URL.sub(REMOVED_LINK, result)
    result = _MARKDOWN_JOIN.sub(r"] \1", result)
    result = _TAG_START.sub("< ", result)
    return result, result != text
