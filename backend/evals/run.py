"""Runs the benchmark. Start with `uv run python -m evals.run --search-only`, which needs no key."""

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime

from meetmind_checker.checker import Checker, closed_book_checker, codebase_checker, keyword_checker
from meetmind_checker.models import JSONModel, ModelError, Models
from meetmind_checker.repo_index import RepoIndex
from meetmind_checker.settings import load_env

from .dataset import BACKEND, REPOS_DIR, Claim, fetch_repos, load_claims, load_repos
from .score import decide, ratio, retrieved_evidence, score

SYSTEMS = ("memory", "keyword", "meetmind")
METRICS = {
    "correct": "Right label",
    "alert_precision": "Alerts that are right",
    "contradiction_recall": "Contradictions caught",
    "stale_recall": "  of those, outdated claims",
    "false_alert_rate": "False alerts on fine claims",
    "cites_labelled_line": "Cites our labelled line",
    "found_evidence": "Search found the evidence",
}


def show(value: dict) -> str:
    if value["rate"] is None:
        return "none"
    low, high = value["interval"]
    return f"{value['rate']:.0%} ({value['hits']}/{value['total']}, {low:.0%}-{high:.0%})"


def search_report(claims: list[Claim], indexes: dict[str, RepoIndex]) -> None:
    print("Search with the sentence itself, no AI:")
    labelled = [c for c in claims if c.evidence]
    for limit in (1, 3, 6, 10, 20):
        hits = sum(retrieved_evidence(c, indexes[c.repo].search(c.text, limit)) for c in labelled)
        print(f"  evidence in top {limit:>2}: {show(ratio(hits, len(labelled)))}")


def build(system: str, model: JSONModel, indexes: dict[str, RepoIndex]) -> dict[str, Checker]:
    make: dict[str, Callable[[str], Checker]] = {
        "memory": lambda repo: closed_book_checker(model, repo),
        "keyword": lambda repo: keyword_checker(model, indexes[repo]),
        "meetmind": lambda repo: codebase_checker(model, indexes[repo]),
    }
    return {repo: make[system](repo) for repo in indexes}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--search-only", action="store_true", help="only measure keyword search, without a model")
    parser.add_argument("--systems", nargs="+", choices=SYSTEMS, default=list(SYSTEMS))
    parser.add_argument("--model", default="", help="model name, instead of LLM_MODEL from .env")
    parser.add_argument("--smoke", type=int, metavar="N", help="try N claims per repo to check the setup")
    args = parser.parse_args()

    load_env()
    fetch_repos()
    claims = load_claims()
    indexes = {name: RepoIndex.from_repo(REPOS_DIR / name, r["include"]) for name, r in load_repos().items()}
    print(f"{len(claims)} claims, all labels verified against the pinned code.\n")
    if args.search_only:
        search_report(claims, indexes)
        return 0

    if args.smoke:
        # Every 7th claim gives a mix of labels.
        claims = [c for repo in indexes for c in [c for c in claims if c.repo == repo][::7][: args.smoke]]
    try:
        model = Models(cache_dir=BACKEND / ".cache").json_model(args.model)
        results = {}
        for system in args.systems:
            checkers = build(system, model, indexes)
            results[system] = []
            for number, claim in enumerate(claims, 1):
                results[system].append((claim, checkers[claim.repo](claim.text)))
                print(f"\r{system}: {number}/{len(claims)}", end="", file=sys.stderr, flush=True)
            print(file=sys.stderr)
    except ModelError as error:
        print(f"\nStopped: {error}\nFinished replies are saved, so running this again continues from here.", file=sys.stderr)
        return 1

    scores = {system: score(pairs) for system, pairs in results.items()}
    print(f"Model: {model.name}. Brackets show counts and the 95% range.\n")
    for system, values in scores.items():
        print(system)
        for key, name in METRICS.items():
            if system == "memory" and key in ("cites_labelled_line", "found_evidence"):
                continue
            print(f"  {name:<30}{show(values[key])}")
        print()

    checks = []
    if args.smoke:
        print("Smoke test only, too small to judge.")
    elif {"keyword", "meetmind"} <= scores.keys():
        checks = decide(scores["meetmind"], scores["keyword"])
        for name, passed in checks:
            print(f"{'PASS' if passed else 'FAIL'}  {name}")
        print("\n" + ("GO: the pilot meets the bar." if all(p for _, p in checks) else "NOT YET: the pilot misses the bar."))

    commit = subprocess.run(["git", "-C", str(BACKEND), "rev-parse", "HEAD"], capture_output=True, text=True)
    output = BACKEND / "evals" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "model": model.name,
                "commit": commit.stdout.strip(),
                "smoke": bool(args.smoke),
                "scores": scores,
                "checks": checks,
                "claims": [
                    {"system": s, "id": c.id, "claim": c.text, "expected": c.label, "evidence": c.evidence}
                    | {k: v for k, v in asdict(verdict).items() if k != "retrieved"}
                    for s, pairs in results.items()
                    for c, verdict in pairs
                ],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nEvery verdict: {output.relative_to(BACKEND)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
