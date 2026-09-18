"""Repo map backends: precise code navigation to ground the model.

`open_index` picks SCIP when an index is available (fast, cross-language, precise),
otherwise falls back to Jedi (LSP-equivalent static analysis for Python).
"""

from __future__ import annotations

from pathlib import Path

from .base import RepoIndex
from .jedi_index import JediIndex
from .scip_index import ScipIndex


def open_index(repo: str | Path, scip_json: str | Path | None = None) -> RepoIndex:
    repo = Path(repo).resolve()
    if scip_json is None:
        candidate = repo / "index.scip.json"
        if candidate.exists():
            scip_json = candidate
    if scip_json is not None:
        return ScipIndex.from_json_file(repo, scip_json)
    return JediIndex(repo)


__all__ = ["RepoIndex", "JediIndex", "ScipIndex", "open_index"]
