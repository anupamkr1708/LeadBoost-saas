"""Tests for discovery_eval.benchmark on synthetic data with hand-computed expectations.

No network, no application imports. The one test that reads the committed outputs/business_results.csv pins the
facts the documentation states about the 508 / 87.4% headline.
"""

import csv
import json
from fractions import Fraction
from pathlib import Path

import pytest

from discovery_eval import benchmark as bm

OUTPUTS = Path(__file__).resolve().parents[1] / "outputs"


# ----------------------------------------------------------------------------------------------- helpers
def _row(i, outcome, flags="", reason="", final=None, query_id="q1", name=None):
    url = f"https://site{i}.example/"
    return {
        "query_id": query_id, "query": f"query {query_id}", "business_name": name or f"Biz {i}", "category": "cat",
        "website_candidate": url, "final_website": url if final is None and outcome in ("selected", "not_selected") else (final or ""),
        "website_validated": "True" if outcome != "no_website" else "False", "validation_reason": "validated",
        "false_positive_flags": flags, "rejected_reason": reason, "outcome": outcome,
    }


def _synthetic_rows():
    rows, i = [], 0
    for _ in range(100):
        i += 1; rows.append(_row(i, "selected"))
    for _ in range(50):
        i += 1; rows.append(_row(i, "selected", flags="unsupported_candidate"))
    for _ in range(20):
        i += 1; rows.append(_row(i, "no_website", reason="unreachable_http_403"))
    for _ in range(10):
        i += 1; rows.append(_row(i, "no_website", reason="request_timed_out"))
    for _ in range(3):
        i += 1; rows.append(_row(i, "duplicate"))
    return rows


def _key_for(sizes):
    """sizes: {stratum: (population_n, sample_n)} -> key rows with ids f'{stratum}#{k}'."""
    out = []
    for stratum, (pop, n) in sizes.items():
        for k in range(n):
            out.append({"id": f"{stratum}#{k}", "stratum": stratum, "decision": stratum.split("|")[0],
                        "population_n": str(pop), "sample_n": str(n), "url_under_review": f"https://{stratum}/{k}"})
    return out


def _labels(stratum, official, not_official, unsure=0):
    ids = [f"{stratum}#{k}" for k in range(official + not_official + unsure)]
    vals = [bm.OFFICIAL] * official + [bm.NOT_OFFICIAL] * not_official + [bm.UNSURE] * unsure
    return dict(zip(ids, vals))


SIZES = {"accepted|unflagged": (100, 20), "accepted|flagged": (50, 10),
         "rejected|http_4xx": (20, 20), "rejected|network_error": (10, 5)}


def _known_labels():
    lab = {}
    lab.update(_labels("accepted|unflagged", 18, 2))
    lab.update(_labels("accepted|flagged", 5, 4, 1))
    lab.update(_labels("rejected|http_4xx", 12, 8))
    lab.update(_labels("rejected|network_error", 1, 4))
    return lab


# --------------------------------------------------------------------------------------- statistics
def test_wilson_reference_values():
    lo, hi = bm.wilson_interval(18, 20)
    assert (round(lo, 3), round(hi, 3)) == (0.699, 0.972)
    assert bm.wilson_interval(0, 0) is None
    lo, hi = bm.wilson_interval(20, 20)
    assert hi == 1.0 and 0.83 < lo < 0.84
    lo, hi = bm.wilson_interval(0, 10)
    assert lo == 0.0 and 0.27 < hi < 0.29


def test_required_n_and_fpc():
    assert bm.required_n(0.5, 0.05) == 385
    assert bm.required_n(0.9, 0.05) == 139
    assert bm.required_n(0.5, 0.05, population=65) < 65
    assert bm.expected_half_width(65, 0.5, population=65) == 0.0
    assert bm.expected_half_width(0, 0.5) is None


def test_kappa_known_example_and_undefined_cases():
    pairs = ([("official", "official")] * 20 + [("official", "not_official")] * 5
             + [("not_official", "official")] * 10 + [("not_official", "not_official")] * 15)
    assert bm.cohen_kappa(pairs) == pytest.approx(0.4)
    assert bm.cohen_kappa([]) is None
    assert bm.cohen_kappa([("official", "official")] * 5) is None  # chance agreement is 1


# ---------------------------------------------------------------------------------------- scoring
def test_scoring_matches_hand_computed_counts_and_estimates():
    res = bm.score(_key_for(SIZES), [_known_labels()], [{"invalid_values": [], "duplicate_id_rows": 0,
                                                         "conflicting_duplicate_ids": []}], ["a"])
    st = {s["stratum"]: s for s in res["strata"]}
    a = st["accepted|unflagged"]
    assert (a["official"], a["not_official"], a["determinate"], a["coverage"]) == (18, 2, 20, 1.0)
    assert a["share_official"] == 0.9 and a["interval"] == [0.699, 0.9721]
    f = st["accepted|flagged"]
    assert (f["official"], f["not_official"], f["unsure"], f["determinate"]) == (5, 4, 1, 9)
    assert f["coverage"] == 0.9 and f["lower_bound_unsure_as_not_official"] == 0.5
    assert f["upper_bound_unsure_as_official"] == 0.6
    c = st["rejected|http_4xx"]
    assert c["census"] and c["interval"] is None and "census" in c["interval_method"] and c["share_official"] == 0.6

    pA, pB = Fraction(9, 10), Fraction(5, 9)
    tp, fp = 100 * pA + 50 * pB, 100 * (1 - pA) + 50 * (1 - pB)
    fn, tn = 20 * Fraction(3, 5) + 10 * Fraction(1, 5), 20 * Fraction(2, 5) + 10 * Fraction(4, 5)
    m = res["metrics"]
    assert m["precision"]["value"] == pytest.approx(float(tp / (tp + fp)))
    assert m["recall"]["value"] == pytest.approx(float(tp / (tp + fn)))
    assert m["false_accept_rate"]["value"] == pytest.approx(float(fp / (fp + tn)))
    assert m["f1"]["value"] == pytest.approx(float(2 * tp / (2 * tp + fp + fn)))
    assert m["wrongly_rejected_share"]["value"] == pytest.approx(float(fn / (fn + tn)))
    conf = res["pooled"]["estimated_population_confusion"]
    assert conf["TP"] + conf["FP"] + conf["FN"] + conf["TN"] == pytest.approx(180)
    # precision standard error by the stratified formula written out by hand
    var = (2 / 3) ** 2 * 0.8 * 0.9 * 0.1 / 19 + (1 / 3) ** 2 * 0.82 * (5 / 9) * (4 / 9) / 8
    assert m["precision"]["se"] == pytest.approx(var ** 0.5)
    assert "interval_95_indicative" not in m["recall"] and "interval_95_indicative" not in m["f1"]
    assert m["precision"]["bounds"][0] < m["precision"]["value"] < m["precision"]["bounds"][1]


def test_zero_denominators_and_unsupported_metrics():
    key = _key_for(SIZES)
    res = bm.score(key, [{}], [{"invalid_values": [], "duplicate_id_rows": 0, "conflicting_duplicate_ids": []}], ["a"])
    assert all(s["determinate"] == 0 and s["share_official"] is None for s in res["strata"])
    assert all(m["value"] is None for m in res["metrics"].values())
    assert "no determinate labels" in res["metrics"]["precision"]["unsupported"]
    # accepted labelled, rejected not labelled: precision supported, recall/F1 not
    lab = {**_labels("accepted|unflagged", 18, 2), **_labels("accepted|flagged", 5, 4)}
    res = bm.score(key, [lab], [{}], ["a"])
    assert res["metrics"]["precision"]["value"] is not None
    for name in ("recall", "false_accept_rate", "f1", "wrongly_rejected_share"):
        assert res["metrics"][name]["value"] is None
    # all unsure counts as zero coverage, never as a zero rate
    allunsure = {f"{s}#{k}": bm.UNSURE for s, (_, n) in SIZES.items() for k in range(n)}
    res = bm.score(key, [allunsure], [{}], ["a"])
    assert res["coverage"]["determinate"] == 0 and res["metrics"]["precision"]["value"] is None


def test_two_labellers_disputes_and_agreement():
    key = _key_for({"accepted|unflagged": (10, 4)})
    a = {"accepted|unflagged#0": "official", "accepted|unflagged#1": "official", "accepted|unflagged#2": "not_official",
         "accepted|unflagged#3": "unsure"}
    b = {"accepted|unflagged#0": "official", "accepted|unflagged#1": "not_official", "accepted|unflagged#2": "not_official"}
    res = bm.score(key, [a, b], [{}, {}], ["a", "b"])
    s = res["strata"][0]
    assert (s["official"], s["not_official"], s["disputed"], s["missing"]) == (1, 1, 1, 1)  # #3 only labelled by one
    ag = res["agreement"]
    assert ag["paired_rows"] == 3 and ag["observed_agreement"] == pytest.approx(0.6667, abs=1e-4)
    assert ag["determinate_pairs"] == 3
    one = bm.score(key, [a], [{}], ["a"])
    assert one["agreement"] is None
    assert "Only one labeller" in bm.render_report(one)


def test_read_labels_synonyms_invalid_duplicates_and_bom(tmp_path):
    p = tmp_path / "l.csv"
    p.write_bytes("\ufeffid,label,notes\r\nWB-1,Correct,\r\nWB-2,NO,\r\nWB-3,maybe,\r\nWB-4,,\r\nWB-5,unsure,\r\n"
                  "WB-6,official,\r\nWB-6,not official,\r\nWB-7,official,\r\nWB-7,yes,\r\n".encode("utf-8"))
    labels, issues = bm.read_labels(p)
    assert labels == {"WB-1": "official", "WB-2": "not_official", "WB-5": "unsure", "WB-7": "official"}
    assert issues["invalid_values"] == [{"id": "WB-3", "value": "maybe"}]
    assert issues["conflicting_duplicate_ids"] == ["WB-6"] and issues["duplicate_id_rows"] == 2
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n")
    with pytest.raises(ValueError):
        bm.read_labels(tmp_path / "bad.csv")


def test_key_consistency_check(tmp_path):
    p = tmp_path / "k.csv"
    rows = _key_for({"accepted|unflagged": (10, 2)})
    rows[0]["sample_n"] = "3"
    with open(p, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    with pytest.raises(ValueError, match="inconsistent"):
        bm.read_key(p)


# ------------------------------------------------------------------------------- frame and sampling
def test_frame_strata_exclusions_and_unknown_outcome():
    frame, excluded = bm.build_frame(_synthetic_rows())
    c = {}
    for x in frame:
        c[x.stratum] = c.get(x.stratum, 0) + 1
    assert c == {"accepted|unflagged": 100, "accepted|flagged": 50, "rejected|http_4xx": 20,
                 "rejected|network_error": 10}
    assert excluded == {"duplicate_flagged": 3}
    assert len({x.id for x in frame}) == len(frame)
    with pytest.raises(ValueError, match="unknown outcome"):
        bm.build_frame([_row(1, "surprise")])
    # rejected rows are reviewed at the URL the validator turned down; accepted at the final site
    r = _row(1, "selected"); r["final_website"] = "https://other.example/"
    assert bm.build_frame([r])[0][0].url_under_review == "https://other.example/"
    assert bm.build_frame([_row(2, "no_website", reason="x")])[0][0].url_under_review == "https://site2.example/"


def test_reason_classes():
    assert bm.reason_class("unreachable_http_403") == "http_4xx"
    assert bm.reason_class("no_verified_website") == "no_verified"
    assert bm.reason_class("connection_error: Retryable status 429") == "network_error"
    assert bm.reason_class("request_timed_out") == "network_error"
    assert bm.reason_class("something new") == "other"


def test_sampling_is_reproducible_order_independent_and_respects_quotas():
    rows = _synthetic_rows()
    frame, _ = bm.build_frame(rows)
    s1, sizes = bm.draw_sample(frame, 7, 15, None)
    s2, _ = bm.draw_sample(list(reversed(frame)), 7, 15, None)
    assert [c.id for c in s1] == [c.id for c in s2]
    s3, _ = bm.draw_sample(frame, 8, 15, None)
    assert {c.id for c in s1} != {c.id for c in s3}
    assert sizes["accepted|unflagged"] == {"population_n": 100, "sample_n": 15}
    assert sizes["rejected|http_4xx"] == {"population_n": 20, "sample_n": 20}  # census
    assert sizes["rejected|network_error"]["sample_n"] == 10
    s4, sizes4 = bm.draw_sample(frame, 7, 15, 4)
    assert sizes4["rejected|http_4xx"]["sample_n"] == 4
    assert len({c.id for c in s4}) == len(s4)


def test_sample_files_blind_sheet_key_manifest_and_roundtrip(tmp_path):
    src = tmp_path / "business_results.csv"
    rows = _synthetic_rows()
    rows[0]["business_name"] = "=HYPERLINK(\"x\")"
    with open(src, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    out = tmp_path / "wb"
    m = bm.write_sample_files(out, src, seed=11, accepted_n=12, rejected_n=None)
    sheet = list(csv.DictReader(open(out / "labelling_sheet.csv", newline="", encoding="utf-8")))
    assert set(sheet[0]) == set(bm.SHEET_COLUMNS)
    assert not {"stratum", "decision", "outcome", "validator_reason", "confidence"} & set(sheet[0])
    assert all(r["label"] == "" for r in sheet) and len(sheet) == m["sample_size"] == 12 + 12 + 20 + 10
    assert all(not r["business_name"].startswith("=") for r in sheet)
    key = bm.read_key(out / "sample_key.csv")
    assert {r["id"] for r in key} == {r["id"] for r in sheet}
    assert m["source_sha256"] == bm.sha256_file(src) and m["excluded"] == {"duplicate_flagged": 3}
    assert m["strata"]["rejected|http_4xx"]["sample_n"] == 20
    again = bm.write_sample_files(tmp_path / "wb2", src, seed=11, accepted_n=12, rejected_n=None)
    assert (tmp_path / "wb" / "sample_key.csv").read_bytes() == (tmp_path / "wb2" / "sample_key.csv").read_bytes()
    assert again["frame_size"] == m["frame_size"] == 180

    # fill in synthetic labels (truth: accepted is official unless the id ends in 0..2, rejected never official)
    byid = {r["id"]: r for r in key}
    for r in sheet:
        k = byid[r["id"]]
        r["label"] = ("not_official" if r["id"][-1] in "012" else "official") if k["decision"] == "accepted" else "not_official"
    fill = tmp_path / "filled.csv"
    with open(fill, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(sheet[0])); w.writeheader(); w.writerows(sheet)
    assert bm.main(["score", "--key", str(out / "sample_key.csv"), "--labels", str(fill), "--out-dir", str(tmp_path / "s")]) == 0
    res = json.loads((tmp_path / "s" / "score_report.json").read_text())
    assert res["coverage"]["missing"] == 0 and res["metrics"]["wrongly_rejected_share"]["value"] == 0.0
    assert res["metrics"]["recall"]["value"] is not None
    md = (tmp_path / "s" / "score_report.md").read_text()
    assert md.startswith("# Website identity benchmark")
    assert "| accepted\\|flagged |" in md  # a bare pipe in a stratum name would split the Markdown table cell
    # the same file twice is refused as "two labellers"
    assert bm.main(["score", "--key", str(out / "sample_key.csv"), "--labels", str(fill), "--labels", str(fill),
                    "--labeller", "a", "--labeller", "b", "--out-dir", str(tmp_path / "s2")]) == 2


# ----------------------------------------------------------------- committed evaluation output facts
def test_headline_reproduced_from_committed_business_results():
    rows = bm.read_csv_rows(OUTPUTS / "business_results.csv")
    h = bm.describe_headline(rows)
    assert (h["candidates_found"], h["validated_not_duplicate"], h["duplicates"], h["rejected"]) == (581, 508, 8, 65)
    assert round(h["headline_validated_rate"], 3) == 0.874
    assert h["validated_including_duplicates"] == 516 and round(h["resolution_rate_including_duplicates"], 3) == 0.888
    # every rejected row carried a candidate URL: "no_website" means "no validated website", not "no URL found"
    assert all(r["website_candidate"] for r in rows if r["outcome"] == "no_website")
    frame, excluded = bm.build_frame(rows)
    assert len(frame) == 573 and excluded == {"duplicate_flagged": 8}
    assert sum(1 for c in frame if c.decision == "accepted") == 508
    assert sum(1 for c in frame if c.decision == "rejected") == 65
