from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..models import CodeLocation, RepoContext, SymbolInfo

MAX_LOCATIONS = 12


class RepoIndex(ABC):
    """Code navigation over a repository checkout."""

    backend: str = "base"

    def __init__(self, repo: Path):
        self.repo = Path(repo).resolve()

    # -- file access ---------------------------------------------------------

    def resolve(self, file: str) -> Path:
        path = (self.repo / file).resolve()
        if not path.is_relative_to(self.repo):
            raise ValueError(f"path escapes repository: {file}")
        return path

    def read_lines(self, file: str, start: int, end: int, numbered: bool = True) -> str:
        """1-indexed, inclusive line range."""
        lines = self.resolve(file).read_text().splitlines()
        start = max(start, 1)
        end = min(end, len(lines))
        if not numbered:
            return "\n".join(lines[start - 1 : end])
        return "\n".join(f"{i:>5}  {lines[i - 1]}" for i in range(start, end + 1))

    def snippet(self, file: str, line: int) -> str:
        try:
            return self.read_lines(file, line, line, numbered=False).strip()
        except (OSError, ValueError):
            return ""

    # -- navigation (backend-specific) ---------------------------------------

    @abstractmethod
    def symbols_in_range(self, file: str, start: int, end: int) -> list[SymbolInfo]:
        """Symbols referenced or defined in the line range, resolved to their definitions."""

    @abstractmethod
    def find_definition(self, name: str) -> list[CodeLocation]:
        """Definitions of a symbol by (possibly dotted) name."""

    @abstractmethod
    def find_references(self, name: str) -> list[CodeLocation]:
        """Usages of a symbol by (possibly dotted) name."""

    # -- composite -----------------------------------------------------------

    def context_for(self, file: str, line: int, end_line: int | None = None, radius: int = 12) -> RepoContext:
        end_line = end_line or line
        symbols = self.symbols_in_range(file, line, end_line)
        definitions: list[CodeLocation] = []
        references: list[CodeLocation] = []
        seen: set[str] = set()
        for sym in symbols:
            if sym.name in seen:
                continue
            seen.add(sym.name)
            if sym.file != file or not (line <= sym.line <= end_line):
                definitions.append(CodeLocation(file=sym.file, line=sym.line, snippet=self.snippet(sym.file, sym.line)))
            for ref in self.find_references(sym.name):
                if ref.file == file and line <= ref.line <= end_line:
                    continue
                references.append(ref)
        return RepoContext(
            backend=self.backend,
            commented_code=self.read_lines(file, line - radius, end_line + radius),
            symbols=symbols,
            definitions=_dedupe(definitions)[:MAX_LOCATIONS],
            references=_dedupe(references)[:MAX_LOCATIONS],
        )


def _dedupe(locs: list[CodeLocation]) -> list[CodeLocation]:
    out, seen = [], set()
    for loc in locs:
        key = (loc.file, loc.line)
        if key not in seen:
            seen.add(key)
            out.append(loc)
    return out
