"""Security events that stay visible when debug traces are off."""

import json
import logging

_logger = logging.getLogger("supportassist.security")


def security_event(event: str, user_id: int, **fields: str) -> None:
    """Log one JSON line.

    Tool names come from the model, so they are JSON-escaped to keep a crafted
    name from forging a second log line. Do not pass tool arguments, replies or
    article text: they can contain customer data.
    """
    _logger.warning(json.dumps({"event": event, "user_id": user_id, **fields}))
