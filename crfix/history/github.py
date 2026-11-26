"""Harvest resolved review threads from GitHub pull requests.

For each merged PR we take every inline review comment and pair it with the
change that followed it: the patch to the same file in the first later commit of
the PR. "Later" means after the commit the comment was written against
(`original_commit_id`), in PR order; commit dates are only a fallback, because a
rebase gives every commit a date after every comment. That pair — "what was asked" + "what actually resolved it" —
is the precedent the fixer retrieves later.

Needs GITHUB_TOKEN for anything beyond a handful of PRs (60 req/h unauthenticated).
"""

from __future__ import annotations

import os
from collections import defaultdict

import httpx

from ..models import Precedent

API = "https://api.github.com"
MAX_PATCH_CHARS = 4000


class GitHubHarvester:
    def __init__(self, repo: str, token: str | None = None, client: httpx.Client | None = None):
        self.repo = repo
        token = token or os.environ.get("GITHUB_TOKEN")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = client or httpx.Client(base_url=API, headers=headers, timeout=30)
        self._files: dict[str, list[dict]] = {}

    def _get_all(self, path: str, params: dict | None = None, limit: int = 1000) -> list[dict]:
        out: list[dict] = []
        url: str | None = path
        params = {"per_page": 100, **(params or {})}
        while url and len(out) < limit:
            resp = self.http.get(url, params=params)
            resp.raise_for_status()
            out.extend(resp.json())
            url = resp.links.get("next", {}).get("url")
            params = None  # the next link already carries the query
        return out[:limit]

    def merged_prs_before(self, cutoff: str, limit: int) -> list[dict]:
        """Up to `limit` PRs merged before `cutoff` (ISO time), newest first, via the search API.

        Used to build a review history for a past PR without leaking that PR's own resolution or anything
        merged after it."""
        q = f"repo:{self.repo} is:pr is:merged merged:<{cutoff[:19]}Z"
        out: list[dict] = []
        page = 1
        while len(out) < limit:
            resp = self.http.get("/search/issues", params={"q": q, "sort": "created", "order": "desc",
                                                           "per_page": min(100, limit), "page": page})
            resp.raise_for_status()
            items = resp.json().get("items", [])
            out.extend(items)
            if len(items) < min(100, limit):
                break
            page += 1
        return out[:limit]

    def merged_prs(self, limit: int) -> list[dict]:
        prs = self._get_all(f"/repos/{self.repo}/pulls", {"state": "closed", "sort": "updated", "direction": "desc"}, limit * 2)
        return [p for p in prs if p.get("merged_at")][:limit]

    def harvest_pr(self, number: int) -> list[Precedent]:
        comments = self._get_all(f"/repos/{self.repo}/pulls/{number}/comments")
        if not comments:
            return []
        commits = self._get_all(f"/repos/{self.repo}/pulls/{number}/commits")  # oldest first, PR order

        threads: dict[int, list[dict]] = defaultdict(list)
        for c in comments:
            threads[c.get("in_reply_to_id") or c["id"]].append(c)

        out: list[Precedent] = []
        for root_id, thread in threads.items():
            thread.sort(key=lambda c: c["created_at"])
            root = thread[0]
            path = root["path"]
            resolution = self._resolving_patch(path, later_commits(commits, root))
            out.append(
                Precedent(
                    pr=number,
                    file=path,
                    comment=root["body"],
                    discussion=[f"{_login(c)}: {c['body']}" for c in thread[1:]],
                    resolution=resolution,
                )
            )
        return out

    def _commit_files(self, sha: str) -> list[dict]:
        if sha not in self._files:  # several threads in one PR usually probe the same commits
            resp = self.http.get(f"/repos/{self.repo}/commits/{sha}")
            resp.raise_for_status()
            self._files[sha] = resp.json().get("files", [])
        return self._files[sha]

    def _resolving_patch(self, path: str, candidates: list[str]) -> str | None:
        for sha in candidates:
            for f in self._commit_files(sha):
                if f["filename"] == path and f.get("patch"):
                    return f["patch"][:MAX_PATCH_CHARS]
        return None

    def harvest(self, limit: int = 50, progress=None, merged_before: str | None = None) -> list[Precedent]:
        """Review threads from up to `limit` merged PRs that have any; with `merged_before`, only PRs merged
        before that time. Many PRs have no inline review, so up to 4x `limit` candidates are looked at."""
        out: list[Precedent] = []
        candidates = (self.merged_prs_before(merged_before, limit * 4) if merged_before
                      else self.merged_prs(limit))
        with_threads = 0
        for pr in candidates:
            got = self.harvest_pr(pr["number"])
            out.extend(got)
            with_threads += bool(got)
            if progress:
                progress(pr["number"], len(got))
            if with_threads >= limit:
                break
        return out


def later_commits(commits: list[dict], comment: dict) -> list[str]:
    """SHAs of the PR's commits that come after the one `comment` was written against."""
    shas = [c["sha"] for c in commits]
    anchor = comment.get("original_commit_id") or comment.get("commit_id")
    if anchor in shas:
        return shas[shas.index(anchor) + 1:]
    # The reviewed commit is gone from the PR (force-push): fall back to committer dates.
    return [c["sha"] for c in sorted(commits, key=lambda c: c["commit"]["committer"]["date"])
            if c["commit"]["committer"]["date"] > comment["created_at"]]


def _login(comment: dict) -> str:
    return (comment.get("user") or {}).get("login") or "ghost"  # deleted accounts come back as user: null
