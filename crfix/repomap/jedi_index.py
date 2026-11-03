"""LSP-equivalent navigation for Python via Jedi (the engine behind jedi-language-server)."""

from __future__ import annotations

import ast
from pathlib import Path

import jedi

from ..models import CodeLocation, SymbolInfo
from .base import EXTERNAL, MAX_LOCATIONS, RepoIndex


class JediIndex(RepoIndex):
    backend = "jedi"

    def __init__(self, repo: Path):
        super().__init__(repo)
        self.project = jedi.Project(self.repo, added_sys_path=source_roots(self.repo))

    def _script(self, file: str) -> jedi.Script:
        return jedi.Script(self.source(file), path=self.resolve(file), project=self.project)

    def _rel(self, path: Path | None) -> str | None:
        """Repo-relative POSIX path, EXTERNAL for anything outside the repo (stdlib, site-packages,
        typeshed), so host paths never reach a prompt."""
        if path is None:
            return None
        path = Path(path).resolve()
        return path.relative_to(self.repo).as_posix() if path.is_relative_to(self.repo) else EXTERNAL

    def _loc(self, name) -> CodeLocation | None:
        rel = self._rel(name.module_path)
        if rel is None or name.line is None:
            return None
        return CodeLocation(file=rel, line=name.line, snippet=_safe(lambda: name.get_line_code() or "", "").strip())

    def symbols_in_range(self, file: str, start: int, end: int) -> list[SymbolInfo]:
        script = self._script(file)
        start, end = statement_span(self.source(file), start, end)
        out: list[SymbolInfo] = []
        seen: set[tuple[str, str, int]] = set()
        for name in script.get_names(all_scopes=True, definitions=True, references=True):
            if name.line is None or not (start <= name.line <= end):
                continue
            targets = _ordered(_safe(lambda: script.goto(name.line, name.column, follow_imports=True), None) or [name])
            for target in targets:
                rel = self._rel(target.module_path) or file
                key = (target.name, rel, target.line or 0)
                if key in seen:
                    continue
                seen.add(key)
                out.append(
                    SymbolInfo(
                        name=_safe(lambda: target.full_name, None) or target.name,
                        kind=target.type,
                        file=rel,
                        line=target.line or 0,
                        signature=_safe(lambda: _signature(target), None),
                        doc=_safe(lambda: (target.docstring(raw=True) or "")[:400], "") or None,
                    )
                )
        return out

    def _search(self, name: str):
        short = name.rsplit(".", 1)[-1]
        hits = _ordered(_safe(lambda: list(self.project.search(short, all_scopes=True)), []))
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
            if rel is None or rel == EXTERNAL:
                continue
            script = self._script(rel)
            refs = _ordered(_safe(lambda: script.get_references(definition.line, definition.column, scope="project"), []))
            for ref in refs:
                # Keep assignments elsewhere (`obj.attr = ...` is a "definition" to Jedi); drop only the declaration itself.
                if ref.module_path == definition.module_path and ref.line == definition.line:
                    continue
                if loc := self._loc(ref):
                    out.append(loc)
        return out[:MAX_LOCATIONS]


def source_roots(repo: Path) -> list[str]:
    """`src/` and `lib/` layouts (ansible keeps its package in lib/ansible): add them to Jedi's sys.path
    so `import ansible` resolves into the repo and names read `ansible.x`, not `lib.ansible.x`."""
    return [str(repo / d) for d in ("src", "lib")
            if (repo / d).is_dir() and any((repo / d).glob("*/__init__.py"))]


def _ordered(names):
    """Jedi returns some results (several `goto` targets, project search hits) in an order that changes
    between runs. Sort by location so the same input gives the same prompt, and so the MAX_LOCATIONS
    cut keeps the same locations every time."""
    return sorted(names, key=lambda n: (str(n.module_path or ""), n.line or 0, n.column or 0, n.name or ""))


def _safe(fn, default):
    """Jedi raises internal errors (AttributeError, KeyError, RecursionError ...) on some real code, e.g.
    sympy's test_pycode.py. One bad inference must cost one symbol, not the whole repo map."""
    try:
        return fn()
    except Exception:
        return default


def _signature(target) -> str | None:
    if target.type not in ("function", "class"):
        return None
    sigs = target.get_signatures()
    return sigs[0].to_string() if sigs else None


def statement_span(code: str, start: int, end: int) -> tuple[int, int]:
    """Widen [start, end] to the smallest enclosing simple statement (or compound-statement header).

    A comment anchored on line 3 of a 4-line call is about the call, but Jedi only reports names on
    the lines they appear on — so without this the callee on line 1 is missed. Falls back to the
    original range when the file does not parse.
    """
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return start, end
    best: tuple[int, int] | None = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt) or node.end_lineno is None:
            continue
        lo, hi = node.lineno, node.end_lineno
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.stmt):
            # compound statement: only its header belongs to it, not the whole body
            hi = max(lo, body[0].lineno - 1)
            if getattr(node, "decorator_list", None):
                lo = min(d.lineno for d in node.decorator_list)
        if lo <= start and end <= hi and (best is None or hi - lo < best[1] - best[0]):
            best = (lo, hi)
    return best or (start, end)
