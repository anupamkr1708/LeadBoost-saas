# Decision note: recovering a stale or cancelled managed reply without weakening exact-content approval

Status: design note only. It closes the design task of issue #21; **V1 behaviour is unchanged**. Evidence read at
SaaS `ba437bd` and Mailer `ba1ad9de`.

## Current behaviour

- A reply draft is persisted in `awaiting_approval` with no lease and **no expiry**. Release is
  `POST /integrations/leadboost/reply-drafts/{key}/release` with the content digest: the Mailer recomputes the digest from
  the stored subject and body, a mismatch changes nothing, and one atomic update records the digest and moves the draft to
  `queued`. The send worker re-verifies the digest before sending (Mailer `api/integrations_reply_drafts.py`, header
  comments ~L1–56).
- Cancel moves a held draft to `cancelled`, which is terminal. A released draft cannot be cancelled.
- If the draft changed since the user last looked, LeadBoost refuses with `reply_draft_stale`
  (`application/services/outreach_service.py`, ~L155 and ~L1028–1061); the user must review the current draft. The
  frontend shows a stale-approval state.
- There is no "supersede", "reopen" or "regenerate from a cancelled draft" operation in the Mailer.

## What "recover" must not do

Exact-content approval means: the bytes a person approved are the bytes that are sent, checked by digest at release and
again at send. Any recovery that edits an approved body, re-points an old approval to new text, or revives a cancelled
draft whose thread has since moved on weakens that.

## Options

| Option | Effect on the exact-content guarantee | Cost |
|---|---|---|
| A. Reopen the same draft (`cancelled` → `awaiting_approval`) | Same bytes, same digest, but the approval is for text written against an older thread; terminal state becomes non-terminal | New transition and tests; the "terminal" assumption is used by cancel/release logic |
| B. Extend or renew a stale draft in place | Needs a lifetime that does not exist today | New expiry concept, schema or timer |
| **C. Regenerate: create a new draft from the current thread** | **Preserved trivially**: new content, new digest, fresh human approval; the old draft stays cancelled | An operator/UI action that calls the existing accept/generate path again; no state-machine change |
| D. Re-approve the old digest later | Same bytes, but approval age is unbounded and context is stale | Needs the lifetime of B |

## Smallest viable recommendation

Option C. Recovery is "start a new reply from the current thread": the old draft is left as is (cancelled or stale), the new
one gets its own digest and approval. Nothing is revived, nothing is re-pointed, and `reply_draft_stale` keeps working as
the guard. What it needs, in order: an idempotency key policy for the new draft (a new key; reusing the old key must not create
a second draft, which a test should pin); a visible link in the UI between old and new (can be display-only); a test that the old
digest can never release the new draft and vice versa. If a durable link between old and new is wanted it is a schema
change and must be reviewed separately (backfill, compatibility, rollback, PostgreSQL tests); it is **not** needed for C.

## Observable trigger for implementing it

Any one of: (a) an operator regenerates a cancelled or stale reply by hand at least twice in a pilot week (the Mailer
cohort counts of cancelled managed-reply dispatches in `scripts/c95_ops_measure.py` show the volume); (b) held drafts are
observed older than a threshold the owner sets (the `awaiting_approval` oldest-age gauge); (c) a customer asks for the
original text back. Until then the manual route (send a new reply from the composer) exists and is safe.
