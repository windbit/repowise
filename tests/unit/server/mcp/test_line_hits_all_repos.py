"""Federated literal lines must preserve repository identity and partial failures."""

from types import SimpleNamespace

from repowise.server.mcp_server import _line_hits


def test_lines_from_each_repo_carry_its_alias() -> None:
    row = {"path": "gateway/env.py", "line": 7, "kind": "reference", "text": "X"}
    answered = [(SimpleNamespace(alias="console"), None), (SimpleNamespace(alias="runtime"), ([row], [], True))]
    assert _line_hits._across_repos(answered, tag=True) == ([{"repo": "runtime", **row}], [], True)


def test_a_failing_repo_marks_the_lines_incomplete() -> None:
    reason = "runtime: line search failed"
    answered = [(SimpleNamespace(alias="runtime"), ([], [reason], True))]
    assert _line_hits._across_repos(answered, tag=True) == ([], [reason], True)


def test_no_lines_anywhere_leaves_the_response_untouched() -> None:
    assert _line_hits._across_repos([(SimpleNamespace(alias="console"), None)], tag=True) is None
