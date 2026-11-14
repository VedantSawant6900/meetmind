import subprocess

import pytest

from meetmind_checker.checker import codebase_checker, find_quote, judge
from meetmind_checker.repo_index import Passage, RepoIndex, split_file, tokenize

PASSAGE = Passage("src/retry.ts", 40, "const defaults = {\n\tlimit: 2,\n\tretryOnTimeout: false,\n};")


class FakeModel:
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def complete_json(self, system, user):
        self.prompts.append(user)
        return self.replies.pop(0)


def test_verdict_points_at_the_quoted_line():
    model = FakeModel({"label": "contradicted", "passage": 1, "quote": "  retryOnTimeout:   false,"})
    verdict = judge(model, "It retries timeouts.", [PASSAGE])
    assert (verdict.label, verdict.path, verdict.line) == ("contradicted", "src/retry.ts", 42)


def test_quote_is_found_when_the_passage_number_is_wrong():
    other = Passage("README.md", 1, "hello")
    verdict = judge(FakeModel({"label": "supported", "passage": 1, "quote": "retryOnTimeout: false"}), "x", [other, PASSAGE])
    assert verdict.path == "src/retry.ts"


@pytest.mark.parametrize("quote", ["retryOnTimeout: true,", "", "2,", None])
def test_verdict_without_a_real_quote_stays_quiet(quote):
    verdict = judge(FakeModel({"label": "contradicted", "passage": 1, "quote": quote}), "x", [PASSAGE])
    assert verdict.label == "not_found"
    assert "dropped contradicted" in verdict.note


@pytest.mark.parametrize("reply", [{}, {"label": "false"}, {"label": None}])
def test_unknown_labels_stay_quiet(reply):
    assert judge(FakeModel(reply), "x", [PASSAGE]).label == "not_found"


def test_model_is_not_asked_when_nothing_matches():
    assert judge(FakeModel(), "x", []).label == "not_found"


def test_generated_queries_reach_the_search():
    index = RepoIndex([PASSAGE, Passage("README.md", 1, "gives up early")])
    model = FakeModel(
        {"queries": ["retryOnTimeout", 7]},
        {"label": "supported", "passage": 1, "quote": "retryOnTimeout: false"},
    )
    assert codebase_checker(model, index)("It gives up when slow.").path == "src/retry.ts"


def test_bad_query_reply_falls_back_to_the_sentence():
    model = FakeModel({"queries": None}, {"label": "not_found"})
    assert codebase_checker(model, RepoIndex([PASSAGE]))("timeout limit").label == "not_found"


def test_find_quote_spans_lines():
    assert find_quote(PASSAGE, "limit: 2, retryOnTimeout: false,") == 41


def test_tokenize_splits_identifiers():
    assert tokenize("retryOnTimeout wait_fixed HTTPError") == [
        "retryontimeout", "retry", "timeout", "wait_fixed", "wait", "fixed", "httperror", "http", "error",
    ]  # fmt: skip


def test_split_covers_every_line_with_overlap():
    passages = split_file("a.py", "\n".join(f"line {n}" for n in range(1, 76)))
    covered = {n for p in passages for n in range(p.start_line, p.end_line + 1)}
    assert covered == set(range(1, 76))
    assert all(p.text.startswith(f"line {p.start_line}\n") for p in passages)


def test_index_skips_untracked_excluded_and_linked_files(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("tracked = 1")
    (repo / "other.py").write_text("excluded = 1")
    (repo / "src" / "link.txt").symlink_to(outside)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    (repo / "src" / "untracked.py").write_text("untracked = 1")
    assert {p.path for p in RepoIndex.from_repo(repo, ["src/"]).passages} == {"src/a.py"}
