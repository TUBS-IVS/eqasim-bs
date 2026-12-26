"""The open GitHub issues that the handbook shows as known problems.

Only issues with an ``area:*`` label count, because only a maintainer can set one (no issue template sets one).
The list is complete or the read fails: a rate limit, an error answer, a page that is not a list, a broken body,
a cut connection and more than ``MAX_PAGES`` pages all raise :class:`IssuesUnavailable`. An empty list must never
look like "no known problems". The words of an issue are text of others and are kept unchanged here; making them
harmless is the job of ``text.py``. Standard library only.
"""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Mapping

from braunschweig.documentation.schema import MODEL_AREAS

API_HOST = "api.github.com"
ISSUES_URL = f"https://{API_HOST}/repos/TUBS-IVS/eqasim-bs/issues?state=open&per_page=100"
USER_AGENT = "eqasim-bs-handbook"
TIMEOUT_SECONDS = 30
MAX_PAGES = 50
AREA_PREFIX = "area:"

_SHORT = re.compile(r"\*\*In short:\*\*[ \t]*(.+)")
_STAGES = re.compile(r"\*\*Stages:\*\*[ \t]*(.*)")
_BACKTICKED = re.compile(r"`([^`]+)`")
_NEXT = re.compile(r'<([^>]*)>\s*;\s*rel="next"')


class IssuesUnavailable(RuntimeError):
    """The list of open issues could not be read completely. The build must stop and say why."""


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    short: str | None
    steps: tuple[str, ...]
    labels: tuple[str, ...]


def _request(url: str, token: str | None) -> urllib.request.Request:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")  # only here, only for api.github.com
    return request


def _read_page(url: str, token: str | None, opener: Callable) -> tuple[object, str | None]:
    """One page: its decoded JSON and the ``Link`` header. Every failure is an ``IssuesUnavailable`` (no token in it)."""
    try:
        with opener(_request(url, token), timeout=TIMEOUT_SECONDS) as response:
            body, link = response.read(), response.headers.get("Link")
    except urllib.error.HTTPError as error:
        if error.code in (403, 429) and error.headers.get("x-ratelimit-remaining") == "0":
            raise IssuesUnavailable(f"GitHub rate limit reached (resets at epoch second "
                                    f"{error.headers.get('x-ratelimit-reset')}): run the build again later or "
                                    "pass a token") from None
        raise IssuesUnavailable(f"GitHub answered HTTP {error.code} for the list of open issues") from None
    except TimeoutError:
        raise IssuesUnavailable(f"GitHub timed out after {TIMEOUT_SECONDS} s") from None
    except urllib.error.URLError as error:
        reason = error.reason
        text = "timed out" if isinstance(reason, TimeoutError) else str(reason)
        raise IssuesUnavailable(f"GitHub could not be reached ({text})") from None
    except (OSError, http.client.HTTPException) as error:
        raise IssuesUnavailable(f"the connection to GitHub failed or was cut ({type(error).__name__})") from None
    try:
        return json.loads(body), link
    except ValueError:
        raise IssuesUnavailable("the answer of GitHub is not JSON") from None


def _next_url(link: str | None) -> str | None:
    match = _NEXT.search(link or "")
    if not match:
        return None
    url = match.group(1)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != API_HOST:
        raise IssuesUnavailable("the next page of GitHub points to another host and is not followed")
    return url


def _issue(entry: object) -> Issue | None:
    """The issue of one list entry; ``None`` for a pull request or an issue without ``area:*`` label."""
    if not isinstance(entry, dict) or not isinstance(entry.get("number"), int):
        raise IssuesUnavailable("an entry of the list of GitHub is not an issue")
    if "pull_request" in entry:
        return None
    labels = tuple(str(label.get("name")) for label in entry.get("labels") or () if isinstance(label, dict))
    if not any(label.startswith(AREA_PREFIX) for label in labels):
        return None
    body = entry.get("body") or ""
    short = _SHORT.search(body)
    stages = _STAGES.search(body)
    return Issue(number=entry["number"], title=str(entry.get("title") or ""),
                 short=short.group(1).strip() if short else None,
                 steps=tuple(_BACKTICKED.findall(stages.group(1))) if stages else (), labels=labels)


def fetch_open_issues(token: str | None = None, opener: Callable = urllib.request.urlopen) -> list[Issue]:
    """All open issues with an ``area:*`` label, in the order of GitHub; raises ``IssuesUnavailable`` otherwise."""
    issues: list[Issue] = []
    url: str | None = ISSUES_URL
    for _ in range(MAX_PAGES):
        data, link = _read_page(url, token, opener)
        if not isinstance(data, list):
            raise IssuesUnavailable("the answer of GitHub is no list of issues (no list on this page)")
        issues.extend(issue for issue in map(_issue, data) if issue)
        url = _next_url(link)
        if url is None:
            break
    else:
        raise IssuesUnavailable(f"the list of GitHub has more than {MAX_PAGES} pages: not read completely")
    if not issues:
        raise IssuesUnavailable("GitHub lists no open issue with an area label: treated as an error, not as 'no problems'")
    return issues


def areas_of(issue: Issue, area_of_step: Mapping[str, str]) -> tuple[str, ...]:
    """Chapters of an issue: those of its steps, else its labels that are a model area, else none (general page)."""
    from_steps = tuple(dict.fromkeys(area_of_step[step] for step in issue.steps if step in area_of_step))
    if from_steps:
        return from_steps
    labels = (label[len(AREA_PREFIX):] for label in issue.labels if label.startswith(AREA_PREFIX))
    return tuple(dict.fromkeys(label for label in labels if label in MODEL_AREAS))
