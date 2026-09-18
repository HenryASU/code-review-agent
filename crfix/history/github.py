"""Harvest resolved review threads from GitHub pull requests.

For each merged PR we take every inline review comment and pair it with the
change that followed it: the patch to the same file in the first commit pushed
after the comment. That pair — "what was asked" + "what actually resolved it" —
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

    def merged_prs(self, limit: int) -> list[dict]:
        prs = self._get_all(f"/repos/{self.repo}/pulls", {"state": "closed", "sort": "updated", "direction": "desc"}, limit * 2)
        return [p for p in prs if p.get("merged_at")][:limit]

    def harvest_pr(self, number: int) -> list[Precedent]:
        comments = self._get_all(f"/repos/{self.repo}/pulls/{number}/comments")
        if not comments:
            return []
        commits = self._get_all(f"/repos/{self.repo}/pulls/{number}/commits")
        commit_dates = [(c["commit"]["committer"]["date"], c["sha"]) for c in commits]
        commit_dates.sort()

        threads: dict[int, list[dict]] = defaultdict(list)
        for c in comments:
            threads[c.get("in_reply_to_id") or c["id"]].append(c)

        out: list[Precedent] = []
        for root_id, thread in threads.items():
            thread.sort(key=lambda c: c["created_at"])
            root = thread[0]
            path = root["path"]
            resolution = self._resolving_patch(path, root["created_at"], commit_dates)
            out.append(
                Precedent(
                    pr=number,
                    file=path,
                    comment=root["body"],
                    discussion=[f'{c["user"]["login"]}: {c["body"]}' for c in thread[1:]],
                    resolution=resolution,
                )
            )
        return out

    def _resolving_patch(self, path: str, after: str, commit_dates: list[tuple[str, str]]) -> str | None:
        for date, sha in commit_dates:
            if date <= after:
                continue
            resp = self.http.get(f"/repos/{self.repo}/commits/{sha}")
            resp.raise_for_status()
            for f in resp.json().get("files", []):
                if f["filename"] == path and f.get("patch"):
                    return f["patch"][:MAX_PATCH_CHARS]
        return None

    def harvest(self, limit: int = 50, progress=None) -> list[Precedent]:
        out: list[Precedent] = []
        for pr in self.merged_prs(limit):
            got = self.harvest_pr(pr["number"])
            out.extend(got)
            if progress:
                progress(pr["number"], len(got))
        return out
