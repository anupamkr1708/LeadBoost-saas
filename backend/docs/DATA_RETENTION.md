# Data retention — LeadBoost (issue #20, V6B)

A short inventory, not a policy. **Current retention is: keep everything, forever; "delete" is a soft delete.** Decisions at
the end are the owner's and none is implemented. Sources: the SQLAlchemy models (listed from `Base.metadata` and
`application/observability/models.py`), the API modules under `backend/api/endpoints/`, and `core/infrastructure/database/crud.py`.
The Mailer half (messages, contacts, suppression, mailboxes) is `docs/DATA_RETENTION.md` in the Mailer repository.

## 1. What personal data is stored, and where

| Table | Personal or sensitive columns | Who it is about |
|---|---|---|
| `users` | `email`, `first_name`, `last_name`, `hashed_password` (a hash) | LeadBoost users |
| `organizations`, `api_keys`, `subscriptions`, `invoices`, `usage_records` | names, plan and usage figures (billing is mostly not implemented and no Stripe webhook route is registered; the columns of `invoices` and `subscriptions` were **not** inspected for payment data in this pass) | customers |
| `leads` | `company_name`, `about_text` (scraped website text), `contact_name`, `contact_title`, `email`, `phone`, `linkedin_url`, `outreach_message` (a generated message) | prospects |
| `outreach_actions` | `recipient_email`, `recipient_name`, `subject`, `body` (the message text, including the exact approved text for managed replies), `approved_content_sha256`, `reply_to_message_reference`, last dispatch error | prospects |
| `email_accounts` | `email_address`, `display_name`, `username`; the secret is **encrypted** (`encrypted_credential`, `core/infrastructure/security/credential_crypto.py`) | the user's own mailboxes |
| `ai_decision_logs` | `agent_name`, `prompt_name`, `output_data` (the model's output for a lead), error text | prospects (indirectly) |
| `prompt_execution_logs`, `pipeline_execution_logs`, `evaluation_report_logs`, `lead_enrichment_logs`, `scraping_logs`, `discovery_run_logs` | per-lead pipeline traces keyed by `lead_id` and `organization_id`: scores, timings, error messages. **Their full content was not inspected for personal data in this pass** | prospects (indirectly) |
| `jobs`, `active_pipeline_locks`, `daily_lead_quota_usage`, `plans`, `organization_*` settings | identifiers, counts, settings | none |

The production-dump row counts recorded during the rehearsal (`ai_decision_logs` 1165, `prompt_execution_logs` 447, `scraping_logs`
243, `leads` 241, …) show these log tables are the largest holders by row count. They were copied only as counts.

## 2. What deletes or exports data today

* **Deletion is soft.** `DELETE /leads/{lead_id}` sets `is_active = False` (`crud.delete_lead`); the row, its contact data,
  its logs and its outreach actions **remain**. `DELETE /{org_id}/email-accounts/{account_id}` likewise deactivates the account
  (`crud` ~652–659). **No route deletes a user, an organisation, an outreach action or a log row.**
* **Hard deletion: none in code.** Erasing a prospect today means operator SQL across `leads`, `outreach_actions` and the log
  tables, plus the matching rows in the Mailer database.
* **Export: none.** A search of the API modules found no export, download or CSV route. Users can only read leads and
  actions through the normal list and detail endpoints.
* **Opt-out** is a Mailer concept; LeadBoost has no suppression code (see the Mailer's `docs/OPTOUT_SUPPRESSION_TRACE.md`). A
  soft-deleted lead is **not** an opt-out and is not known to the Mailer.

## 3. Proposals — decisions for the owner (no code is written)

| # | Proposal | Trade-off |
|---|---|---|
| L1 | **Erasure procedure on request** for one prospect across both databases, rehearsed on a restored copy first (as the rollout is): leads, outreach actions, log rows, then the Mailer's rows; keep the Mailer suppression row | Spans two systems; the Mailer's dispatch rows are `RESTRICT`-protected (see the Mailer note) |
| L2 | **Make "delete lead" a real delete (or an anonymise) after a grace period** | Changes behaviour users may rely on (history, usage counts) |
| L3 | **TTL on the log tables** (`ai_decision_logs`, `prompt_execution_logs`, …) | They are the evidence behind grounding and quality claims; keep aggregates before pruning |
| L4 | **Inspect the log tables for personal content** before choosing L3 | Needed first: not done here |
| L5 | **A per-user data export** if customers ask for it | New endpoint, authorisation design |

What I cannot know: applicable legal rules, contractual duties, and backup retention at the database host (`FACTS: SUPABASE` and
`FACTS: RAILWAY` were not supplied; the dump's origin suggests Supabase but the host is **unknown**). Backups outlive a deletion.
