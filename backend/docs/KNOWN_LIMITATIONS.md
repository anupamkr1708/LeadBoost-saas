# Known limitations (LeadBoost SaaS)

What the product does and does not do today, traced to code. Source: LeadBoost-saas `ba437bd` and Mailer
`ba1ad9de` (read 2026-12-03). Line numbers are approximate. Test runs are evidence only for the revision, services
and inputs they exercised; nothing here comes from a hosted deployment, and hosted acceptance is still open
([#20](https://github.com/anupamkr1708/LeadBoost-saas/issues/20)). The Mailer's own page is
[`KNOWN_LIMITATIONS.md`](https://github.com/anupamkr1708/LeadBoost-mail-agent/blob/main/docs/KNOWN_LIMITATIONS.md)
(once its V6C pull request is merged).

## Words used consistently

| Word | Means here | Does **not** mean |
|---|---|---|
| validated (Discovery) | The candidate's website answered HTTP 200/301/302 with an HTML (or missing) content type and is not on the domain deny-list. | That the site belongs to the business, or that a human checked it. |
| accepted (by the Mailer) | The Mailer API stored the dispatch request and returned. Nothing has been sent yet. | Sent, delivered, or approved for sending. |
| sent | The SMTP server accepted the message (`SendOutcome.SENT`). | Delivered to an inbox, read, or not bounced. No component observes delivery. |
| received | The Mailer's IMAP poll fetched an inbound message, could prove which mailbox owned it, and stored it. | That every reply appears in the conversation view: mail that cannot be attributed to a mailbox owner is kept separately (`unmatched_inbound_messages`) and is not shown as a reply. |
| unknown | The failure happened during or after the SMTP call, so it is not known whether the message left. | Failed. It is never auto-resent; an operator reconciles it. |
| local replay / synthetic run | A test run against disposable services (SMTP sink, Dovecot). | Evidence about a real mailbox provider. |
| automated validation rate (87.4%) | Share of search candidates that passed the validator. | Accuracy, precision or recall of website identity. |

## Claims traced to code

| Topic | What the code does | Evidence |
|---|---|---|
| Discovery "validated 508 / 87.4%" | 508 / 581 raw candidates, numerator excludes 8 within-run duplicates. The validator checks reachability only. 32 of 65 rejections were HTTP 403. Every rejected row carried a candidate URL, so `no_website` means "no validated website". | `discovery_eval/metrics.py`, `run_eval.py`, `application/discovery/website_validator.py` (~L91–197), `outputs/business_results.csv`; reproduced by `test_headline_reproduced_from_committed_business_results`. A measurement design is in [`WEBSITE_IDENTITY_BENCHMARK.md`](WEBSITE_IDENTITY_BENCHMARK.md). |
| Discovery execution | `POST /api/v2/discovery/search` runs the search and the full lead pipeline **inside the request** for up to 50 businesses; any exception becomes a generic 502. The background job loop is a separate asyncio task in the API process (default concurrency 3, polls every 2 s). | `api/endpoints/discovery.py`, `application/execution/worker_loop.py` |
| Enrichment "Tier 2" | A placeholder integration point that returns nothing; it is not an implemented external-API tier. | `core/infrastructure/enrichment/enricher.py` |
| Billing | `POST /upgrade` always answers 402 "Online payments coming soon." and changes nothing. `StripeService` exists but nothing imports it and no webhook route is registered. `POST /cancel` with `immediate=true` sets status `canceled`, which `_effective_plan_name` reads, so limits fall to the free plan. Without it only `cancel_at_period_end` is set; **no code reads that flag and no job acts at period end, so the plan never changes.** No provider is contacted either way. A "Stripe-looking" subscription id (`sub_<org>_<plan>_<timestamp>`) is generated locally at signup. | `api/endpoints/billing.py` (~L69), `core/infrastructure/billing/subscription_service.py` (~L62–75, ~L221, ~L232), `core/infrastructure/billing/stripe_service.py` |
| Password reset | The `/forgot-password` page made no request and said an email was sent. The API has no reset endpoint (`/auth` has register, login, refresh, me). The page now says no email was sent. | `frontend-react/src/app/(auth)/forgot-password/page.tsx`, `api/endpoints/auth.py` |
| One-sender rule | The Mailer sends from the organization's **single ACTIVE mailbox**. None, or more than one, answers 409 and nothing is queued. SaaS maps this to `multiple_active_senders` (409). | Mailer `api/integrations.py` (~L137–164), SaaS `application/services/outreach_service.py` (~L148, ~L714) |
| Sender and inbound provisioning | A customer can add an SMTP account and verify it in LeadBoost; LeadBoost mirrors it to a Mailer mailbox (`mailer-sync`). **LeadBoost has no IMAP fields.** Inbound IMAP is set by PATCHing the Mailer mailbox with the tenant key. The tenant API key map (`ORG_KEY_MAP`), the operator key and `MAILBOX_ENCRYPTION_KEY` are set in the Mailer's environment. | SaaS `api/endpoints/email_accounts.py`; Mailer `api/mailboxes.py`, `docs/C13_DEPLOYMENT_RUNBOOK.md` (~L123, ~L231: "LeadBoost does not yet provision IMAP settings") |
| SMTP and uncertainty | Three outcomes: `SENT` (accepted), `FAILED` (definitely not sent, may retry), `UNKNOWN` (cannot tell; never blindly resent). SMTP is not exactly-once. | Mailer `mail/sender.py` (~L20–35, `AmbiguousSendError`) |
| Delivery vocabulary shown to LeadBoost | Five values: queued, sending, sent, failed, unknown. A **held** managed-reply draft is shown as `queued`; a **cancelled** one as `failed`; `generating` as `queued`. The true state exists only on the reply-draft endpoint. SaaS validates the five values strictly. | Mailer `models.py` `LEGACY_PUBLIC_STATE` (~L461); SaaS `core/infrastructure/mailing_agent/conversation_client.py` (~L73), `core/domain/schemas/outreach_mailer_state.py` |
| Held draft lifetime | A draft in `awaiting_approval` has no lease and no expiry. It stays until released (→ queued, content hash recorded) or cancelled; once released it cannot be cancelled. | Mailer `models.py` (~L433–446), `api/integrations_reply_drafts.py` |
| Suppression | Exact-match email in the Mailer's `suppression_list`; most send gates check any organization, native auto-reply checks the campaign's organization only. A recognised unsubscribe blocks an existing held draft at send time. **Known gaps (pinned by tests, not fixed):** a clear opt-out outside the keyword floor can enter review during classifier failure, and an approved managed reply can then reach test SMTP; contact state alone does not gate sending. | Mailer `suppression.py`, `docs/OPTOUT_SUPPRESSION_TRACE.md`, `tests/test_optout_suppression_trace.py` (`test_known_gap*`) |
| Bounces, retention | No bounce handling exists; `sent` cannot see bounces. Retention is "keep everything": no deletion code. Both are decision memos, not features. | Mailer `docs/BOUNCE_HANDLING_MEMO.md`, `docs/DATA_RETENTION.md` |
| Which CI checks fail the build | **Fail:** Alembic on PostgreSQL, backend tests (`tests/` and `discovery_eval/tests/`), cross-service E2E, Docker build, frontend lint/build. **Report only:** Black, Ruff and Mypy (`continue-on-error`), `pip-audit … \|\| true`. Mailer: Ruff `--exit-zero`, `pip-audit … \|\| true`, `bandit … \|\| true` report only; pytest jobs fail. | `.github/workflows/ci.yml` (SaaS ~L38–59, ~L334–342), Mailer `.github/workflows/ci.yml` (~L48–72) |
| What the cross-service CI covers | The SaaS E2E checks out Mailer `ec8dd1a81017f341181dbb564ffa9e6b31f69902`. A green run covers that pair only. Mailer `main` (`ba1ad9de`) has identical `mailer_agent/` and `migrations/` tree hashes, but that pair has not been run through the E2E. | `.github/workflows/ci.yml`; `git rev-parse ec8dd1a:mailer_agent ba1ad9de:mailer_agent` |

## What a customer cannot do alone today

An operator is needed to: create the tenant API key map entry for a new organization; configure inbound IMAP on the
Mailer mailbox; set the mailbox encryption key and operator key; change a plan (the UI cannot); reset a password;
reconcile an `unknown` send; reconcile a LeadBoost action left in `dispatching` after a crash (no automatic reclaim:
`DISPATCHING` is not cancellable and nothing re-reads the Mailer to heal it).

## Not implemented (tracked separately, not by this page)

Paid billing and webhooks; bounce handling; retention enforcement; self-service tenant and mailbox onboarding;
account recovery; hosted acceptance (#20); the legacy-data adoption decision (D4, #20).
