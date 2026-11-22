import httpx

from crfix.history import HistoryStore
from crfix.history.github import GitHubHarvester, later_commits
from crfix.history.store import tokenize
from crfix.models import Precedent

from .conftest import FIXTURES


def test_tokenize_splits_identifiers():
    toks = tokenize("provider_payload maxLength JSONField")
    assert {"provider_payload", "provider", "payload", "maxlength", "max", "length", "jsonfield"} <= set(toks)


def test_retrieves_the_precedent_that_names_the_fix():
    store = HistoryStore.load(FIXTURES / "physics" / "history.jsonl")
    hits = store.search("Use trigsimp() here instead of simplify()", file="physics/kinematics.py")
    assert [h.pr for h in hits] == [88]


def test_same_file_boost_and_cutoff():
    store = HistoryStore.load(FIXTURES / "shop" / "history.jsonl")
    hits = store.search("payloads get cut off; json.loads fails. CharField max_length", file="shop/models.py")
    assert hits[0].pr == 640
    assert 731 not in [h.pr for h in hits]  # unrelated nit is cut off


def test_roundtrip(tmp_path):
    store = HistoryStore([Precedent(pr=1, file="a.py", comment="use foo", resolution="-bar\n+foo")])
    store.save(tmp_path / "h.jsonl")
    again = HistoryStore.load(tmp_path / "h.jsonl")
    assert again.records[0].comment == "use foo"
    assert HistoryStore.load(tmp_path / "missing.jsonl").records == []


# -- dedupe and the GitHub harvester, offline ------------------------------------

def test_add_skips_duplicate_threads():
    p = Precedent(pr=1, file="a.py", comment="use foo", resolution="-bar\n+foo")
    store = HistoryStore([p])
    assert store.add(p.model_copy()) is False and len(store) == 1
    assert store.add(p.model_copy(update={"comment": "use baz"})) is True and len(store) == 2


def _commit(sha, date):
    return {"sha": sha, "commit": {"committer": {"date": date}}}


def test_later_commits_follows_pr_order_not_dates():
    # After a rebase every commit is dated after the comment; PR order still says c3 is the follow-up.
    commits = [_commit("c1", "2026-05-02T00:00:00Z"), _commit("c2", "2026-05-02T00:00:01Z"),
               _commit("c3", "2026-05-02T00:00:02Z")]
    comment = {"original_commit_id": "c2", "created_at": "2026-05-01T00:00:00Z"}
    assert later_commits(commits, comment) == ["c3"]
    # The reviewed commit was force-pushed away: fall back to dates.
    assert later_commits(commits, {"original_commit_id": "gone", "created_at": "2026-05-02T00:00:00Z"}) == ["c2", "c3"]


def _fake_github(routes: dict[str, object], log: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        log.append(str(request.url))
        key = request.url.path + ("?page=2" if request.url.params.get("page") == "2" else "")
        body = routes[key]
        headers = {}
        if key == "/repos/o/r/pulls":
            headers["link"] = '<https://api.github.com/repos/o/r/pulls?state=closed&page=2>; rel="next"'
        return httpx.Response(200, json=body, headers=headers)

    return httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))


def test_harvester_end_to_end_offline():
    root = {"id": 10, "path": "m.py", "body": "use JSONField", "created_at": "2026-05-01T10:00:00Z",
            "original_commit_id": "c1", "user": {"login": "alice"}}
    reply = {"id": 11, "in_reply_to_id": 10, "path": "m.py", "body": "done", "created_at": "2026-05-01T11:00:00Z",
             "original_commit_id": "c1", "user": None}  # deleted account
    other = {"id": 12, "path": "m.py", "body": "and a docstring", "created_at": "2026-05-01T10:30:00Z",
             "original_commit_id": "c1", "user": {"login": "bob"}}
    routes = {
        "/repos/o/r/pulls": [{"number": 7, "merged_at": "x"}, {"number": 8, "merged_at": None}],
        "/repos/o/r/pulls?page=2": [{"number": 9, "merged_at": "y"}],
        "/repos/o/r/pulls/7/comments": [reply, root, other],
        "/repos/o/r/pulls/7/commits": [_commit("c1", "2026-05-01T09:00:00Z"), _commit("c2", "2026-05-01T12:00:00Z")],
        "/repos/o/r/commits/c2": {"files": [{"filename": "m.py", "patch": "-CharField\n+JSONField"}]},
        "/repos/o/r/pulls/9/comments": [],
    }
    log: list[str] = []
    got = GitHubHarvester("o/r", client=_fake_github(routes, log)).harvest(limit=2)
    assert {(p.pr, p.comment) for p in got} == {(7, "use JSONField"), (7, "and a docstring")}
    thread = next(p for p in got if p.comment == "use JSONField")
    assert thread.discussion == ["ghost: done"] and thread.resolution == "-CharField\n+JSONField"
    assert sum("/commits/c2" in u for u in log) == 1  # fetched once for both threads
    assert any("page=2" in u for u in log)  # pagination followed; PR 8 (unmerged) skipped


def test_load_skips_malformed_lines(tmp_path, capsys):
    path = tmp_path / "h.jsonl"
    path.write_text('{"pr": 1, "file": "a.py", "comment": "use foo"}\n'
                    '{"pr": 2, "file": "b.py", "comm\n'       # truncated write
                    '{"pr": 3, "file": "c.py"}\n'             # missing required field
                    '{"pr": 4, "file": "d.py", "comment": "use bar"}\n')
    store = HistoryStore.load(path)
    assert [r.pr for r in store.records] == [1, 4]
    err = capsys.readouterr().err
    assert "skipped 2 malformed" in err and "lines 2, 3" in err


def test_save_is_atomic(tmp_path, monkeypatch):
    path = tmp_path / "h.jsonl"
    HistoryStore([Precedent(pr=1, file="a.py", comment="keep me")]).save(path)
    store = HistoryStore([Precedent(pr=2, file="b.py", comment="new")])
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    try:
        store.save(path)
    except OSError:
        pass
    assert "keep me" in path.read_text() and not list(tmp_path.glob("*.tmp"))


def test_harvest_before_cutoff_uses_search_and_stops_at_limit():
    # Only PRs merged before the reviewed PR was opened may be used, or its own resolution would leak.
    thread = {"id": 1, "path": "a.py", "body": "x", "created_at": "2020-01-01T00:00:00Z",
              "original_commit_id": "c1", "user": {"login": "a"}}
    routes = {
        "/search/issues": {"items": [{"number": 5}, {"number": 4}, {"number": 3}]},
        "/repos/o/r/pulls/5/comments": [],  # no inline review: does not count towards the limit
        "/repos/o/r/pulls/5/commits": [],
        "/repos/o/r/pulls/4/comments": [thread],
        "/repos/o/r/pulls/4/commits": [_commit("c1", "2019-12-31T00:00:00Z")],
        "/repos/o/r/pulls/3/comments": [thread],
    }
    log: list[str] = []
    got = GitHubHarvester("o/r", client=_fake_github(routes, log)).harvest(limit=1, merged_before="2020-02-03T04:05:06Z")
    assert [p.pr for p in got] == [4]
    search = next(u for u in log if "/search/issues" in u)
    assert "merged%3A%3C2020-02-03T04%3A05%3A06Z" in search and "repo%3Ao%2Fr" in search
    assert not any("/pulls/3/" in u for u in log)  # stopped once one PR with threads was found
