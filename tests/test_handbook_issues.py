"""Known problems of the handbook: the open GitHub issues, read completely or not at all.

The defect that matters most: a list that is cut short, empty or taken from an error answer looks like "no known
problems". So every way GitHub can answer badly has its case, and each ends in ``IssuesUnavailable``.
"""
from __future__ import annotations

import email.message
import io
import json
import urllib.error
from pathlib import Path

import pytest
import yaml

from braunschweig.documentation.handbook.issues import Issue, IssuesUnavailable, areas_of, fetch_open_issues

TEMPLATES = Path(__file__).resolve().parents[1] / ".github" / "ISSUE_TEMPLATE"
API = "https://api.github.com/repos/TUBS-IVS/eqasim-bs/issues"


def issue_json(number, labels=("area:fleet",), body="", **extra):
    return {"number": number, "title": f"Issue {number}", "body": body,
            "labels": [{"name": name} for name in labels], **extra}


ISSUE_1 = issue_json(1, body="**Stages:** `a.b`, `c.d`\n\n> **In short:** First sentence.\n")
ISSUE_2 = issue_json(2, labels=("area:home", "bug"))


def http_error(code, reset=None):
    headers = email.message.Message()
    if reset is not None:
        headers["x-ratelimit-remaining"] = "0"
        headers["x-ratelimit-reset"] = str(reset)
    return urllib.error.HTTPError(API, code, "answer", headers, io.BytesIO(b'{"message": "no"}'))


class Response:
    def __init__(self, body: bytes, link: str | None = None):
        self.body, self.headers = body, email.message.Message()
        if link:
            self.headers["Link"] = link

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class GitHub:
    """Stand-in for ``urlopen``: serves ``pages`` one by one, or one fixed ``answer`` (bytes or an exception)."""

    def __init__(self, answer=None, pages=None, next_url=None):
        self.answer, self.pages, self.requests, self.next_url = answer, pages, [], next_url

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        if self.pages is None:
            if isinstance(self.answer, BaseException):
                raise self.answer
            return Response(self.answer)
        index = len(self.requests) - 1
        last = index == len(self.pages) - 1
        link = None if last else f'<{self.next_url or f"{API}?page={index + 2}"}>; rel="next", <{API}?page=9>; rel="last"'
        return Response(json.dumps(self.pages[index]).encode(), link)


def test_all_pages_are_read():  # review focus 3
    assert [issue.number for issue in fetch_open_issues(opener=GitHub(pages=[[ISSUE_1], [ISSUE_2]]))] == [1, 2]


@pytest.mark.parametrize("answer, words", [(http_error(403, reset=1766530000), "rate limit"), (http_error(502), "502"),
                                           (TimeoutError(), "timed out"), (b'{"message": "x"}', "no list"),
                                           (b"[]", "no open issue"), (b"{broken", "not JSON"),
                                           (urllib.error.URLError("down"), "down")])
def test_no_answer_is_never_an_empty_list(answer, words):  # review focus 3
    with pytest.raises(IssuesUnavailable, match=words):
        fetch_open_issues(opener=GitHub(answer))


def test_a_later_page_that_fails_fails_the_whole_read():
    class Second(GitHub):
        def __call__(self, request, timeout=None):
            if self.requests:
                raise TimeoutError()
            return super().__call__(request, timeout)

    with pytest.raises(IssuesUnavailable, match="timed out"):
        fetch_open_issues(opener=Second(pages=[[ISSUE_1], [ISSUE_2]]))


def test_a_later_page_that_is_no_list_fails_the_whole_read():
    with pytest.raises(IssuesUnavailable, match="no list"):
        fetch_open_issues(opener=GitHub(pages=[[ISSUE_1], {"message": "x"}]))


def test_the_page_limit_is_an_error_not_a_cut_list():
    class Endless(GitHub):
        def __call__(self, request, timeout=None):
            self.requests.append((request, timeout))
            return Response(json.dumps([ISSUE_1]).encode(), f'<{API}?page=2>; rel="next"')

    with pytest.raises(IssuesUnavailable, match="more than 50 pages"):
        fetch_open_issues(opener=Endless())


def test_a_link_to_another_host_is_not_followed():
    github = GitHub(pages=[[ISSUE_1], [ISSUE_2]], next_url="https://evil.example/issues?page=2")
    with pytest.raises(IssuesUnavailable, match="another host"):
        fetch_open_issues(token="SECRET", opener=github)
    assert len(github.requests) == 1


def test_token_goes_only_into_the_header_and_never_into_a_message():
    github = GitHub(pages=[[ISSUE_1]])
    fetch_open_issues(token="SECRET", opener=github)
    request, timeout = github.requests[0]
    assert request.get_header("Authorization") == "Bearer SECRET"
    assert request.get_header("User-agent") == "eqasim-bs-handbook"
    assert "SECRET" not in request.full_url and timeout == 30 and "per_page=100" in request.full_url
    with pytest.raises(IssuesUnavailable) as raised:
        fetch_open_issues(token="SECRET", opener=GitHub(http_error(502)))
    assert "SECRET" not in str(raised.value)
    no_token = GitHub(pages=[[ISSUE_1]])
    fetch_open_issues(opener=no_token)
    assert not no_token.requests[0][0].has_header("Authorization")


def test_pull_requests_and_unlabelled_issues_are_skipped():
    answer = [issue_json(3, pull_request={"url": "x"}), issue_json(4, labels=("bug",)), ISSUE_1]
    assert [issue.number for issue in fetch_open_issues(opener=GitHub(pages=[answer]))] == [1]


def test_only_pull_requests_and_unlabelled_is_no_open_issue():
    with pytest.raises(IssuesUnavailable, match="no open issue"):
        fetch_open_issues(opener=GitHub(pages=[[issue_json(4, labels=("bug",))]]))


def test_fields_are_read_unchanged():
    issue = fetch_open_issues(opener=GitHub(pages=[[ISSUE_1]]))[0]
    assert issue == Issue(1, "Issue 1", "First sentence.", ("a.b", "c.d"), ("area:fleet",))


def test_issue_without_short_sentence_and_stages():
    issue = fetch_open_issues(opener=GitHub(pages=[[issue_json(5, body=None)]]))[0]
    assert issue.short is None and issue.steps == ()
    none = fetch_open_issues(opener=GitHub(pages=[[issue_json(6, body="**Stages:** none (documentation)")]]))[0]
    assert none.steps == ()


def test_markup_in_text_is_kept_unchanged():
    body = "> **In short:** <script>x</script> [a](b) `c` {include}\n"
    assert fetch_open_issues(opener=GitHub(pages=[[issue_json(7, body=body)]]))[0].short == "<script>x</script> [a](b) `c` {include}"


AREA_OF_STEP = {"a.b": "fleet", "c.d": "home", "e.f": "fleet"}


def test_areas_come_from_the_steps_first():
    issue = Issue(1, "t", None, ("a.b", "c.d", "e.f", "unknown"), ("area:work",))
    assert areas_of(issue, AREA_OF_STEP) == ("fleet", "home")


def test_areas_come_from_the_labels_without_steps():
    issue = Issue(1, "t", None, (), ("area:work", "area:docs", "bug"))
    assert areas_of(issue, AREA_OF_STEP) == ("work",)
    assert areas_of(Issue(1, "t", None, ("unknown",), ("area:work",)), AREA_OF_STEP) == ("work",)


def test_no_area_means_general_page_only():
    assert areas_of(Issue(1, "t", None, (), ("area:data", "area:tooling")), AREA_OF_STEP) == ()


def test_no_issue_template_sets_an_area_label():  # otherwise everybody could put an issue on the site
    labels = {path.name: yaml.safe_load(path.read_text("utf-8")).get("labels") or [] for path in TEMPLATES.glob("*.yml")}
    assert labels["data-request.yml"] == ["data-request"]  # a label of its own is fine, the site does not read it
    assert [name for name, value in labels.items() if "area:" in str(value)] == []
