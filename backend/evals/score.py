"""Turns verdicts into the numbers that decide whether the project goes ahead."""

import math

from meetmind_checker.checker import Verdict

from .dataset import Claim

# Set before any model was run. Do not tune these to fit the results.
MIN_ALERT_PRECISION = 0.85
MIN_CONTRADICTION_RECALL = 0.50
MIN_EXTRA_CORRECT = 5
LINE_TOLERANCE = 2


def interval(successes: int, total: int) -> tuple[float, float] | None:
    """95% Wilson interval, which stays honest for small samples."""
    if not total:
        return None
    z, rate = 1.96, successes / total
    centre = rate + z * z / (2 * total)
    margin = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (centre - margin) / scale), min(1.0, (centre + margin) / scale)


def ratio(successes: int, total: int) -> dict:
    return {
        "hits": successes,
        "total": total,
        "rate": successes / total if total else None,
        "interval": interval(successes, total),
    }


def cites_evidence(claim: Claim, verdict: Verdict) -> bool:
    if verdict.path is None or verdict.line is None:
        return False
    return any(verdict.path == path and abs(verdict.line - line) <= LINE_TOLERANCE for path, line in claim.evidence)


def retrieved_evidence(claim: Claim, passages: list) -> bool:
    return any(p.path == path and p.start_line <= line <= p.end_line for p in passages for path, line in claim.evidence)


def score(results: list[tuple[Claim, Verdict]]) -> dict:
    alerts = [(c, v) for c, v in results if v.label == "contradicted"]
    contradicted = [(c, v) for c, v in results if c.label == "contradicted"]
    harmless = [(c, v) for c, v in results if c.label != "contradicted"]
    with_evidence = [(c, v) for c, v in results if c.evidence]
    decided = [(c, v) for c, v in with_evidence if v.label == c.label]

    def right(pairs: list) -> int:
        return sum(c.label == v.label for c, v in pairs)

    return {
        "correct": ratio(right(results), len(results)),
        "alert_precision": ratio(right(alerts), len(alerts)),
        "contradiction_recall": ratio(right(contradicted), len(contradicted)),
        "stale_recall": ratio(*_count([p for p in contradicted if p[0].kind == "stale"], right)),
        "false_alert_rate": ratio(sum(v.label == "contradicted" for _, v in harmless), len(harmless)),
        # Strict: the citation has to match our line, though another line may prove it too.
        "cites_labelled_line": ratio(sum(cites_evidence(c, v) for c, v in decided), len(decided)),
        "found_evidence": ratio(sum(retrieved_evidence(c, v.retrieved) for c, v in with_evidence), len(with_evidence)),
    }


def _count(pairs: list, right) -> tuple[int, int]:
    return right(pairs), len(pairs)


def decide(checker: dict, keyword: dict) -> list[tuple[str, bool]]:
    precision = checker["alert_precision"]["rate"]
    recall = checker["contradiction_recall"]["rate"]
    extra = checker["correct"]["hits"] - keyword["correct"]["hits"]
    return [
        (f"At least {MIN_ALERT_PRECISION:.0%} of alerts are right", precision is not None and precision >= MIN_ALERT_PRECISION),
        (f"Catches at least {MIN_CONTRADICTION_RECALL:.0%} of contradictions", recall is not None and recall >= MIN_CONTRADICTION_RECALL),
        (f"At least {MIN_EXTRA_CORRECT} more claims right than keyword search ({extra:+d})", extra >= MIN_EXTRA_CORRECT),
    ]
