from crfix.repomap import JediIndex, ScipIndex, open_index
from crfix.repomap.scip_index import display_name


def test_jedi_context_finds_cross_file_usages(shop):
    ctx = JediIndex(shop).context_for("shop/models.py", 16)
    names = {s.name for s in ctx.symbols}
    assert "shop.fields.CharField" in names
    ref_lines = {(r.file, r.line) for r in ctx.references}
    # Both the write (json.dumps) and the read (json.loads) of the field — the root-cause evidence.
    assert ("shop/payments.py", 7) in ref_lines
    assert ("shop/payments.py", 12) in ref_lines
    assert any(d.file == "shop/fields.py" for d in ctx.definitions)


def test_jedi_find_definition_dotted(physics):
    idx = JediIndex(physics)
    locs = idx.find_definition("trigsimp")
    assert [(l.file, l.line) for l in locs] == [("physics/cas.py", 27)]
    assert idx.find_definition("physics.cas.simplify")[0].line == 22


def test_read_lines_rejects_escape(shop):
    import pytest

    with pytest.raises(ValueError):
        JediIndex(shop).read_lines("../../etc/passwd", 1, 2)


SCIP_JSON = {
    "documents": [
        {
            "relativePath": "physics/cas.py",
            "occurrences": [
                {"range": [21, 4, 12], "symbol": "scip-python python physics 0.1 `physics.cas`/simplify().", "symbolRoles": 1},
            ],
            "symbols": [{"symbol": "scip-python python physics 0.1 `physics.cas`/simplify().",
                         "documentation": ["def simplify(expr: Expr) -> Expr", "General-purpose simplification."]}],
        },
        {
            "relative_path": "physics/kinematics.py",
            "occurrences": [
                {"range": [8, 11, 19], "symbol": "scip-python python physics 0.1 `physics.cas`/simplify()."},
                {"range": [7, 4, 8], "symbol": "local 3", "symbol_roles": 1},
            ],
        },
    ]
}


def test_scip_display_name():
    assert display_name("scip-python python physics 0.1 `physics.cas`/simplify().") == "physics.cas.simplify"
    assert display_name("scip-typescript npm pkg 1.0 src/`util.ts`/Parser#parse().") == "src.util.ts.Parser.parse"


def test_scip_index_navigation(physics):
    idx = ScipIndex(physics, SCIP_JSON)
    syms = idx.symbols_in_range("physics/kinematics.py", 9, 9)
    assert [(s.name, s.file, s.line) for s in syms] == [("physics.cas.simplify", "physics/cas.py", 22)]
    assert syms[0].signature == "def simplify(expr: Expr) -> Expr"
    assert [(l.file, l.line) for l in idx.find_definition("simplify")] == [("physics/cas.py", 22)]
    assert [(l.file, l.line) for l in idx.find_references("cas.simplify")] == [("physics/kinematics.py", 9)]


def test_open_index_prefers_scip(physics):
    import json

    (physics / "index.scip.json").write_text(json.dumps(SCIP_JSON))
    assert open_index(physics).backend == "scip"
    (physics / "index.scip.json").unlink()
    assert open_index(physics).backend == "jedi"


def test_jedi_symbols_survive_inference_errors(shop, monkeypatch):
    # Jedi raises on some real code (AttributeError in its flow analysis on sympy); grounding must degrade, not crash.
    import jedi

    def boom(self, *args, **kwargs):
        raise AttributeError("'NoneType' object has no attribute 'type'")

    monkeypatch.setattr(jedi.Script, "goto", boom)
    syms = JediIndex(shop).symbols_in_range("shop/models.py", 16, 16)
    assert syms  # each name falls back to itself instead of aborting the whole range
