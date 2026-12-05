"""Website identity benchmark: a seeded stratified sample, a blank labelling sheet, and a scoring command.

WHAT THIS IS FOR
    ``run_eval.py`` reports how often Discovery's own automated website validator accepted a candidate
    (the "508 validated / 87.4%" figure). That is a reachability statistic, not an accuracy statistic: the
    validator checks HTTP status, an HTML content type and a domain deny-list, and never checks that the site
    belongs to the business (see ``application/discovery/website_validator.py``). This module turns the existing
    ``outputs/business_results.csv`` into a human-labelling exercise so that identity accuracy can be *measured*.
    It reads files only: no network, no scraping, no model calls, no invented labels.

DEFINITIONS (the benchmark's contract)
    Prediction unit
        One row of ``business_results.csv``: one search-result candidate in one query. ``business_name`` is the
        title of that search result, not a verified company name.
    URL under review
        Accepted candidate -> ``final_website``; rejected candidate -> ``website_candidate`` (the URL the
        validator turned down).
    Pipeline decision
        accepted = outcome ``selected`` or ``not_selected`` (the validator passed it);
        rejected = outcome ``no_website`` (the validator failed it; the column name is historical).
        ``duplicate`` rows are excluded from the frame (they repeat a business within a query, and no decision
        about them is being audited) and counted in the manifest.
    Label (the question a human answers, blind to the pipeline decision)
        "Is the URL under review the official website of the business this result is about?"
        ``official`` | ``not_official`` | ``unsure``  (synonyms ``correct``/``yes`` and ``incorrect``/``no`` are
        accepted). A directory, aggregator, social page, parked page, a different business, or a different
        company with a similar name is ``not_official``.
    Confusion cells
        accepted & official = TP, accepted & not_official = FP, rejected & official = FN,
        rejected & not_official = TN. ``unsure`` and missing labels are in none of them.
    Sampling frame
        Every non-duplicate row of ONE run of the evaluation over the committed query set. Results describe that
        run and that frame only; they do not describe other queries, providers, dates or customers.
    Strata
        accepted|flagged, accepted|unflagged (flagged = any ``false_positive_flags``), and
        rejected|<reason class> (http_4xx, no_verified, network_error, other). Sampling inside a stratum is a
        simple random sample made reproducible by ranking ``sha256(seed|id)``; it does not depend on file order.

WHAT THE ESTIMATES MEAN
    Per stratum: share of ``official`` among determinate labels with a Wilson interval (z = 1.96), or an exact
    value with no interval when the stratum was fully enumerated (census).
    Pooled/population: stratified (weight N_h/n_h) point estimates; precision gets a stratified standard error
    with finite-population correction and an *indicative* normal interval. Recall, false-accept rate and F1 are
    ratios of weighted counts and are reported as point estimates only. Wilson is never applied to weighted
    quantities or F1. ``unsure``/missing labels are assumed missing at random within a stratum for the point
    estimates, and worst/best-case bounds are printed beside them. Candidates are clustered inside queries and the
    sample ignores that, so every interval is optimistic by an unknown design effect.

Usage (from ``backend/``)::

    python -m discovery_eval.benchmark sample --source discovery_eval/outputs/business_results.csv \\
        --out-dir /tmp/wb --seed 20261203 --accepted-n 40 --rejected-n all
    python -m discovery_eval.benchmark score --key /tmp/wb/sample_key.csv --labels /tmp/wb/labels_filled.csv \\
        --out-dir /tmp/wb/score
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

TOOL_VERSION = "1"
Z95 = 1.959963984540054

OFFICIAL, NOT_OFFICIAL, UNSURE = "official", "not_official", "unsure"
DISPUTED = "disputed"  # two labellers answered differently (never written by a person)
DETERMINATE = (OFFICIAL, NOT_OFFICIAL)

_LABEL_SYNONYMS = {
    "official": OFFICIAL, "correct": OFFICIAL, "yes": OFFICIAL, "y": OFFICIAL,
    "not_official": NOT_OFFICIAL, "not official": NOT_OFFICIAL, "incorrect": NOT_OFFICIAL, "no": NOT_OFFICIAL,
    "n": NOT_OFFICIAL,
    "unsure": UNSURE, "unknown": UNSURE, "?": UNSURE, "cannot tell": UNSURE,
}

ACCEPTED_OUTCOMES = {"selected", "not_selected"}
REJECTED_OUTCOMES = {"no_website"}
EXCLUDED_OUTCOMES = {"duplicate"}

SHEET_COLUMNS = ["id", "query", "business_name", "category", "url_under_review", "label",
                 "reviewer_found_url", "notes"]
KEY_COLUMNS = ["id", "stratum", "decision", "population_n", "sample_n", "inclusion_probability", "weight",
               "query_id", "validator_reason", "url_under_review"]

INSTRUCTIONS = """LABELLING INSTRUCTIONS (blind sheet)

For every row decide, from your own research, whether the URL in `url_under_review` is the OFFICIAL website of the
business that the search result in `business_name` / `query` is about. You are not told what the system decided; do
not try to find out.

  label = official       the URL is that business's own website
  label = not_official   a directory, marketplace, aggregator, news/review page, social profile, parked or dead
                         page, a different business, or a different company with a similar name
  label = unsure         you cannot tell after reasonable effort (do not guess)

Leave `label` blank only for rows you have not reviewed. If you found the real site yourself, paste it into
`reviewer_found_url` (optional; not scored). `business_name` is a search-result title and may be an article or a
list headline rather than a company; if there is no identifiable business at all, label `not_official`.
Do not edit `id`. Keep the file as CSV. A second person labelling the same sheet independently (without seeing the
first labels) enables the agreement statistics; send them a fresh copy of the blank sheet.
"""


# --------------------------------------------------------------------------------------- frame and sampling
@dataclass(frozen=True)
class Candidate:
    id: str
    query_id: str
    query: str
    business_name: str
    category: str
    decision: str  # accepted | rejected
    stratum: str
    url_under_review: str
    validator_reason: str


def stable_id(query_id: str, business_name: str, website_candidate: str) -> str:
    raw = "\x1f".join([query_id, business_name, website_candidate])
    return "WB-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def reason_class(reason: str) -> str:
    r = (reason or "").strip().lower()
    if r.startswith("unreachable_http_4"):
        return "http_4xx"
    if r.startswith("no_verified_website"):
        return "no_verified"
    if r.startswith(("connection_error", "request_timed_out", "unreachable_http_5")):
        return "network_error"
    return "other"


def read_csv_rows(path: Path) -> List[Dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_frame(rows: Iterable[Dict[str, str]]) -> Tuple[List[Candidate], Counter]:
    """Return (frame, excluded-by-reason). Unknown outcomes raise: silent drops would bias the frame."""
    frame: List[Candidate] = []
    excluded: Counter = Counter()
    seen: Dict[str, Tuple[str, str, str]] = {}
    for r in rows:
        outcome = (r.get("outcome") or "").strip()
        key = (r["query_id"], r["business_name"], r["website_candidate"])
        cid = stable_id(*key)
        if cid in seen and seen[cid] != key:
            raise ValueError(f"stable id collision for {cid}")
        if cid in seen:
            excluded["repeated_key"] += 1
            continue
        seen[cid] = key
        if outcome in EXCLUDED_OUTCOMES:
            excluded["duplicate_flagged"] += 1
            continue
        if outcome in ACCEPTED_OUTCOMES:
            decision, url = "accepted", (r.get("final_website") or r.get("website_candidate") or "").strip()
            stratum = "accepted|flagged" if (r.get("false_positive_flags") or "").strip() else "accepted|unflagged"
            reason = r.get("validation_reason", "")
        elif outcome in REJECTED_OUTCOMES:
            decision, url = "rejected", (r.get("website_candidate") or "").strip()
            reason = r.get("rejected_reason", "")
            stratum = "rejected|" + reason_class(reason)
        else:
            raise ValueError(f"unknown outcome {outcome!r} for {cid}; extend the benchmark deliberately")
        if not url:
            excluded["no_url_to_review"] += 1
            continue
        frame.append(Candidate(cid, r["query_id"], r.get("query", ""), r["business_name"], r.get("category", ""),
                               decision, stratum, url, reason))
    return frame, excluded


def _rank(seed: int, cid: str, salt: str = "") -> str:
    return hashlib.sha256(f"{seed}|{salt}|{cid}".encode("utf-8")).hexdigest()


def draw_sample(frame: Sequence[Candidate], seed: int, accepted_n: int, rejected_n: Optional[int]
                ) -> Tuple[List[Candidate], Dict[str, Dict[str, int]]]:
    """Per-stratum simple random sample; rejected_n=None means a census of every rejected stratum."""
    by_stratum: Dict[str, List[Candidate]] = defaultdict(list)
    for c in frame:
        by_stratum[c.stratum].append(c)
    chosen: List[Candidate] = []
    sizes: Dict[str, Dict[str, int]] = {}
    for stratum in sorted(by_stratum):
        members = by_stratum[stratum]
        quota = accepted_n if stratum.startswith("accepted|") else rejected_n
        n = len(members) if quota is None else min(quota, len(members))
        picked = sorted(members, key=lambda c: _rank(seed, c.id))[:n]
        chosen.extend(picked)
        sizes[stratum] = {"population_n": len(members), "sample_n": n}
    chosen.sort(key=lambda c: _rank(seed, c.id, "order"))  # sheet order mixes strata
    return chosen, sizes


def _safe_cell(value: str) -> str:
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


def write_sample_files(out_dir: Path, source: Path, seed: int, accepted_n: int, rejected_n: Optional[int]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    frame, excluded = build_frame(read_csv_rows(source))
    sample, sizes = draw_sample(frame, seed, accepted_n, rejected_n)
    with open(out_dir / "labelling_sheet.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(SHEET_COLUMNS)
        for c in sample:
            w.writerow([c.id, _safe_cell(c.query), _safe_cell(c.business_name), _safe_cell(c.category),
                        _safe_cell(c.url_under_review), "", "", ""])
    with open(out_dir / "sample_key.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(KEY_COLUMNS)
        for c in sorted(sample, key=lambda c: (c.stratum, c.id)):
            s = sizes[c.stratum]
            w.writerow([c.id, c.stratum, c.decision, s["population_n"], s["sample_n"],
                        f"{s['sample_n'] / s['population_n']:.6f}", f"{s['population_n'] / s['sample_n']:.6f}",
                        c.query_id, c.validator_reason, c.url_under_review])
    (out_dir / "labelling_instructions.txt").write_text(INSTRUCTIONS, encoding="utf-8")
    manifest = {
        "tool_version": TOOL_VERSION, "seed": seed, "source_file": source.name, "source_sha256": sha256_file(source),
        "frame_size": len(frame), "excluded": dict(excluded), "accepted_n_per_stratum": accepted_n,
        "rejected_n_per_stratum": "all" if rejected_n is None else rejected_n, "strata": sizes,
        "sample_size": len(sample),
        "expected_wilson_half_width_if_fully_labelled": {
            s: {"p=0.90": _round(expected_half_width(v["sample_n"], 0.90, v["population_n"])),
                "p=0.50": _round(expected_half_width(v["sample_n"], 0.50, v["population_n"]))}
            for s, v in sizes.items()},
        "note": "half-widths assume every sampled row gets a determinate label, ignore clustering inside queries, "
                "and are 0 for a census; each unsure/missing label shrinks the effective n.",
    }
    (out_dir / "sample_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def describe_headline(rows: Iterable[Dict[str, str]]) -> dict:
    """Reproduce the 'validated / found' headline from business_results.csv rows (see run_eval/metrics)."""
    rows = list(rows)
    found = len(rows)
    outcomes = Counter(r["outcome"] for r in rows)
    validated_non_dup = outcomes["selected"] + outcomes["not_selected"]
    validated_any = sum(1 for r in rows if r["website_validated"] == "True")
    return {
        "candidates_found": found, "validated_not_duplicate": validated_non_dup,
        "validated_including_duplicates": validated_any, "duplicates": outcomes["duplicate"],
        "rejected": outcomes["no_website"],
        "headline_validated_rate": _div(validated_non_dup, found),
        "resolution_rate_including_duplicates": _div(validated_any, found),
    }


# ------------------------------------------------------------------------------------------------ statistics
def _div(a: float, b: float) -> Optional[float]:
    return None if b == 0 else a / b


def _round(x: Optional[float], nd: int = 4) -> Optional[float]:
    return None if x is None else round(x, nd)


def wilson_interval(k: int, n: int, z: float = Z95) -> Optional[Tuple[float, float]]:
    """Wilson score interval for a simple binomial proportion; None when n == 0."""
    if n <= 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def required_n(p: float, half_width: float, population: Optional[int] = None, z: float = Z95) -> int:
    """Normal-approximation sample size for a +/- half_width interval, with finite-population correction."""
    n0 = z * z * p * (1 - p) / (half_width * half_width)
    if population:
        n0 = n0 / (1 + (n0 - 1) / population)
    return math.ceil(n0)


def expected_half_width(n: int, p: float, population: Optional[int] = None) -> Optional[float]:
    if n <= 0:
        return None
    if population is not None and n >= population:
        return 0.0
    k = round(p * n)
    lo, hi = wilson_interval(k, n)  # type: ignore[misc]
    return (hi - lo) / 2


def cohen_kappa(pairs: Sequence[Tuple[str, str]]) -> Optional[float]:
    """Cohen's kappa for paired labels; None when undefined (no pairs, or chance agreement is 1)."""
    n = len(pairs)
    if n == 0:
        return None
    po = sum(1 for a, b in pairs if a == b) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum((ca[c] / n) * (cb[c] / n) for c in set(ca) | set(cb))
    if pe >= 1.0:
        return None
    return (po - pe) / (1 - pe)


# ------------------------------------------------------------------------------------------------- labels IO
def normalise_label(raw: str) -> Optional[str]:
    """Canonical label, '' for blank, None for an unrecognised value."""
    v = (raw or "").strip().lower()
    if v == "":
        return ""
    return _LABEL_SYNONYMS.get(v)


def read_labels(path: Path) -> Tuple[Dict[str, str], dict]:
    """Return ({id: canonical label}, issues). Blank = not reviewed (absent). Conflicting duplicates are dropped."""
    rows = read_csv_rows(path)
    issues = {"invalid_values": [], "duplicate_id_rows": 0, "conflicting_duplicate_ids": [], "rows": len(rows)}
    if rows and not {"id", "label"} <= set(rows[0].keys()):
        raise ValueError(f"{path.name}: needs 'id' and 'label' columns, found {list(rows[0].keys())}")
    labels: Dict[str, str] = {}
    conflicted: set = set()
    for r in rows:
        cid = (r.get("id") or "").strip()
        canon = normalise_label(r.get("label", ""))
        if canon is None:
            issues["invalid_values"].append({"id": cid, "value": (r.get("label") or "")[:30]})
            continue
        if canon == "":
            continue
        if cid in labels or cid in conflicted:
            issues["duplicate_id_rows"] += 1
            if labels.get(cid, canon) != canon:
                conflicted.add(cid)
                labels.pop(cid, None)
            continue
        labels[cid] = canon
    issues["conflicting_duplicate_ids"] = sorted(conflicted)
    return labels, issues


def read_key(path: Path) -> List[Dict[str, str]]:
    rows = read_csv_rows(path)
    need = {"id", "stratum", "decision", "population_n", "sample_n"}
    if not rows or not need <= set(rows[0].keys()):
        raise ValueError(f"{path.name}: not a sample key (needs {sorted(need)})")
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("sample key contains duplicate ids")
    per = Counter(r["stratum"] for r in rows)
    for r in rows:
        if int(r["sample_n"]) != per[r["stratum"]]:
            raise ValueError(f"sample key inconsistent: stratum {r['stratum']} lists {per[r['stratum']]} rows "
                             f"but sample_n={r['sample_n']}")
    return rows


def consensus(label_sets: Sequence[Dict[str, str]]) -> Dict[str, str]:
    """One labeller: their labels. Two or more: agreed label, DISPUTED on disagreement; a row labelled by only
    some labellers is left out (treated as missing) because it has no independent confirmation."""
    if len(label_sets) == 1:
        return dict(label_sets[0])
    ids = set.intersection(*(set(s) for s in label_sets))
    out = {}
    for cid in ids:
        vals = {s[cid] for s in label_sets}
        out[cid] = vals.pop() if len(vals) == 1 else DISPUTED
    return out


# ---------------------------------------------------------------------------------------------------- scoring
def _stratum_stats(stratum: str, group: List[Dict[str, str]], final: Dict[str, str]) -> dict:
    pop = int(group[0]["population_n"])
    n = len(group)
    c = Counter(final.get(r["id"], "missing") for r in group)
    det = c[OFFICIAL] + c[NOT_OFFICIAL]
    census = n >= pop
    out = {
        "stratum": stratum, "decision": group[0]["decision"], "population_n": pop, "sample_n": n, "census": census,
        "official": c[OFFICIAL], "not_official": c[NOT_OFFICIAL], "unsure": c[UNSURE], "disputed": c[DISPUTED],
        "missing": c["missing"], "determinate": det, "coverage": _round(_div(det, n)),
        "share_official": _round(_div(c[OFFICIAL], det)),
        "lower_bound_unsure_as_not_official": _round(_div(c[OFFICIAL], n)),
        "upper_bound_unsure_as_official": _round(_div(n - c[NOT_OFFICIAL], n)),
    }
    if det == 0:
        out["interval"] = None
        out["interval_method"] = "zero denominator: no determinate labels"
    elif census:
        out["interval"] = None
        out["interval_method"] = "census: exact over labelled units, no sampling error" + (
            "" if det == n else " (unsure/missing units unresolved; see bounds)")
    else:
        lo, hi = wilson_interval(c[OFFICIAL], det)  # type: ignore[misc]
        out["interval"] = [_round(lo), _round(hi)]
        out["interval_method"] = "wilson 95% (simple binomial within stratum; ignores clustering by query)"
    return out


def _pooled_group(stats: List[dict]) -> dict:
    """Weighted share-official over the strata of one decision group. Needs a determinate label in each."""
    stats = [s for s in stats if s["population_n"] > 0]
    N = sum(s["population_n"] for s in stats)
    if not stats:
        return {"supported": False, "reason": "no strata in this group"}
    unlabelled = [s["stratum"] for s in stats if s["determinate"] == 0]
    if unlabelled:
        return {"supported": False, "reason": "no determinate labels in: " + ", ".join(unlabelled)}
    share = sum(s["population_n"] * (s["official"] / s["determinate"]) for s in stats)
    est = share / N
    var, se_ok = 0.0, True
    for s in stats:
        w = s["population_n"] / N
        n_h, p_h = s["determinate"], s["official"] / s["determinate"]
        if s["census"] and s["determinate"] == s["population_n"]:
            continue
        if n_h < 2:
            se_ok = False
            continue
        fpc = 1 - n_h / s["population_n"]
        var += w * w * fpc * p_h * (1 - p_h) / (n_h - 1)
    lower = sum(s["population_n"] * (s["official"] / s["sample_n"]) for s in stats) / N
    upper = sum(s["population_n"] * ((s["sample_n"] - s["not_official"]) / s["sample_n"]) for s in stats) / N
    out = {"supported": True, "population_n": N, "share_official": est,
           "est_official_count": share, "est_not_official_count": N - share,
           "bound_lower": lower, "bound_upper": upper}
    if se_ok:
        se = math.sqrt(var)
        out["se"] = se
        out["indicative_interval_95"] = [max(0.0, est - Z95 * se), min(1.0, est + Z95 * se)]
        out["interval_method"] = ("stratified normal approximation with finite-population correction; "
                                  "indicative only (small strata, values near 0/1 and query clustering)")
    else:
        out["se"], out["indicative_interval_95"] = None, None
        out["interval_method"] = "not computed: a stratum has fewer than 2 determinate labels"
    return out


def score(key_rows: List[Dict[str, str]], label_sets: Sequence[Dict[str, str]], label_issues: Sequence[dict],
          labeller_names: Sequence[str]) -> dict:
    by_stratum: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for r in key_rows:
        by_stratum[r["stratum"]].append(r)
    key_ids = {r["id"] for r in key_rows}
    unknown = sorted({cid for s in label_sets for cid in s} - key_ids)
    final = consensus(label_sets)
    strata = [_stratum_stats(s, g, final) for s, g in sorted(by_stratum.items())]
    acc = [s for s in strata if s["decision"] == "accepted"]
    rej = [s for s in strata if s["decision"] == "rejected"]
    pa, pr = _pooled_group(acc), _pooled_group(rej)

    pooled: dict = {"accepted": pa, "rejected": pr}
    metrics: Dict[str, dict] = {}
    if pa["supported"]:
        metrics["precision"] = {"value": pa["share_official"], "interval_95_indicative": pa["indicative_interval_95"],
                                "se": pa.get("se"), "bounds": [pa["bound_lower"], pa["bound_upper"]],
                                "note": "share of accepted candidates whose URL is the official site"}
        metrics["accepted_error_rate"] = {"value": 1 - pa["share_official"], "note": "1 - precision"}
    else:
        metrics["precision"] = {"value": None, "unsupported": pa["reason"]}
    if pr["supported"]:
        metrics["wrongly_rejected_share"] = {
            "value": pr["share_official"], "interval_95_indicative": pr["indicative_interval_95"], "se": pr.get("se"),
            "note": "share of rejected candidates whose URL IS the official site (miss share among rejections)"}
    else:
        metrics["wrongly_rejected_share"] = {"value": None, "unsupported": pr["reason"]}
    if pa["supported"] and pr["supported"]:
        tp, fp = pa["est_official_count"], pa["est_not_official_count"]
        fn, tn = pr["est_official_count"], pr["est_not_official_count"]
        pooled["estimated_population_confusion"] = {"TP": tp, "FP": fp, "FN": fn, "TN": tn, "frame_size": tp + fp + fn + tn}
        metrics["recall"] = {"value": _div(tp, tp + fn), "note": "point estimate; no interval (ratio of weighted counts)",
                             "zero_denominator": (tp + fn) == 0}
        metrics["false_accept_rate"] = {"value": _div(fp, fp + tn), "note": "point estimate; share of truly "
                                        "non-official candidates the validator accepted", "zero_denominator": (fp + tn) == 0}
        metrics["f1"] = {"value": _div(2 * tp, 2 * tp + fp + fn), "note": "point estimate only; no interval"}
    else:
        why = "needs determinate labels in every accepted AND rejected stratum: " + (
            pa.get("reason") or pr.get("reason") or "")
        for m in ("recall", "false_accept_rate", "f1"):
            metrics[m] = {"value": None, "unsupported": why}

    agreement = None
    if len(label_sets) >= 2:
        a, b = label_sets[0], label_sets[1]
        both = sorted(set(a) & set(b) & key_ids)
        pairs = [(a[i], b[i]) for i in both]
        det_pairs = [p for p in pairs if p[0] in DETERMINATE and p[1] in DETERMINATE]
        agreement = {
            "labellers": list(labeller_names[:2]), "paired_rows": len(pairs),
            "observed_agreement": _round(_div(sum(1 for x, y in pairs if x == y), len(pairs))),
            "kappa_all_categories": _round(cohen_kappa(pairs)),
            "determinate_pairs": len(det_pairs), "kappa_official_vs_not": _round(cohen_kappa(det_pairs)),
            "note": "kappa is None when undefined (no pairs, or all labels identical)",
        }
        if len(label_sets) > 2:
            agreement["note"] += "; only the first two labellers are compared"

    sampled_urls = Counter(r["url_under_review"] for r in key_rows if r.get("url_under_review"))
    return {
        "tool_version": TOOL_VERSION, "labellers": list(labeller_names), "sampled_rows": len(key_rows),
        "label_file_issues": [dict(i, labeller=n) for i, n in zip(label_issues, labeller_names)],
        "unknown_ids_in_labels": unknown, "strata": strata, "pooled": pooled, "metrics": metrics,
        "agreement": agreement,
        "sample_duplicates": {"urls_shared_by_more_than_one_sampled_row": sum(1 for v in sampled_urls.values() if v > 1)},
        "coverage": {"determinate": sum(s["determinate"] for s in strata), "sampled": len(key_rows),
                     "unsure": sum(s["unsure"] for s in strata), "disputed": sum(s["disputed"] for s in strata),
                     "missing": sum(s["missing"] for s in strata)},
    }


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def render_report(res: dict) -> str:
    L: List[str] = ["# Website identity benchmark: scoring report", "",
                    "Frame: one evaluation run, non-duplicate candidates. Label: is the URL under review the "
                    "business's official website. Not a delivery, send or human-accuracy-of-leads figure.", ""]
    cov = res["coverage"]
    L += [f"Labellers: {', '.join(res['labellers'])}. Sampled rows {cov['sampled']}: determinate {cov['determinate']}, "
          f"unsure {cov['unsure']}, disputed {cov['disputed']}, missing {cov['missing']}.", ""]
    for i in res["label_file_issues"]:
        L.append(f"- `{i['labeller']}`: {len(i.get('invalid_values', []))} unrecognised label value(s), "
                 f"{i.get('duplicate_id_rows', 0)} duplicate-id row(s), "
                 f"{len(i.get('conflicting_duplicate_ids', []))} conflicting duplicate id(s).")
    if res["unknown_ids_in_labels"]:
        L.append(f"- {len(res['unknown_ids_in_labels'])} id(s) in the labels are not in the sample key (ignored).")
    L += ["", "## Per stratum", "",
          "| Stratum | N | n | official | not official | unsure | disputed | missing | share official | interval | method |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in res["strata"]:
        iv = "—" if not s["interval"] else f"{_pct(s['interval'][0])}–{_pct(s['interval'][1])}"
        L.append(f"| {s['stratum'].replace('|', chr(92) + '|')} | {s['population_n']} | {s['sample_n']} | {s['official']} | {s['not_official']} | "
                 f"{s['unsure']} | {s['disputed']} | {s['missing']} | {_pct(s['share_official'])} | {iv} | "
                 f"{s['interval_method']} |")
    L += ["", "Share official = official / (official + not official). Unsure, disputed and missing rows are excluded "
          "from it; their effect is bounded in the JSON (`lower_bound_unsure_as_not_official`, "
          "`upper_bound_unsure_as_official`).", "", "## Population estimates (weighted by stratum size)", ""]
    for name, m in res["metrics"].items():
        if m.get("value") is None:
            L.append(f"- **{name}**: not supported — {m.get('unsupported', 'zero denominator')}")
            continue
        extra = ""
        if m.get("interval_95_indicative"):
            lo, hi = m["interval_95_indicative"]
            extra = f" (indicative 95%: {_pct(lo)}–{_pct(hi)})"
        L.append(f"- **{name}**: {_pct(m['value'])}{extra} — {m.get('note', '')}")
    est = res["pooled"].get("estimated_population_confusion")
    if est:
        L += ["", f"Estimated confusion counts over the {est['frame_size']:.0f}-row frame (assumes unsure/missing labels "
              f"are random within a stratum): TP {est['TP']:.1f}, FP {est['FP']:.1f}, FN {est['FN']:.1f}, TN {est['TN']:.1f}."]
    ag = res["agreement"]
    L += ["", "## Agreement", ""]
    if ag is None:
        L.append("Only one labeller: agreement and kappa are not computed (they need two independent label files).")
    else:
        L.append(f"{ag['paired_rows']} rows labelled by both ({', '.join(ag['labellers'])}): observed agreement "
                 f"{_pct(ag['observed_agreement'])}, kappa (3 categories) {ag['kappa_all_categories']}, "
                 f"kappa on {ag['determinate_pairs']} official/not-official pairs {ag['kappa_official_vs_not']}.")
    L += ["", f"Sampled URLs shared by more than one sampled row: "
              f"{res['sample_duplicates']['urls_shared_by_more_than_one_sampled_row']} (not independent observations).", ""]
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------------------------------------- CLI
def _cmd_sample(a: argparse.Namespace) -> int:
    rejected_n = None if str(a.rejected_n).lower() == "all" else int(a.rejected_n)
    m = write_sample_files(Path(a.out_dir), Path(a.source), a.seed, a.accepted_n, rejected_n)
    print(json.dumps({k: m[k] for k in ("seed", "frame_size", "excluded", "strata", "sample_size")}, indent=2))
    return 0


def _cmd_score(a: argparse.Namespace) -> int:
    paths = [Path(p) for p in a.labels]
    hashes = [sha256_file(p) for p in paths]
    if len(set(hashes)) != len(hashes):
        print("ERROR: two label files are byte-identical; agreement needs independent labellers.", file=sys.stderr)
        return 2
    names = a.labeller or [p.stem for p in paths]
    if len(names) != len(paths) or len(set(names)) != len(names):
        print("ERROR: give one distinct --labeller name per --labels file.", file=sys.stderr)
        return 2
    try:
        key = read_key(Path(a.key))
        loaded = [read_labels(p) for p in paths]
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    res = score(key, [x[0] for x in loaded], [x[1] for x in loaded], names)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "score_report.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    (out / "score_report.md").write_text(render_report(res), encoding="utf-8")
    print(render_report(res))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Website identity benchmark (sample / score).")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample", help="draw a seeded stratified sample and write a blind labelling sheet")
    s.add_argument("--source", required=True, help="business_results.csv from run_eval")
    s.add_argument("--out-dir", required=True)
    s.add_argument("--seed", type=int, required=True)
    s.add_argument("--accepted-n", type=int, default=40, help="sample size per accepted stratum")
    s.add_argument("--rejected-n", default="all", help="sample size per rejected stratum, or 'all' (census)")
    s.set_defaults(func=_cmd_sample)
    c = sub.add_parser("score", help="score one or two filled label files against the sample key")
    c.add_argument("--key", required=True)
    c.add_argument("--labels", action="append", required=True, help="repeat for a second independent labeller")
    c.add_argument("--labeller", action="append", help="name per --labels file (default: file name)")
    c.add_argument("--out-dir", required=True)
    c.set_defaults(func=_cmd_score)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
