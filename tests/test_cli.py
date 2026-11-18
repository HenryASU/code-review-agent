"""CLI behaviour a first-time user sees, offline."""

import json

import pytest

from crfix import cli
from crfix.history import HistoryStore
from crfix.llm import LLMError
from crfix.models import Precedent


def test_context_runs_offline(physics, capsys):
    rc = cli.main(["context", "--repo", str(physics), "--file", "physics/kinematics.py", "--line", "9",
                   "--comment", "Use trigsimp() instead of simplify()"])
    out = capsys.readouterr().out
    assert rc == 0 and "# repo map (jedi)" in out and 'pr="88"' in out


def test_missing_file_is_a_message_not_a_traceback(physics, capsys):
    rc = cli.main(["context", "--repo", str(physics), "--file", "physics/nope.py", "--line", "1", "--comment", "x"])
    assert rc == 1 and "file not found" in capsys.readouterr().err


@pytest.mark.parametrize("exc, needle", [
    (TypeError('"Could not resolve authentication method. Expected one of api_key"'), "ANTHROPIC_API_KEY"),
    (LLMError("no accepted submit_fix_plan after 30 turns"), "model call failed"),
])
def test_resolve_errors_are_explained(physics, monkeypatch, capsys, exc, needle):
    from crfix import pipeline

    def boom(self, comment):
        raise exc

    monkeypatch.setattr(pipeline.Resolver, "resolve", boom)
    monkeypatch.setattr("crfix.llm.anthropic.Anthropic", lambda: None)  # never build a real client
    rc = cli.main(["resolve", "--repo", str(physics), "--file", "physics/kinematics.py", "--line", "9",
                   "--comment", "x"])
    assert rc == 1 and needle in capsys.readouterr().err


def test_unexpected_errors_still_raise(physics, monkeypatch):
    from crfix import pipeline

    monkeypatch.setattr(pipeline.Resolver, "ground", lambda self, c: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        cli.main(["context", "--repo", str(physics), "--file", "physics/kinematics.py", "--line", "9", "--comment", "x"])


def test_harvest_twice_does_not_duplicate(tmp_path, monkeypatch, capsys):
    from crfix.history import github

    got = [Precedent(pr=1, file="a.py", comment="use foo", resolution="+foo")]
    monkeypatch.setattr(github.GitHubHarvester, "__init__", lambda self, repo: None)
    monkeypatch.setattr(github.GitHubHarvester, "harvest", lambda self, limit, progress: list(got))
    out = tmp_path / "h.jsonl"
    for _ in range(2):
        assert cli.main(["harvest", "o/r", "--out", str(out)]) == 0
    assert len(HistoryStore.load(out)) == 1
    assert "0 new threads (1 already stored)" in capsys.readouterr().out
    assert json.loads(out.read_text().splitlines()[0])["pr"] == 1
