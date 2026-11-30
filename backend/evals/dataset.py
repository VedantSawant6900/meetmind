"""Loads the benchmark and checks every label against the pinned repositories."""

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPOS_DIR = BACKEND / ".repos"
CLAIMS_FILE = Path(__file__).with_name("claims.jsonl")
REPOS_FILE = Path(__file__).with_name("repos.json")

KIND_LABELS = {"true": "supported", "altered": "contradicted", "stale": "contradicted", "absent": "not_found"}


class DatasetError(ValueError):
    pass


@dataclass(frozen=True)
class Claim:
    id: str
    repo: str
    text: str
    label: str
    kind: str
    evidence: tuple[tuple[str, int], ...]  # (path, line) pairs


def git(repo: str, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(REPOS_DIR / repo), *args], capture_output=True, text=True)
    if result.returncode:
        raise DatasetError(f"git {' '.join(args)} failed in {repo}: {result.stderr.strip()}")
    return result.stdout


def load_repos() -> dict[str, dict]:
    return json.loads(REPOS_FILE.read_text(encoding="utf-8"))


def fetch_repos() -> None:
    """Clone the benchmark repositories if needed and check out the pinned commits."""
    REPOS_DIR.mkdir(exist_ok=True)
    for name, repo in load_repos().items():
        if not (REPOS_DIR / name).exists():
            print(f"Cloning {repo['url']}")
            subprocess.run(["git", "clone", "-q", repo["url"], str(REPOS_DIR / name)], check=True)
        if git(name, "rev-parse", "HEAD").strip() != repo["commit"]:
            git(name, "checkout", "-q", repo["commit"])


def locate(text: str, quote: str, after: str | None = None) -> int:
    """Return the line of a quote, which must appear exactly once (after a marker, the first one)."""
    start = 0
    if after:
        if text.count(after) != 1:
            raise DatasetError(f"marker must appear once: {after!r}")
        start = text.index(after)
    found = text.count(quote, start)
    if found == 0 or (found > 1 and not after):
        raise DatasetError(f"quote appears {found} times: {quote!r}")
    return text.count("\n", 0, text.index(quote, start)) + 1


def load_claims() -> list[Claim]:
    repos = load_repos()
    for name, repo in repos.items():
        if git(name, "rev-parse", "HEAD").strip() != repo["commit"] or git(name, "status", "--porcelain"):
            raise DatasetError(f"{name} is not a clean checkout of {repo['commit']}")

    claims, seen = [], set()
    for line in CLAIMS_FILE.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        try:
            claims.append(_check_row(row, repos))
        except (DatasetError, KeyError) as error:
            raise DatasetError(f"{row.get('id')}: {error!r}") from error
        if row["id"] in seen or row["claim"] in seen:
            raise DatasetError(f"{row['id']}: duplicate")
        seen.update((row["id"], row["claim"]))
    return claims


def _check_row(row: dict, repos: dict) -> Claim:
    if KIND_LABELS[row["kind"]] != row["label"]:
        raise DatasetError("label does not match kind")
    if bool(row["evidence"]) != (row["label"] != "not_found"):
        raise DatasetError("only not_found claims may lack evidence")

    include = repos[row["repo"]]["include"]
    evidence = []
    for item in row["evidence"]:
        if not any(item["path"] == i or (i.endswith("/") and item["path"].startswith(i)) for i in include):
            raise DatasetError(f"{item['path']} is not indexed")
        text = (REPOS_DIR / row["repo"] / item["path"]).read_text(encoding="utf-8")
        evidence.append((item["path"], locate(text, item["quote"], item.get("after"))))

    if row["kind"] == "stale":
        # The old line must exist in the old version, and today's proof must not.
        old = row["old"]
        if old["quote"] not in git(row["repo"], "show", f"{old['ref']}:{old['path']}"):
            raise DatasetError("old quote is not in the old version")
        for item in row["evidence"]:
            if item["quote"] in git(row["repo"], "show", f"{old['ref']}:{item['path']}"):
                raise DatasetError("current evidence already existed in the old version")
    return Claim(row["id"], row["repo"], row["claim"], row["label"], row["kind"], tuple(evidence))
