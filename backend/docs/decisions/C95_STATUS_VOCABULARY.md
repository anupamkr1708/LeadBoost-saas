# Decision note: evolving the fixed conversation status vocabulary

Status: design note only. It closes the design task of issue #21; **V1 behaviour is unchanged** (no code, schema or
contract change in V6C). Evidence read at SaaS `ba437bd` and Mailer `ba1ad9de`.

## Current behaviour

- The Mailer exposes exactly five public delivery states to LeadBoost: `queued`, `sending`, `sent`, `failed`, `unknown`.
  Internal states are folded in by `LEGACY_PUBLIC_STATE` (Mailer `mailer_agent/models.py`, ~L461): `generating` and
  `awaiting_approval` (a held draft) → `queued`; `cancelled` → `failed`. The true state is available only on the
  reply-draft endpoint, which has its own wider vocabulary.
- LeadBoost validates the five values **strictly**: a Pydantic `Literal` and `ConfigDict(extra="forbid")` in
  `core/infrastructure/mailing_agent/conversation_client.py` (~L73–77) and `core/domain/schemas/outreach_mailer_state.py`
  (~L25, whose header says adding anything is "a conscious change"). A response with an unknown value **or an extra
  field** is not partially accepted; it becomes `INVALID_RESPONSE` (the conversation read fails; how each screen then
  presents that was not traced).
- Both repositories pin the vocabulary in tests (Mailer `tests/test_leadboost_conversation*.py`,
  `test_leadboost_reconciliation.py`; SaaS `tests/application/test_mailer_conversation_client.py`,
  `test_outreach_mailer_state_api.py`, `fake_mailer.py`).
- Consequence today: a held reply looks `queued` and a cancelled one looks `failed` anywhere except the reply composer.

## Why a naive change breaks things

A Mailer that starts returning a sixth state, **or adds any field**, is rejected by every deployed LeadBoost until
LeadBoost is upgraded. The pair is released in order (Mailer first), so the order that is natural for features is the
unsafe one for this contract.

## Options

| Option | What changes | Risk |
|---|---|---|
| A. Add values to the existing field | Mailer returns `held`, `cancelled` | Breaks current LeadBoost at once (`INVALID_RESPONSE`). Needs LeadBoost released first. |
| B. Add a new field beside the frozen one (`public_state_detail`) | Mailer keeps `delivery_state` as is | Also rejected by `extra="forbid"` until LeadBoost accepts the field. Safe only after step 1 below. |
| C. Versioned contract | LeadBoost sends a contract version header; Mailer answers in that version | Largest change; needs negotiation, tests for both versions. |
| D. LeadBoost maps unknown values to `unknown` | tolerant reader | **Rejected:** `unknown` already means "an ambiguous send, never resend, operator reconciles". Reusing it would misreport a harmless new state as a possible lost email. |

## Smallest viable recommendation

Do nothing to the wire format now. When a change is needed use B in three separately released steps, never in one:

1. **LeadBoost first**: a tolerant reader that ignores undeclared fields and renders an unrecognised state as a distinct
   "state not recognised" label (not `unknown`), keeping the five-value `Literal` for the values it understands.
   Release and let it soak.
2. **Mailer second**: add the optional `public_state_detail` (`held`, `cancelled`, `generating`) while `delivery_state`
   keeps its current mapping, so older LeadBoost builds see no behaviour change.
3. **LeadBoost third**: render the detail where it matters.

Acceptance tests to write then: a Mailer response with an extra field and an unknown state is accepted by the new reader
and labelled "not recognised"; the old five-value mapping is byte-identical; a response lacking the new field renders as
before; `unknown` is still produced only for ambiguous sends.

## Observable trigger for implementing it

Any one of: (a) a LeadBoost screen other than the reply composer has to show a held or cancelled reply; (b) the Mailer is
about to add a new internal state that would otherwise be folded into an existing one; (c) support reports where a
cancelled reply was read as a delivery failure (observable as cancelled managed-reply dispatches in the Mailer cohort
counts of `scripts/c95_ops_measure.py` combined with an operator asking about them). Until one is true the fixed
vocabulary is a feature: it is small and strictly validated.
