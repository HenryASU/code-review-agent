# crfix

Resolves inline code-review comments by fixing what the reviewer meant, grounded in a repo map (SCIP/Jedi) and past PR review threads. See README.md for the pipeline.

## Commands
- Env: `.venv/` (Homebrew Python 3.14). System `python3`/`git` are blocked until the Xcode license is accepted — use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/crfix`.
- Tests (offline, no API key): `.venv/bin/pytest -q`
- Grounding demo (offline): `cd eval/fixtures && ../../.venv/bin/crfix context --repo shop --file shop/models.py --line 16 --comment "..."`
- Live eval (needs ANTHROPIC_API_KEY or `ant auth login`; costs money): `.venv/bin/crfix eval --variants full,baseline`

## Conventions
- Model defaults live in `crfix/llm.py` (`claude-opus-5`, adaptive thinking, `fallbacks: "default"`). Don't add `budget_tokens`, `temperature`, or assistant prefill — rejected on this model.
- Every pipeline stage must stay switchable in `pipeline.Config` so ablations in `evaluate.VARIANTS` keep working.
- Deterministic checks (`checks.py`) run inside the agent loop; a failing check is returned to the model as a tool error, not raised.
- Eval fixtures are tiny stand-in repos (no Django/SymPy dependency). Line numbers in `eval/cases.json` and tests are load-bearing — update both if you edit a fixture.
