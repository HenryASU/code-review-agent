# Handoff: running crfix on c-CRAB with a Claude subscription

This is for running the full Track B experiment on another machine and account (a Claude Max plan). Track B means crfix resolves the published Claude Code reviews on the 184 c-CRAB pull requests, and the hidden tests score the result against the published stock resolver. No Anthropic API key is needed. crfix drives Claude Code headless (`claude -p`) on the logged-in subscription.

Everything is on branch `subscription-backend`. Read "What the numbers mean" before reporting any result.

## 1. Prerequisites

| Need | Check | Notes |
|---|---|---|
| macOS or Linux, about 40 GB free disk | `df -h ~` | One image at a time is kept; each is 0.4–7 GB |
| Docker running | `docker info` | Images are linux/amd64. On Apple Silicon they run under emulation, which is slower but works |
| Python 3.10+ | `python3 --version` | |
| Claude Code, logged in **as the account that will pay** | `claude --version`, then `claude` → `/login` | Tested with 2.1.280; the backend needs `-p`, `--json-schema`, `--mcp-config` and `--tools ""`. Log in on that machine. Do not copy credential files between machines |
| GitHub CLI, logged in | `gh auth status` | Used for the review-history harvest (GitHub API). Any GitHub account works |
| git | `git --version` | |

## 2. Setup (once)

```bash
git clone https://github.com/HenryASU/code-review-agent.git
cd code-review-agent
git checkout subscription-backend
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q                      # expect all passed (91 at handoff), offline, no API key

# c-CRAB harness + data, outside this repo
git clone https://github.com/c-CRAB-Benchmark/dataset ~/ccrab
validation/prepare_data.sh ~/ccrab ~/ccrab-data      # prints "ok: 397 instances with tests"
```

If `import crfix` fails outside the repo root (`ModuleNotFoundError: crfix`), the venv's `.pth` file has the macOS `hidden` flag, and Python 3.14 skips hidden `.pth` files. This happens in iCloud-synced folders. The scripts below already set `PYTHONPATH`. For manual commands, prefix them with `PYTHONPATH=$PWD`.

## 3. Smoke test (about 15 minutes; do this first)

This runs two small instances end to end: pull image, crfix on the subscription, hidden tests.

```bash
export GITHUB_TOKEN=$(gh auth token)
for I in python-telegram-bot__python-telegram-bot-3514@d5c0a5c PrefectHQ__prefect-18444@1ffae47; do
  PYTHONPATH=$PWD .venv/bin/python validation/run_trackb.py --data ~/ccrab-data \
    --stage4 ~/ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl --work ~/ccrab-work \
    --backend claude-code --model claude-sonnet-4-6 --max-turns 20 --tag smoke "$I"
done
```

Expected: each prints `[trackb] <id>: x/y, validated a/b (published stock ...)` with no `ERROR`. Reference results from the handoff machine are in the table below. crfix's scores can differ run to run, but the harness must not error.

| Instance | crfix (all) | crfix (validated) | stock (published) |
|---|---|---|---|
| python-telegram-bot-3514 | 1/1 | 1/1 | 1/1 |
| prefect-18444 | 0/2 | 0/1 | 0/2 |

## 4. Full run (184 instances)

```bash
validation/run_all.sh ~/ccrab ~/ccrab-data ~/ccrab-work full
```

- **Time:** about 10–35 minutes per instance (python-telegram-bot-3514 took 34 min under emulation), so roughly 40–80 hours in total.
- **Usage caps:** when the subscription hits its session or weekly cap, crfix waits 15 minutes and retries, giving up after 8 hours. Tune with `CRFIX_LIMIT_WAIT` and `CRFIX_LIMIT_MAX_WAIT` (seconds).
- **Stopping and resuming:** Ctrl-C or `kill` stops it. Running the same command again skips finished instances. An instance cut off mid-run is redone.
- **Running unattended:** use `nohup validation/run_all.sh ... &` or `tmux`. The log is `~/ccrab-work/run_all-full.log`.
- **Disk:** each image is deleted after its instance. Leftovers can be cleared with `docker system prune`.
- **Results:** `validation/results/trackb/claude-sonnet-4-6-claude-code-full/<instance>/result.json`.

### Keeping usage down

Measured on the smoke cases: about $0.55–0.65 per instance at list price (the subscription is not billed per token, but this is what counts against its caps).

- The intent and judge calls run at effort `medium` and without prompt caching. Claude Code writes 1-hour cache entries at 2x the input price, and nothing reads them back for one-shot calls. The fix loop keeps effort `high` and caching, because each turn re-reads the conversation so far.
- To go further, run a sample first: pass instance IDs to `run_trackb.py` instead of `all`.
- `validation/triage_tests.py` defaults to Haiku 4.5 at low effort with 2 parallel jobs. An earlier Opus run at high effort with 4 jobs exhausted a subscription's session cap in minutes.

## 5. Summarize

```bash
.venv/bin/python validation/summarize_full.py --data ~/ccrab-data \
  --stage4 ~/ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl \
  --run claude-sonnet-4-6-claude-code-full
```

This writes `summary.md` and `summary.json` in the run folder. Send back the whole `validation/results/trackb/claude-sonnet-4-6-claude-code-full/` folder, by commit or zip.

## What the numbers mean

- **Two scores per instance.** c-CRAB's released per-instance results count **458** tests across the 184 instances. The paper counts **234**: the tests whose review comment passed its validation stage. With the 234, the published stock resolver scores **75/234 = 32.1%**, which is exactly the paper's Table 5 number for Claude Code. With all 458 it scores 103/458 = 22.5%. **Report the validated (234) score as the headline**, and the 458 only alongside it.
- **The stock baseline is published, not re-run.** It is Claude Code + claude-sonnet-4-6, given all findings in one prompt. crfix uses the same model and resolves findings one at a time.
- **The benchmark favours the stock fixer.** c-CRAB kept only instances its own fixer (the same Claude Code + Sonnet 4.6) could solve from the human comments. A tie is therefore a reasonable outcome for crfix. Say this when comparing.
- **Some tests check things the review never asked for,** or exact source text. The triage in `validation/results/triage/all.jsonl` (partial) labels each test; see `validation/triage_tests.py`.
- **A zero is not always crfix's fault.** If Claude Code's review never mentions the human reviewer's issue, no fixer can pass that test (example: prefect-18444, where the test wants an import moved and the review never mentions it).

## What crfix is given per finding

All of this is switchable for ablations (`--no-repo-map`, `--no-pr-context`, `--history-prs 0`):

- The repository at the reviewed commit, with tools to read files, search, and find definitions and references.
- A Jedi repo map of the symbols on the commented lines (Python files only).
- The PR title, description, changed files, the PR diff for the commented file, and the diff hunk the comment sits on.
- Review threads from up to 30 of the project's PRs **merged before this PR was opened**, so its own resolution cannot leak. Harvested from GitHub and cached in `~/ccrab-work/history/`.

Earlier Track B results (`claude-sonnet-4-6`, `-v2`) ran **without** review history and PR context. Do not compare them directly with this run.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `claude (Claude Code) not on PATH` | Install Claude Code and log in |
| Results full of `UsageLimitError` | The cap lasted longer than `CRFIX_LIMIT_MAX_WAIT`. Delete those instances' `result.json` and rerun |
| `history: GITHUB_TOKEN not set` | Run `gh auth login`. `run_all.sh` picks the token up automatically |
| `pull failed` | Network or registry issue. No `result.json` is written, so rerunning retries it. Two instances (`PostHog__posthog-7569`, `skypilot-org__skypilot-3017`) have no public image |
| Very slow first instance of a repo | `pip install -e .` rebuilds C extensions (pandas: about 10 minutes). This is expected |
| In zsh, a variable holding several flags passed as one argument | zsh does not word-split `$VAR`. Use an array or write the flags out |

## Not covered by this handoff

- **The 155 instances c-CRAB dropped.** They have no published images. `validation/run_hard.py` builds them locally with c-CRAB's builder. That builder's bundled `uv` and `claude` binaries are Git LFS pointers and must be replaced first. Most of their tests look unfair (triage so far: about 26% aligned), so run them only on the subset the triage marks aligned.
- **CodeRabbit (Track A).** This needs a CodeRabbit account to review the c-CRAB PRs. Martian's benchmark (github.com/withmartian/code-review-benchmark) publishes CodeRabbit reviews, but for 50 different PRs. None overlap with c-CRAB, and it has no tests.
