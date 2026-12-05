# Website identity benchmark

How to measure whether Discovery picks the *right* website, and what the existing "validated" rate does and does not
say. Code: `discovery_eval/benchmark.py`; tests: `discovery_eval/tests/test_benchmark.py`. Nothing here scrapes, calls a
model or invents labels; a person does the labelling.

## What "508 validated / 87.4%" measures

Read from `discovery_eval/metrics.py` and `run_eval.py` and reproduced by a test from the committed
`outputs/business_results.csv`:

| Quantity | Value | Where it comes from |
|---|---|---|
| Denominator: candidates found | 581 | sum over 113 queries of the raw candidates returned by search, **before** de-duplication |
| Numerator: validated | 508 | candidates whose website passed `WebsiteValidator` **and** were not flagged as a within-query duplicate |
| Rate | 508 / 581 = 87.4% | the 8 duplicates are in the denominator only; counting them as validated gives 516 / 581 = 88.8% (the "resolution" figure) |
| Rejected | 65 | outcome `no_website` |

The validator (`application/discovery/website_validator.py`) accepts a URL when the request returns HTTP 200/301/302,
the content type is HTML (a missing header passes), and the domain is not on a deny-list. It never compares the page with the business. So the
figure is a **reachability rate** for search-result candidates. It is not precision, not recall, and not a measure
of how many leads have the right website. Specific consequences visible in the CSV:

- Every one of the 581 rows came from one provider (`serper_business_search`), and every row, including all 65
  rejected ones, carried a candidate URL. The outcome label `no_website` therefore means "no *validated* website
  remains", and the report's "validation failure rate 0.0%" is an artifact of the validator clearing `website` on failure.
- Rejection reasons: 32 HTTP 403 (probably bot blocking of a real site), 19 `no_verified_website`, 14 network
  errors/timeouts/429. Some rejections are likely false negatives; nothing in the existing outputs can say how many.
- `business_name` is the title of a search result, not a verified company name; some rows are articles or Q&A pages.
- Existing `manual_review.csv` has one row per accepted business and **no** rejected rows, no stable ID and no
  independent ground truth, so it cannot support false-negative or recall estimates. It is left as is.

## Design

| Decision | Choice |
|---|---|
| Prediction unit | one row of `business_results.csv` (one search-result candidate in one query) |
| URL under review | accepted → `final_website`; rejected → `website_candidate` (the URL turned down) |
| Sampling frame | the 573 non-duplicate rows of one run (508 accepted, 65 rejected); the 8 duplicate rows are excluded and counted |
| Strata | `accepted|flagged` (309), `accepted|unflagged` (199), `rejected|http_4xx` (32), `rejected|no_verified` (19), `rejected|network_error` (14) |
| Selection | simple random sample inside each stratum, made reproducible by ranking `sha256(seed|id)`; independent of file order and Python version |
| Stable ID | `WB-` + first 12 hex of `sha256(query_id, business_name, website_candidate)`; collisions raise |
| Label question (asked blind) | "Is the URL under review the official website of this business?" → `official` / `not_official` / `unsure` (`correct`/`incorrect`/`yes`/`no` accepted) |

The labelling sheet contains no pipeline decision, stratum, validator reason or confidence, so the labeller answers the
same question for accepted and rejected candidates. That is what makes the ground truth for rejected candidates
independent of the pipeline. The key (decision, stratum, weights) stays in a separate file used only by the scorer.

Confusion cells: accepted & official = TP; accepted & not official = FP; rejected & official = FN; rejected & not
official = TN. `unsure`, disputed and missing labels are in none of them.

## Commands (WSL, from `backend/`, any Python with the repo's requirements)

```bash
python -m discovery_eval.benchmark sample \
  --source discovery_eval/outputs/business_results.csv --out-dir "$HOME/wb-sample" \
  --seed 20261203 --accepted-n 40 --rejected-n all
# -> labelling_sheet.csv (blank, give to the labeller), sample_key.csv (keep), sample_manifest.json,
#    labelling_instructions.txt. Re-running with the same arguments gives byte-identical files.

python -m discovery_eval.benchmark score --key "$HOME/wb-sample/sample_key.csv" \
  --labels "$HOME/wb-sample/labelling_sheet_filled.csv" --out-dir "$HOME/wb-sample/score"
# second independent labeller (fresh copy of the BLANK sheet, filled without seeing the first):
#   add  --labels labeller_b.csv --labeller a --labeller b
```

Default allocation is 145 rows: 40 per accepted stratum and a census of all 65 rejected rows. Change
`--accepted-n` / `--rejected-n`. Do not change the seed after labelling has started; the key is tied to it.

## What the scorer reports, and how far to trust it

- **Per stratum:** counts, coverage (determinate / sampled), share official with a **Wilson 95% interval** (a simple
  binomial inside one stratum). When a stratum was fully enumerated (the rejected strata by default) the value is exact
  over the labelled rows and **no interval is printed**; there is no sampling error, only labelling error.
- **Population estimates** weight each stratum by N_h / n_h: precision (accepted official share), wrongly-rejected
  share, estimated TP/FP/FN/TN, recall, false-accept rate, F1. Precision gets a stratified standard error with
  finite-population correction and an *indicative* normal interval; recall, false-accept rate and F1 are ratios of
  weighted counts and are **point estimates only**. Wilson is not applied to them.
- **Unsure and missing labels:** excluded from the share, assumed missing at random within a stratum, and bounded
  (`lower_bound_unsure_as_not_official`, `upper_bound_unsure_as_official`). Each unsure shrinks the effective n; plan the
  sample about 1 / (expected determinate share) larger. A metric needing a stratum with zero determinate labels is
  reported "not supported", never as 0.
- **Agreement:** with two independent label files, observed agreement and Cohen's kappa (three categories, and
  official-vs-not on determinate pairs). Disagreements become `disputed` and are excluded like unsure. One file → no
  agreement statistic. Two byte-identical files are refused.
- **Bookkeeping:** unrecognised label values, duplicate and conflicting IDs, IDs not in the key, and sampled URLs shared by
  several rows are listed.

Expected precision for the default plan if every row gets a determinate label (Wilson half-width, ignoring clustering):
a 40-row accepted stratum gives about ±9.6 points at 90% official and ±14.8 at 50%. To reach ±5 points at p = 0.9 in a
stratum a normal-approximation calculation needs about 139 rows before the finite-population correction
(`required_n`). Candidates cluster inside 113 queries and the sample ignores that, so real uncertainty is larger by an
unknown design effect.

## What it cannot tell you

- It describes this one run (Serper only, one date, the committed query set), not other providers, queries, dates or
  customers, and not whether a *person* at that company can be reached.
- A correct website is not a correct contact, a deliverable address or a good lead.
- It does not measure delivery. "Official website" labels say nothing about send, SMTP acceptance or replies.
- Results from synthetic labels in the tests demonstrate the arithmetic only; no real label exists yet.
