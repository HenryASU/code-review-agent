"""SCIP-backed navigation.

Produce the input with any SCIP indexer, then dump it to JSON:

    scip-python index . --project-name myproj     # or scip-typescript, scip-java, rust-analyzer scip ...
    scip print --json index.scip > index.scip.json

Both proto field spellings (snake_case and protojson lowerCamelCase) are accepted.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..models import CodeLocation, SymbolInfo
from .base import EXTERNAL, MAX_LOCATIONS, RepoIndex

ROLE_DEFINITION = 0x1


def _get(obj: dict, snake: str, default=None):
    camel = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), snake)
    return obj.get(snake, obj.get(camel, default))


def display_name(symbol: str) -> str:
    """Human-readable dotted name for a SCIP symbol string."""
    if symbol.startswith("local "):
        return symbol
    # "<scheme> <manager> <package> <version> <descriptors>"
    parts = symbol.split(" ", 4)
    descriptors = parts[4] if len(parts) == 5 else symbol
    names = re.findall(r"`([^`]+)`|([^/#.`()\[\]:!]+)", descriptors)
    return ".".join(a or b for a, b in names if (a or b))


@dataclass
class _Occ:
    file: str
    line: int  # 1-indexed
    symbol: str
    is_def: bool


class ScipIndex(RepoIndex):
    backend = "scip"

    def __init__(self, repo: Path, index: dict):
        super().__init__(repo)
        self.by_symbol: dict[str, list[_Occ]] = defaultdict(list)
        self.by_file: dict[str, list[_Occ]] = defaultdict(list)
        self.info: dict[str, dict] = {}
        for doc in index.get("documents", []):
            path = _get(doc, "relative_path")
            for sym in doc.get("symbols", []):
                self.info[sym["symbol"]] = sym
            for occ in doc.get("occurrences", []):
                symbol = occ.get("symbol")
                rng = occ.get("range") or []
                if not symbol or not rng:
                    continue
                o = _Occ(path, int(rng[0]) + 1, symbol, bool(int(_get(occ, "symbol_roles", 0)) & ROLE_DEFINITION))
                self.by_symbol[symbol].append(o)
                self.by_file[path].append(o)
        for sym in index.get("external_symbols", index.get("externalSymbols", [])):
            self.info.setdefault(sym["symbol"], sym)

    @classmethod
    def from_json_file(cls, repo: str | Path, path: str | Path) -> "ScipIndex":
        return cls(Path(repo), json.loads(Path(path).read_text()))

    def _match(self, name: str) -> list[str]:
        want = name.strip(".")
        return [s for s in self.by_symbol if (d := display_name(s)) == want or d.endswith("." + want)]

    def _symbol_info(self, symbol: str, occ: _Occ | None) -> SymbolInfo:
        info = self.info.get(symbol, {})
        docs = info.get("documentation") or []
        return SymbolInfo(
            name=display_name(symbol),
            kind=str(info.get("kind")) if info.get("kind") is not None else None,
            file=occ.file if occ else EXTERNAL,
            line=occ.line if occ else 0,
            signature=docs[0] if docs else None,
            doc="\n".join(docs[1:])[:400] or None,
        )

    def symbols_in_range(self, file: str, start: int, end: int) -> list[SymbolInfo]:
        out, seen = [], set()
        for occ in self.by_file.get(file, []):
            if not (start <= occ.line <= end) or occ.symbol in seen or occ.symbol.startswith("local "):
                continue
            seen.add(occ.symbol)
            defs = [o for o in self.by_symbol[occ.symbol] if o.is_def]
            out.append(self._symbol_info(occ.symbol, defs[0] if defs else None))
        return out

    def _locs(self, name: str, want_def: bool) -> list[CodeLocation]:
        out = []
        for symbol in self._match(name):
            for o in self.by_symbol[symbol]:
                if o.is_def == want_def:
                    out.append(CodeLocation(file=o.file, line=o.line, snippet=self.snippet(o.file, o.line)))
        return out[:MAX_LOCATIONS]

    def find_definition(self, name: str) -> list[CodeLocation]:
        return self._locs(name, want_def=True)

    def find_references(self, name: str) -> list[CodeLocation]:
        return self._locs(name, want_def=False)
