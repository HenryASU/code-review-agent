from crfix.repomap import JediIndex, ScipIndex, open_index
from crfix.repomap.base import EXTERNAL
from crfix.repomap.jedi_index import source_roots, statement_span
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


# -- robustness on real code (found by validation/ground_subset.py) -------------

MULTILINE = '''\
def f(x):
    assert_parse_error(
        "graph [edge [ source a ] "
        + "node [ id a ] ]"
    )
    return x


@decorator
def g():
    pass
'''


def test_statement_span_widens_to_enclosing_statement():
    # Comment on line 4 (a string continuation) is about the call that starts on line 2.
    assert statement_span(MULTILINE, 4, 4) == (2, 5)
    # Compound statements contribute only their header, not their body.
    assert statement_span(MULTILINE, 1, 1) == (1, 1)
    assert statement_span(MULTILINE, 6, 6) == (6, 6)
    # Decorators belong to the def they decorate.
    assert statement_span(MULTILINE, 10, 10) == (9, 10)
    # Unparseable files keep the requested range.
    assert statement_span("def broken(:\n", 1, 1) == (1, 1)


def test_multiline_call_symbols_are_found(physics):
    (physics / "physics/multi.py").write_text(
        "from physics.cas import simplify\n\n\ndef h(e):\n    return simplify(\n        e\n    )\n")
    names = {s.name for s in JediIndex(physics).symbols_in_range("physics/multi.py", 6, 6)}
    assert "physics.cas.simplify" in names


def test_jedi_internal_error_costs_one_symbol(physics, monkeypatch):
    import jedi

    real_goto = jedi.Script.goto

    def flaky(self, line, column, **kw):
        if line == 9 and column > 10:  # `simplify(expr)` call; Jedi crashes like it does on sympy
            raise AttributeError("'NoneType' object has no attribute 'type'")
        return real_goto(self, line, column, **kw)

    monkeypatch.setattr(jedi.Script, "goto", flaky)
    ctx = JediIndex(physics).context_for("physics/kinematics.py", 9)
    assert ctx.commented_code  # no exception escapes


def test_external_symbols_do_not_leak_host_paths(shop):
    ctx = JediIndex(shop).context_for("shop/payments.py", 7)
    for s in ctx.symbols:
        assert s.file == EXTERNAL or not s.file.startswith("/"), s
    assert all(not d.file.startswith("/") for d in ctx.definitions + ctx.references)
    assert any(s.file == EXTERNAL for s in ctx.symbols)  # json.dumps


def test_src_and_lib_layouts(tmp_path):
    (tmp_path / "lib" / "pkg").mkdir(parents=True)
    (tmp_path / "lib" / "pkg" / "__init__.py").write_text("")
    (tmp_path / "src").mkdir()  # no package inside: ignored
    assert source_roots(tmp_path) == [str(tmp_path / "lib")]


def test_non_utf8_commented_file_still_grounds(physics):
    (physics / "physics/latin1.py").write_bytes(b"from physics.cas import simplify\nname = 'caf\xe9'\n")
    ctx = JediIndex(physics).context_for("physics/latin1.py", 2)
    assert "name = 'caf" in ctx.commented_code


def test_jedi_result_order_is_deterministic(shop, monkeypatch):
    """Jedi's own order for multi-target goto / references varies between runs (seen on numpy-12123);
    crfix must not pass that through to the prompt or to the MAX_LOCATIONS cut."""
    import jedi

    normal = JediIndex(shop).context_for("shop/models.py", 16)
    for attr in ("goto", "get_references"):
        real = getattr(jedi.Script, attr)
        monkeypatch.setattr(jedi.Script, attr, lambda self, *a, _real=real, **kw: list(reversed(_real(self, *a, **kw))))
    assert JediIndex(shop).context_for("shop/models.py", 16) == normal
