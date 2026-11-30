import pytest

from evals.dataset import REPOS_DIR, Claim, DatasetError, load_claims, locate
from evals.score import decide, interval, score
from meetmind_checker.checker import Verdict


def claim(label, kind="true"):
    return Claim("x", "ky", "text", label, kind, () if label == "not_found" else (("a.ts", 10),))


def test_scores_count_the_right_things():
    results = [
        (claim("contradicted", "stale"), Verdict("contradicted", path="a.ts", line=11)),
        (claim("contradicted", "altered"), Verdict("not_found")),
        (claim("supported"), Verdict("contradicted", path="a.ts", line=10)),
        (claim("not_found"), Verdict("not_found")),
    ]
    got = {k: (v["hits"], v["total"]) for k, v in score(results).items()}
    assert got == {
        "correct": (2, 4),
        "alert_precision": (1, 2),
        "contradiction_recall": (1, 2),
        "stale_recall": (1, 1),
        "false_alert_rate": (1, 2),
        "cites_labelled_line": (1, 1),
        "found_evidence": (0, 3),
    }


def test_staying_silent_does_not_pass():
    silent = score([(claim("contradicted"), Verdict("not_found"))] * 10)
    assert [passed for _, passed in decide(silent, silent)] == [False, False, False]


def test_interval_matches_known_value():
    low, high = interval(9, 10)
    assert (round(low, 3), round(high, 3)) == (0.596, 0.982)
    assert interval(0, 0) is None


def test_locate_rejects_missing_and_ambiguous_quotes():
    assert locate("a\nb\nmark\nb", "b", after="mark") == 4
    for quote in ("b", "c"):
        with pytest.raises(DatasetError):
            locate("a\nb\nmark\nb", quote)


@pytest.mark.skipif(not (REPOS_DIR / "ky").exists(), reason="run the evals once to fetch the repos")
def test_every_label_checks_out():
    claims = load_claims()
    assert len(claims) == 60
    assert {c.repo for c in claims} == {"ky", "tenacity"}
