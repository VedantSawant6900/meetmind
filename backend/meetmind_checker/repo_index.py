"""Splits a repository into passages and finds the ones that match some words."""

import math
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

CHUNK_LINES = 30
CHUNK_STEP = 20
MAX_FILE_BYTES = 400_000

_STOPWORDS = frozenset(
    "a an and are as at be but by can do does don for from get gets has have if in is it its "
    "just ll no not of on or our re s so t that the their then there they this to up us ve was "
    "we when will with you your".split()
)


@dataclass(frozen=True)
class Passage:
    path: str
    start_line: int
    text: str

    @property
    def end_line(self) -> int:
        return self.start_line + self.text.count("\n")


def tokenize(text: str) -> list[str]:
    """Lowercase words, with code identifiers kept whole and also split into parts."""
    tokens: list[str] = []
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+", text):
        parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", word)
        whole = word.lower().strip("_")
        tokens.append(whole)
        if len(parts) > 1:
            tokens.extend(part.lower() for part in parts)
    return [t for t in tokens if t and t not in _STOPWORDS]


class RepoIndex:
    """BM25 search over the passages of a repository."""

    def __init__(self, passages: list[Passage]) -> None:
        if not passages:
            raise ValueError("No passages to index")
        self.passages = passages
        self._counts = [Counter(tokenize(f"{p.path}\n{p.text}")) for p in passages]
        self._lengths = [sum(c.values()) for c in self._counts]
        self._average_length = (sum(self._lengths) / len(passages)) or 1
        self._document_frequency = Counter(t for c in self._counts for t in c)

    @classmethod
    def from_repo(cls, root: Path, include: list[str] | None = None) -> "RepoIndex":
        tracked = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"], check=True, capture_output=True, text=True
        ).stdout.split("\0")
        passages: list[Passage] = []
        for name in sorted(filter(None, tracked)):
            path = root / name
            if include and not any(name == i or (i.endswith("/") and name.startswith(i)) for i in include):
                continue
            # A tracked symlink could point outside the repository.
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            passages.extend(split_file(name, text))
        return cls(passages)

    def search(self, query: str, limit: int) -> list[Passage]:
        return self.search_many([query], limit)

    def search_many(self, queries: list[str], limit: int) -> list[Passage]:
        """Search several queries and merge the rankings with reciprocal rank fusion."""
        fused: dict[int, float] = {}
        for query in queries:
            for rank, index in enumerate(self._rank(query)[:50]):
                fused[index] = fused.get(index, 0) + 1 / (60 + rank)
        order = sorted(fused, key=lambda i: (-fused[i], i))
        return [self.passages[i] for i in order[:limit]]

    def _rank(self, query: str) -> list[int]:
        scores: dict[int, float] = {}
        total = len(self.passages)
        for term in set(tokenize(query)):
            frequency = self._document_frequency.get(term)
            if not frequency:
                continue
            weight = math.log(1 + (total - frequency + 0.5) / (frequency + 0.5))
            for index, counts in enumerate(self._counts):
                if count := counts.get(term):
                    norm = 1.5 * (0.25 + 0.75 * self._lengths[index] / self._average_length)
                    scores[index] = scores.get(index, 0) + weight * count * 2.5 / (count + norm)
        return sorted(scores, key=lambda i: (-scores[i], i))


def split_file(path: str, text: str) -> list[Passage]:
    lines = text.splitlines()
    passages = []
    for start in range(0, len(lines), CHUNK_STEP):
        chunk = "\n".join(lines[start : start + CHUNK_LINES])
        if chunk.strip():
            passages.append(Passage(path, start + 1, chunk))
        if start + CHUNK_LINES >= len(lines):
            break
    return passages
