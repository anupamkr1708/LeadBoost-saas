# Release hygiene

What is pinned, what floats, how dependency updates arrive, and how tags are created. Every number below is from the
files at the commit named in the table or from a fresh dependency resolution that was actually run; where something
was not run it says so.

## What is pinned today

| Input | Where | State | Evidence |
|---|---|---|---|
| Python packages | `backend/requirements.txt` | **Ranges only.** 39 declared lines, 1 exact pin (`playwright==1.65.2`). A fresh install picks the newest version inside each range, so two installs on different days can differ. | file read at SaaS `ba437bd` |
| Frontend packages | `frontend-react/package.json` + `package-lock.json` | **Reproducible.** 44 of 44 dependencies are exact versions and `npm ci` installs from a lockfile (version 3). | file read |
| Base image | `backend/Dockerfile` | **Pinned by digest** (`python:3.12-slim@sha256:5e2bdb1b…`), identical on both `FROM` lines (a test checks that). | file read |
| Playwright browser | `backend/Dockerfile`, CI job `backend-tests` | Playwright by exact version; the browser is installed at build time by Playwright itself. | file read |
| CI runners | `.github/workflows/ci.yml` | `ubuntu-24.04`. Action versions are major tags (`@v4`, `@v5`), not SHAs. | file read |
| Mailer used by the cross-service E2E | `ci.yml`, job `cross-service-e2e` | Pinned to `ec8dd1a81017f341181dbb564ffa9e6b31f69902`. | file read |

**What the CI pin covers.** A green run proves LeadBoost at the pushed commit works with Mailer `ec8dd1a…` and no
other Mailer. As of 2026-12-03 Mailer `main` is `ba1ad9de…`, but the runtime subtrees `mailer_agent/` and
`migrations/` have identical tree hashes at both commits (`a41a1eb8…`, `11cac6c2…`); only documents, scripts and
tests were added after the pin. That is an argument that the pinned pair and the current pair run the same Mailer
code. It is not a test of the current pair. Bump `ref` deliberately when the contract under test changes.

## Fresh resolution (what the ranges give today)

Run once on 2026-12-03 in a sandbox (Linux x86-64, Python 3.12.3, 1 CPU) with `pip install -r requirements.txt` into a
new virtual environment, then `pip check` (clean). This is **not** a statement about your machine, CI or production
installs.

| Package | Declared | Resolved |
|---|---|---|
| fastapi | `>=0.104.0,<0.115.0` | 0.114.2 |
| SQLAlchemy | `>=2.0.0,<3.0.0` | 2.1.9 |
| pydantic | `>=2.5.0,<3.0.0` | 2.14.4 |
| cryptography | `>=41.0.0,<42.0.0` | 41.0.7 |
| stripe | `>=8.0.0,<9.0.0` | 8.11.1 |
| playwright | `==1.65.2` | 1.65.2 |

135 packages were installed in total (declared lines plus their dependencies). The Mailer needs `cryptography>=42`,
so the two services cannot share one virtual environment; CI and production keep them apart.

## Dependabot

`.github/dependabot.yml` (added by V6C): weekly, Monday 06:00 Asia/Kolkata, grouped minor+patch updates, at most 2
open pull requests for Python and npm and 1 each for Docker and GitHub Actions. Playwright is ignored on purpose; bump
it with the procedure in the header of `backend/Dockerfile` (it may need an apt package). A structure test
(`backend/tests/infrastructure/test_dependabot_config.py`) checks directories and manifests exist. GitHub validates
the file itself when it is pushed; check the repository's Insights → Dependency graph → Dependabot tab then.

Dependabot pull requests run the normal CI, including `docker-build`. Reading a green check as "safe to merge" still
needs a person: the CI does not exercise the Playwright browser tier against live sites, and the dependency audit job
is report-only (`pip-audit … || true`).

## Smallest reproducibility improvement (recommendation, not applied)

For Python, add a **constraints file** per service (`pip install -r requirements.txt -c constraints.txt`) generated
with `pip freeze` from an environment whose test suite passed. It adds no package manager and does not change
`requirements.txt`, so Dependabot, the Dockerfile and CI keep their current shape; the workflow and Dockerfile lines
would change in a separate reviewed pull request. It is justified by the table above (ranges everywhere except one
package) and is not needed for the frontend. It was **not** applied here: it changes CI and the image build, and the
Docker build cannot run in the environment this work was produced in. It is a recommendation only; a patch is
prepared in a separate pull request if you accept it.

## Tags

No tag exists in either repository (`git ls-remote --tags origin` printed nothing on 2026-12-03). Two kinds of target
exist and must not be confused:

| Tag (suggested) | SaaS commit | Mailer commit | Meaning |
|---|---|---|---|
| `c95-managed-reply-2026-11-23` | `17b3c2bd56f242ae2ea005fc162cca857cb9eacd` (PR #22) | `ec8dd1a81017f341181dbb564ffa9e6b31f69902` (PR #30) | The C9.5 feature pair after hardening. This is the pair the SaaS cross-service CI is pinned to. |
| `c95-ops-baseline-2026-12-03` | `ba437bd047d6521d32bb741a3057e4b3297f029d` (PR #24) | `ba1ad9de1fd03241ee8b16b9ca6661d91efb04f9` (PR #32) | The V6B operational baseline: same runtime code as above plus the rehearsal harnesses, alert checker, documents and tests. |

Tags are annotated and point at a full commit ID typed explicitly, so a later merge to `main` cannot move them. Run in
each repository (replace the commit ID per the table):

```bash
git fetch origin
git ls-remote --tags origin 'refs/tags/c95-*'          # must print nothing; if it prints a line, STOP
git cat-file -t <full-commit-id>                        # must print: commit
git merge-base --is-ancestor <full-commit-id> origin/main && echo "on main"
git tag -a c95-managed-reply-2026-11-23 <full-commit-id> -m "C9.5 managed-reply feature pair after hardening"
git show --no-patch --format='%H %s' c95-managed-reply-2026-11-23^{commit}
git push origin refs/tags/c95-managed-reply-2026-11-23   # one named tag; never --tags, never -f, never --force
```

After the V6C pull request is merged, the next tag target is that merge commit (a `c95-v6c-…` name of your choice).
To retire a wrong tag, create a new tag with a new name; do not delete and recreate one.
