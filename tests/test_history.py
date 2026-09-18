from crfix.history import HistoryStore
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
