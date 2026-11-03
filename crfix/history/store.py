"""JSONL store of past review threads with BM25 retrieval.

Each line is a `Precedent` (pr, file, comment, resolution, discussion).
Retrieval scores lexical overlap with the new comment + code, boosted when the
precedent touched the same file or the same directory — conventions are local.
"""

from __future__ import annotations

import math
import os
import re
import sys
from collections import Counter
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from ..models import Precedent

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]+|\d+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_STOP = frozenset(
    "the a an and or of to in is it this that for be on with as are was if not we you i can should would "
    "here there do does use used using self def return import from none true false".split()
)


def tokenize(text: str) -> list[str]:
    out = []
    for tok in _TOKEN.findall(text):
        parts = [tok] + [p for p in re.split(r"_+", _CAMEL.sub("_", tok)) if p and p != tok]
        for p in parts:
            p = p.lower()
            if p not in _STOP and len(p) > 1:
                out.append(p)
    return out


class HistoryStore:
    def __init__(self, records: list[Precedent] | None = None, k1: float = 1.4, b: float = 0.75):
        self.records: list[Precedent] = []
        self.k1, self.b = k1, b
        self._docs: list[Counter] = []
        self._df: Counter = Counter()
        self._avgdl = 0.0
        self._keys: set[tuple[str, str, str]] = set()
        for r in records or []:
            self.add(r)

    # -- persistence ---------------------------------------------------------

    @classmethod
    def load(cls, path: str | Path) -> "HistoryStore":
        path = Path(path)
        if not path.exists():
            return cls()
        records, bad = [], []
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(Precedent.model_validate_json(line))
            except ValidationError:
                bad.append(n)
        if bad:
            # One hand-edited or truncated line must not take the whole history (and every resolve) down.
            print(f"crfix: {path}: skipped {len(bad)} malformed line(s): lines {', '.join(map(str, bad[:10]))}"
                  + (" ..." if len(bad) > 10 else ""), file=sys.stderr)
        return cls(records)

    def save(self, path: str | Path) -> None:
        """Write atomically: an interrupted harvest leaves the previous file intact, not half a line."""
        path = Path(path)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(r.model_dump_json(exclude={"score"}) + "\n" for r in self.records))
        try:
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    # -- indexing ------------------------------------------------------------

    @staticmethod
    def _text(r: Precedent) -> str:
        # The path is matched by the file/directory boost in `search`, not lexically.
        return " ".join([r.comment, *r.discussion, r.resolution or ""])

    def add(self, r: Precedent) -> bool:
        """Index `r` unless the same thread (pr, file, comment) is already stored. Returns whether it was added,
        so re-running `crfix harvest` into the same file does not double every thread and skew BM25."""
        key = (str(r.pr), r.file, r.comment)
        if key in self._keys:
            return False
        self._keys.add(key)
        tf = Counter(tokenize(self._text(r)))
        self.records.append(r)
        self._docs.append(tf)
        self._df.update(tf.keys())
        self._avgdl = sum(sum(d.values()) for d in self._docs) / len(self._docs)
        return True

    def __len__(self) -> int:
        return len(self.records)

    # -- retrieval -----------------------------------------------------------

    def _bm25(self, query: list[str], i: int) -> float:
        doc, n = self._docs[i], len(self._docs)
        dl = sum(doc.values())
        score = 0.0
        for term in set(query):
            f = doc.get(term, 0)
            if not f:
                continue
            idf = math.log(1 + (n - self._df[term] + 0.5) / (self._df[term] + 0.5))
            score += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self._avgdl))
        return score

    def search(
        self, query: str, file: str | None = None, k: int = 5, min_score: float = 0.5, rel_cutoff: float = 0.25
    ) -> list[Precedent]:
        """Top-k by BM25 (with file/directory boost); drops hits scoring under `rel_cutoff` × the best hit."""
        if not self.records:
            return []
        q = tokenize(query)
        scored = []
        for i, r in enumerate(self.records):
            s = self._bm25(q, i)
            if s <= 0:
                continue
            if file:
                if r.file == file:
                    s *= 1.5
                elif PurePosixPath(r.file).parent == PurePosixPath(file).parent:
                    s *= 1.2
            scored.append((s, i))
        scored.sort(reverse=True)
        floor = max(min_score, rel_cutoff * scored[0][0]) if scored else min_score
        return [self.records[i].model_copy(update={"score": round(s, 3)}) for s, i in scored[:k] if s >= floor]
