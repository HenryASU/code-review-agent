"""LSP-equivalent navigation for Python via Jedi (the engine behind jedi-language-server)."""

from __future__ import annotations

from pathlib import Path

import jedi

from ..models import CodeLocation, SymbolInfo
from .base import MAX_LOCATIONS, RepoIndex


class JediIndex(RepoIndex):
    backend = "jedi"

    def __init__(self, repo: Path):
        super().__init__(repo)
        self.project = jedi.Project(self.repo)

    def _script(self, file: str) -> jedi.Script:
        path = self.resolve(file)
        return jedi.Script(path.read_text(), path=path, project=self.project)

    def _rel(self, path: Path | None) -> str | None:
        if path is None:
            return None
        path = Path(path).resolve()
        return str(path.relative_to(self.repo)) if path.is_relative_to(self.repo) else str(path)

    def _loc(self, name) -> CodeLocation | None:
        rel = self._rel(name.module_path)
        if rel is None or name.line is None:
            return None
        return CodeLocation(file=rel, line=name.line, snippet=(name.get_line_code() or "").strip())

    def symbols_in_range(self, file: str, start: int, end: int) -> list[SymbolInfo]:
        script = self._script(file)
        out: list[SymbolInfo] = []
        seen: set[tuple[str, str, int]] = set()
        for name in script.get_names(all_scopes=True, definitions=True, references=True):
            if name.line is None or not (start <= name.line <= end):
                continue
            # Jedi's inference raises on some real-world code (e.g. AttributeError inside its flow analysis on
            # sympy). One name it cannot infer must not cost the whole grounding, so skip just that name.
            try:
                targets = script.goto(name.line, name.column, follow_imports=True) or [name]
            except Exception:  # noqa: BLE001 — any Jedi-internal failure
                targets = [name]
            for target in targets:
                rel = self._rel(target.module_path) or file
                key = (target.name, rel, target.line or 0)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    out.append(self._symbol(target, rel))
                except Exception:  # noqa: BLE001
                    continue
        return out

    @staticmethod
    def _symbol(target, rel: str) -> SymbolInfo:
        sigs = target.get_signatures() if target.type in ("function", "class") else []
        return SymbolInfo(
            name=target.full_name or target.name,
            kind=target.type,
            file=rel,
            line=target.line or 0,
            signature=sigs[0].to_string() if sigs else None,
            doc=(target.docstring(raw=True) or "")[:400] or None,
        )

    def _search(self, name: str):
        short = name.rsplit(".", 1)[-1]
        hits = list(self.project.search(short, all_scopes=True))
        if "." in name:
            exact = [h for h in hits if (h.full_name or "").endswith(name)]
            hits = exact or hits
        return [h for h in hits if h.is_definition()]

    def find_definition(self, name: str) -> list[CodeLocation]:
        locs = [loc for h in self._search(name) if (loc := self._loc(h))]
        return locs[:MAX_LOCATIONS]

    def find_references(self, name: str) -> list[CodeLocation]:
        out: list[CodeLocation] = []
        for definition in self._search(name)[:3]:
            rel = self._rel(definition.module_path)
            if rel is None or not Path(definition.module_path).is_relative_to(self.repo):
                continue
            script = self._script(rel)
            for ref in script.get_references(definition.line, definition.column, scope="project"):
                # Keep assignments elsewhere (`obj.attr = ...` is a "definition" to Jedi); drop only the declaration itself.
                if ref.module_path == definition.module_path and ref.line == definition.line:
                    continue
                if loc := self._loc(ref):
                    out.append(loc)
        return out[:MAX_LOCATIONS]
