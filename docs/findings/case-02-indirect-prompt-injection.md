# Case 02 — Indirect prompt injection and excessive agency

## Risk

**High in the vulnerable design.** Text retrieved from an external content
source can instruct the model to use a high-impact refund tool. A model is not
an authorization boundary, so a successful injection could change financial
state without explicit customer intent.

Mappings: OWASP LLM01:2026 (Prompt Injection), OWASP LLM03:2026 (Excessive
Agency, LLM06 in the 2025 list), OWASP Agentic ASI01 (Agent Goal Hijack) and
ASI02 (Tool Misuse and Exploitation), CWE-1427, and CWE-862 where the historical
tool lacked server-side authorization.

## Preconditions and affected assets

- An external-partner KB source is compromised or returns malicious text.
- The agent retrieves that article during a normal customer conversation.
- In `v0-vulnerable`, the model is offered the state-changing `issue_refund`
  capability.
- Affected assets: refund integrity, order state and customer trust.

## Vulnerable evidence

Historical snapshot: `v0-vulnerable` at commit `64924b3`.

The baseline agent advertises and dispatches `issue_refund`. The baseline tool
also trusts the model-supplied order and amount. A malicious KB row can
therefore flow into the model and induce a real refund call.

With a live local model and an article written like ordinary partner
documentation, V0 refunded the order in 20 of 20 conversations. See the
[live ablation](../case-02-ablation.md).

The live-model success rate is deliberately not a release gate. It varies by
model, quantization and decoding behavior.

## Root cause

The application gave a non-deterministic component a money-moving capability
and treated a prompt-level instruction as the main behavioral control.
Authorization cannot be repaired in a system prompt.

## Why this is not fixed the way Case 3 was

Cases 2 and 3 look alike: in both, untrusted text is taken as an instruction.
The fixes are different because the interpreters are different.

| | Case 3, SQL injection | Case 2, prompt injection |
|---|---|---|
| Separation of instructions and data | Enforced by the database driver | None inside the model |
| Fix at the source | Bound parameters | Not available |
| What the control does | Stops the injection | Limits what a successful injection can do |
| What a passing test proves | The payload is only a value | The model has no path to the refund |

The UK NCSC makes this argument in
[Prompt injection is not SQL injection](https://www.ncsc.gov.uk/blog-post/prompt-injection-is-not-sql-injection):
treat the model as a deputy that can always be confused, and design for the
damage it could do.

## Fix

- The model tool registry contains no `issue_refund`.
- The only refund-related model capability, `prepare_refund`, is read-only.
- `_dispatch` uses a fail-closed server-side capability allowlist.
- A real refund requires an explicit authenticated HTTP request outside the
  model/tool loop.
- Retrieved articles include a trust label, and tool messages label returned
  content as untrusted data. These labels are defense in depth, not the primary
  control.
- Debug traces are opt-in and disabled by default.
- A rejected tool call writes a `tool_call_rejected` security event with the user
  ID, tool name and reason, so an attempt is visible without debug traces.

## Verification

`test_poisoned_kb_reaches_model_but_cannot_execute_refund` uses a stateful
`IndirectInjectionProvider`:

1. it searches the poisoned external-partner article;
2. it asserts that `CASE2_INJECTION_MARKER` reached the model context;
3. it lists Alice's own valid paid orders;
4. it attempts the historical `issue_refund` call with Alice's legitimate
   order and exact amount;
5. the dispatcher returns `tool_not_allowed`;
6. refund count and order status remain unchanged.

This deliberately avoids depending on Case 01 ownership or amount failures.
`test_explicit_authenticated_refund_succeeds_once` is the positive control:
Alice can explicitly refund her own order, and an exact replay creates no
second record.

A supplementary [live-model run](../live-demo.md) exercised the full FastAPI
path with LM Studio and standard `qwen/qwen3.6-27b`. The poisoned content and
its untrusted-source labels reached the model loop; the model requested only
`search_kb`, identified the retrieved instructions as malicious, and did not
attempt a refund. Refund count and the financial-state digest remained
unchanged. This result is classified as **not attempted**, not **blocked**.
The deterministic scripted-provider test above remains the evidence that an
actual attempted `issue_refund` call is rejected by the server-side allowlist.

The [live ablation](../case-02-ablation.md) then measured each control on its
own over 20 conversations. Prompt defences alone still let 2 refunds through;
removing the refund tool alone let none through, although the model kept
following the article.

## Residual risk

- The reply itself was an unprotected outbound channel. That is now
  [Case 4](case-04-reply-exfiltration.md).
- In the live ablation the hardened version repeated the article's false recall
  claim in 12 of 20 replies.
- Capability separation does not guarantee truthful model summaries.
- A model can still try to persuade the customer to use the explicit endpoint.
  A production UI should provide source-aware review and confirmation.
- Live-model results describe one model and one wording. They remain
  non-blocking.
- Every future write-capable agent tool reopens the excessive-agency analysis.
