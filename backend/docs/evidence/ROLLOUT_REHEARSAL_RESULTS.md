# C9.5 rollout rehearsal: commands and results

Fill this in from the terminal output on **your** machine (paste outputs; counts, names of tables, revision ids, exit codes and timings only: **never** row contents, addresses, the dump itself or any connection string).
Rehearsals run only against the throw-away container `c95-pg16` (`127.0.0.1:56432`) and only create databases named `c95_rehearsal_*`.

## Evidence status (read this first)

**Filled on 30 November 2026 (V6B), from recorded facts only.** Source **A** = the owner's verified handoff block (29 November 2026);
source **B** = the V6A update 1, 2 and 3 notes, which quote the owner's pasted terminal output. **The raw logs on the owner's machine
(`v6a_*.log`) were not attached to this pass**, so nothing below was re-read from a log; where a value was never reported it says
"not recorded". Counts, names, versions and exit codes only. Evidence level in brackets: *observed* = on a restored copy of the owner's
dump or on the owner's machine; *synthetic* = rehearsal data; *inference* = labelled as such.

**The dump is a snapshot, dated 7 September**, not today's production. Nothing here says what production's schema looks like now.
Hosted facts (which platform runs what, the database host, backups) are **unknown**: no `FACTS:` lines have been supplied.

## 0. Environment (every new terminal tab)
```
source /mnt/g/DEV/verification/c95-v3-baseline/env2.sh
source "$HOME/c95-v5-pkg/c95-v5/tools/env_v5.sh"
source "$HOME/c95-v5-pkg/env_v5_fix.sh"
source "$HOME/c95-v6a-pkg/c95-v6a/tools/env_v6.sh"
v6_docker_ready                  # expects: OK, and c95-pg16 listed as running on 127.0.0.1:56432. If not, STOP and tell the author.
set_rehearsal_env
```
| Field | Value |
|---|---|
| Date, machine, PostgreSQL major in `c95-pg16` | owner's WSL2 machine (4 CPUs); `c95-pg16` = PostgreSQL **16.15**; exact dates not recorded (B) |
| Mailer worktree HEAD / LeadBoost worktree HEAD (`audit_state_v6`) | not recorded in the V6B material |

## 1. Mailer rehearsal on synthetic data (about 1-2 minutes)
```
mar run 2>&1 | tee "$LOGS/v6a_mailer_rehearsal.log"; echo "exit=${PIPESTATUS[0]}"
```
Expected: `exit=0`, the last lines `expectations: 63, failed: 0` (the count may change if the script changes; **failed must be 0**). Stop condition: any `FAIL` line: paste the whole log.
| Field | Value |
|---|---|
| exit code / expectations / failed | exit **0**, **63 / 63**, failed 0, docker mode (first run, before update 3) *(B, synthetic)*. **Not re-run on the owner's machine after update 3 (the docker-endpoint check): not recorded in the V6B material** |
| Wrapper time on the synthetic volume (S7 line) | apply **44.7 s** for 20 000 synthetic messages; whole run **206 s** *(B)* |
| Restore drill times (S11 line) | dump **1.5 s**, restore **1.6 s** *(B; laptop measurement)* |
| Anything surprising | first real run of the docker-mode path; nothing failed *(B)* |

## 2. LeadBoost: the dump copy (read-only first)

> **If `inspect-dump` reports that the dump needs a newer PostgreSQL** (archive version above what `c95-pg16` reads, e.g. `1.16` = made by PostgreSQL 17 or newer),
> do sections 2a and 2b first; from then on use **`lbr17` instead of `lbr`** and **`pick17` instead of `pick`** everywhere in sections 2-5. Nothing else changes.
> The Mailer rehearsal (section 1) keeps using `c95-pg16`.

### 2a. Learn which PostgreSQL made the dump (reads only the header's version strings; never the database name)
```
lbr inspect-dump --dump "$DUMP"
```
It prints `header (versions only)` and, when the client cannot read the archive, `It needs a PostgreSQL N (or newer) server container: postgres:N, named c95-pgN, 127.0.0.1:56433 only.`

### 2b. Create ONE extra throw-away server (needs the owner's consent; it is named c95-*, loopback only)
```
PGMAJ=17                                     # use the N the previous step printed
used_ports | grep -x 56433                    # expect NO output (port free)
docker ps -a --filter "name=^c95-pg${PGMAJ}\$" --format '{{.Names}}'    # expect NO output (name free)
docker run -d --name "c95-pg${PGMAJ}" -e POSTGRES_PASSWORD="$PG_PW" -p 127.0.0.1:56433:5432 "postgres:${PGMAJ}"
until docker exec "c95-pg${PGMAJ}" pg_isready -U postgres >/dev/null 2>&1; do sleep 1; done; echo ready
export PG17_NAME="c95-pg${PGMAJ}"
v6_docker_ready "$PG17_NAME" 56433          # expect: OK  c95-pgN postgres:N 127.0.0.1:56433->5432/tcp Up
```
Your 12 older containers, `c95-pg16` and every image not named `c95-*` are never touched. Remove this container when you are done with
`docker rm -f -v "$PG17_NAME"` (the image stays; remove it only if you want to).
`lbr17`, `pick17` (in `env_v6.sh`) talk to that server only: `127.0.0.1:56433`, client `docker exec` into `$PG17_NAME`, state in `$TMPD/rehearsal17`.

```
DUMP="$GH_LB/prod-pre-alembic-adoption.dump"
lbr inspect-dump --dump "$DUMP"                      # expected: kind: custom (or plain), exit 0. exit 3 = STOP, paste the output
lbr restore --dump "$DUMP" --label src 2>&1 | tee "$LOGS/v6a_lb_restore.log"
SRC=$(lbr_last_db); echo "$SRC"
lbr probe --db "$SRC" 2>&1 | tee "$LOGS/v6a_lb_probe.log"
```
| Field | Value |
|---|---|
| Dump kind / archive version / "Dumped from database version" | custom format, 1,196,816 bytes; archive **1.16**; server **17.6**; pg_dump **17.11**. The PostgreSQL 16 client could not read it (`unsupported version (1.16)`, `inspect-dump` exit 3), so a throw-away `c95-pg17` (127.0.0.1:56433) was used *(A, B)* |
| Restore: error lines, time | into `c95-pg17` in **1.3 s**; 3 ignored errors, all about `supabase_vault` (`extension "supabase_vault" is not available / does not exist`, `relation "vault.secrets" does not exist`). *Inference:* the dump comes from a Supabase project; **which provider hosts LeadBoost production is unknown** *(B)* |
| Row counts after restore (counts only) | `public` has **19** tables (53 table-data entries in the archive). Non-zero: ai_decision_logs 1165, discovery_run_logs 106, evaluation_report_logs 241, lead_enrichment_logs 136, leads 241, organizations 17, pipeline_execution_logs 239, plans 3, prompt_execution_logs 447, scraping_logs 243, subscriptions 16, users 15 *(A, B)* |
| **Probe verdict** (`at-head` / `clean-at-revision <R>` / `mixed`) | first probe printed **`mixed`** (correct overall) but wrongly reported the baseline as present; the corrected probe classifies this dump as **`older-than-baseline`** (11 baseline columns and `uq_leads_org_website` missing; the 4 columns of revision `61258798a87a` and 3 later tables missing; `organization_qualification_settings` exists without its 4 columns). **A re-run of the corrected probe on the owner's machine: not recorded in the V6B material** *(B)* |
| `verify_baseline_schema.py` exit code and problem count | exit **1**, **19** problems = 3 missing tables + 11 missing columns + 1 unique constraint + 4 columns of `61258798a87a` *(B)* |
| `alembic_version` table present? | **no** *(A, B)* |

## 3. LeadBoost: the wrong order (two copies; the source is not modified)
```
lbr wrong-order --source "$SRC" 2>&1 | tee "$LOGS/v6a_lb_wrong_order.log"
```
| Field | Value |
|---|---|
| Unstamped variant: tables `create_all` created / verdict afterwards / `alembic upgrade head` exit | created **3**: `email_accounts`, `organization_outreach_policies`, `outreach_actions`; verdict `mixed`; `upgrade head` **failed**: `DuplicateTable: relation "organizations" already exists`, nothing stamped; numeric exit code not recorded in the V6B material *(B, second complete run)* |
| Stamped-baseline variant: same three | created the same 3; verdict `mixed`; `upgrade head` **failed**: `DuplicateTable: relation "organization_qualification_settings" already exists`, version left at the baseline *(B)* |
| Did the app answer `/live` and `/ready` 200 despite the broken schema? | **yes**, both 200 (`/ready` is `SELECT 1`) *(A, B)* |

## 4. LeadBoost: the documented adoption (on a fresh restore each time)
```
lbr restore --dump "$DUMP" --label adoptdoc | grep RESTORED; D1=$(lbr_last_db)
lbr adopt --db "$D1" 2>&1 | tee "$LOGS/v6a_lb_adopt_documented.log"; echo "exit=${PIPESTATUS[0]}"
```
Expected: if verify exits 1 the command stops with exit 1 and changes nothing (that is the documented rule). Stop condition: never run `alembic stamp` yourself on anything but a `c95_rehearsal_*` copy.

Then, **only on copies**, whichever applies to the probe verdict in section 2:
```
# verdict at-head:
lbr restore --dump "$DUMP" --label adopthead | grep RESTORED; D2=$(lbr_last_db)
lbr adopt --db "$D2" --stamp head --full-downgrade-chain 2>&1 | tee "$LOGS/v6a_lb_adopt_head.log"
# verdict clean-at-revision (baseline): a rehearsal device, NOT the documented procedure
lbr restore --dump "$DUMP" --label adoptbase | grep RESTORED; D3=$(lbr_last_db)
lbr adopt --db "$D3" --continue-after-verify-failure --full-downgrade-chain 2>&1 | tee "$LOGS/v6a_lb_adopt_baseline.log"
# verdict mixed: do NOT run either. Report the probe output; no adoption path exists in the repository.
```
| Field | Value |
|---|---|
| Documented sequence: verify exit / outcome | backup of the copy **1,109,258** bytes, restored counts equal the source; verify exit **1** (19 problems); the procedure **stopped and changed nothing**, as designed *(B)* |
| Chosen copy sequence: revisions applied, time | **not run**: the dump verdict is not `at-head` and not `clean-at-revision`, so neither device applies. *(A)* Consequence observed instead: even the order *stamp baseline, then upgrade* fails on the first revision after the baseline (`61258798a87a`) with `DuplicateTable` *(A, B)* |
| `alembic check` after upgrade | not run (no upgrade succeeded) |
| Schema after downgrade -1 and upgrade head identical? | not run |
| Rows destroyed by the downgrade chain (per table) | not run |
| Backup proof: counts equal? | **yes** *(B)* |

## 5. LeadBoost: app start after adoption (the job loop is off; no keys)
```
lbr app-start --db "$D2"     # or $D3, whichever reached head
```
| Field | Value |
|---|---|
| `/live` / `/ready` / `/health` | not run after adoption (no adoption reached head). The only app start was the wrong-order one: `/live` 200, `/ready` 200 *(B)* |
| Tables created / count changes (expect none) | in the wrong-order start: 3 tables created (see section 3); after a correct adoption: not run |

## 5b. When the probe says `older-than-baseline` or `mixed`: what exactly differs, and the repository's own SQL on a copy
Use `lbr17`/`pick17` if you used the extra server, otherwise `lbr`/`pick`. Everything here runs on copies; nothing is applied to anything else.
```
lbr17 restore --dump "$DUMP" --label recon | grep RESTORED; R1=$(pick17 recon)
lbr17 schema-diff --db "$R1" 2>&1 | tee "$LOGS/v6a_lb17_schema_diff_before.log"                 # read-only
lbr17 apply-sql --db "$R1" --file "$LB_V6/backend/migrations/001_p0_durable_execution.sql" 2>&1 | tee "$LOGS/v6a_lb17_apply_p0_sql.log"
lbr17 probe --db "$R1" 2>&1 | tee "$LOGS/v6a_lb17_probe_after_p0_sql.log"
lbr17 schema-diff --db "$R1" 2>&1 | tee "$LOGS/v6a_lb17_schema_diff_after.log"
```
`apply-sql` accepts only an existing `.sql` file inside the repository's `backend/` directory and only a database this harness created. The file is the repository's historical, additive, idempotent P0 migration; whether it is the right step for production is **your decision (runbook D4)**; this only shows what it would do to a copy.
`schema-diff` prints names, types and counts only, plus a duplicate pre-check (counts only) for any missing unique constraint.

**Recorded result (observed on a restored copy; no row contents) *(A)*:** the repository's own `backend/migrations/001_p0_durable_execution.sql`
applied cleanly and added the **11 columns** and **5 indexes**, but **not** `uq_leads_org_website` and **2 foreign keys**. `uq_leads_org_website`
has **0 violating groups** in the dump, so adding it would not hit duplicates. **Still missing afterwards:** 4 columns, 1 unique constraint,
2 foreign keys, 14 indexes, 3 tables. Whether that SQL is the right step for production is **not decided** (runbook D4; the owner has not
decided the adoption procedure, and this record does not propose one).

## 6. Cleanup (drops only what the harnesses recorded)
```
lbr cleanup; mar cleanup
```
Result: not recorded in the V6B material.

## 7. What this does and does not prove
Proves: how the scripts and the migrations behave on a restored copy of **the dump you have**, on PostgreSQL 16 in a container on your laptop.
Does not prove: behaviour on Railway/Supabase hardware, lock times on the real `messages` table, old-code-on-new-schema, or anything about hosted services.
