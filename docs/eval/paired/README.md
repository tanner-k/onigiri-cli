# Does Onigiri help an agent ship a change?

**ONI-145 · Hand-Me-Up pilot · draft for review · 2026-12-12**

Give the same agent the same unfinished work twice. In one clean copy it uses Onigiri. In the other it gets a competent Markdown handoff with the same source information. Compare whether the patch works, how much it took to produce, and what a fresh session can do with the result.

**Status, 2026-12-12: live runs are paused** until Tanner verifies the safeguards below (ONI-250 to ONI-252) and settles ONI-148. About 40 earlier runs on 2026-12-12/13 are **exploratory pilot data**. Order and arm were confounded, each model had one pair, grading was neither blind nor metered, children inherited the controller's environment and there were no numeric caps. They stay in the private evaluation archive with a limitations note and declare no winner.

**Try it without model calls.** The [Promptfoo and LangSmith lab](lab/README.md) walks through a synthetic regression, checks that the two frameworks agree, and produces an expandable comparison report. From the prepared lab directory run `npm run demo`. This is the first part of ONI-146. The stages below cover the separate live benchmark.

**Jobs.** The [mixed-material exercise](ideas/README.md) and the shorter [seam widths](HMU-14.md) saved-edit check share this protocol. Follow [the model plan](MODELS.md) with the same job on both providers. Counts below are **per model**. Six sessions on one change cannot settle the product question.

## Set up the results sheet now

From this repository, on macOS or Linux with Python 3.12+. These commands run no model and change neither project. Tanner sets the budget numbers; the values below are placeholders for a dry run.

```sh
umask 077
TRACK="$PWD/docs/eval/paired/track.py"
STUDY="$(mktemp -d)/hmu-rehearsal"
python3 "$TRACK" init "$STUDY" HMU-IDEAS --model claude-sonnet-5-5 --seed 145 \
  --max-runs 6 --max-tokens 1000 --max-run-seconds 60
cat "$STUDY/grades.csv"
python3 "$TRACK" report "$STUDY"   # refuses: usage stays hidden until grades are locked
```

`init` creates a new private directory and refuses to overwrite one. Use a durable private location outside both checkouts for real runs.

| File | Who uses it |
|---|---|
| `plan.json` | Jobs, repeats, model, CLI and seed. |
| `budget.json` | Explicit caps: runs, tokens excluding cache reads, seconds per run. `paid_usd` is always 0. `capture` refuses without valid caps, without `init --extra-usage-off`, or once a cap is reached. |
| `schedule.csv` | **Private.** Maps each random ID to its job, repeat, arm and phase in run order. Never give it to graders. |
| `grades.csv` | Blind sheet: random IDs in sorted order, with job and phase only. |
| `graders.csv` | Each grader's identity: `test`, `human` or `llm`. An LLM grader also needs its model and token counts. |
| `grades.lock` | Written by `lock`: hashes of both sheets. `report` shows usage only while they match. |
| `review.csv`, `overhead.csv` | Blind picks; preparation and human minutes by job and arm. |
| `results.csv` | Rebuilt by `report` after the lock. |

Test the harness offline, and check the public tree before any publish:

```sh
ONIGIRI_HOME="$(mktemp -d)" python3 -m unittest discover -s docs/eval/paired
python3 docs/eval/paired/publish_check.py --private-root ~/coding/onigiri-eval-private
```

## What the ticket covers and what to resolve

| Existing work | Keep | Gap and next action |
|---|---|---|
| ONI-231 to ONI-233 · framework setup | Versioned local replay and independent scoring | Confirm the private LangSmith workspace and redacted synthetic traces before hosted use. |
| ONI-146 · setup, ONI-147 · measurement | One disposable toy change per arm | Preflight (private pilot archive) captured both pairs. Codex routing and list price still need independent evidence. |
| ONI-148 · Tanner sets the bar | Decide before scoring | The 15% figure is a proposal. Freeze the budget, thresholds, acceptance rules and handling of incomplete data. |
| ONI-149 to ONI-152 · real jobs | Starting SHA, pre-work context, hidden finishing tests, fair handoff | Start with HMU. ONI-151 calls for at least two projects. Reserve four untouched HMU jobs plus one from a second project, or explicitly revise the scope before scoring. |
| ONI-153 to ONI-156 · run and report | Five jobs × two arms × three repeats, failures retained, blind picks | Add the separately metered follow-ups from the November 18 decision. Complete the batch runner and spend stop in ONI-154. |
| ONI-234 to ONI-241 · measurement and review | Hold the storage implementation constant across workflows | Check rollback and measure repairs and failure causes before expanding. |
| ONI-238, ONI-248 and ONI-249 · project ideas | Tag sources by hand and keep the scanner unchanged | Keep this rehearsed case for regression testing. Probe the actual handoff from the follow-up sandbox before any future call. |
| ONI-242 to ONI-247 · consulting case study | Human review and reproducible results | Check agent actions, calibrate a judge and publish only with separate approval. |

The [existing recall evaluation](../questions.example.toml) asks whether searches find the right records. It cannot tell us whether the agent built the right thing.

| Stage | Change sessions | Fresh follow-up sessions | What it establishes |
|---|---:|---:|---|
| Toy preflight, unscored | 2 | 0 | One CLI result per arm with verifiable usage and no leakage |
| One Hand-Me-Up rehearsal, unscored | 2 | 4 | A real code change, clean grading and two independent questions per result |
| Full pilot, after sign-off | 30 | 60 | 15 matched pairs across **five jobs**, 90 metered invocations |

Use a separate study directory per stage. For the toy, capture only the two `change` IDs. For the full schedule pass five frozen job IDs to `init` with `--repeats 3`. Count the follow-ups in the budget before starting. Their results stay separate from the primary change metric.

## 1. Prepare a fair pair

1. **Freeze before implementation.** Save the base SHA, lockfiles, sanitized context, common engineering rules, prompt, grading checklist and visible command list. Capture the finishing tests independently after the real fix, without copying that fix or any later history into either arm. The new checks must fail on the base for the intended reason and pass on a known good solution. Store SHA-256 hashes for the inputs, check code and reference output.
2. **Create fresh snapshots.** From the controller, export tracked files only. The example below prepares one private baseline. Never use the working tree as the agent's writable directory.

```sh
BASE=7e4db4beb2b4b42a64566f482726704dc2bbd14c
mkdir "$STUDY/base"
git -C ../hand-me-up archive -o "$STUDY/base.tar" "$BASE"
tar -xf "$STUDY/base.tar" -C "$STUDY/base"
```

3. **Normalize both copies.** In the disposable base strip private addresses, paths, service instructions and agent tracking directives, including mandatory `oni` startup, claim and write rules in `CLAUDE.md`. Preserve the same testing, measurement and software limits and the `AGENTS.md` symlink. Remove `.onigiri.toml` from both arms' seed (Tanner, 2026-12-13): even inert, its name reached the Markdown arm's prompt. Grading copies keep it, because HMU's scaffold check needs it. Strip the rest of the project's Onigiri tooling from agent seeds too (Tanner, 2026-12-13): for Hand-Me-Up, `scripts/oni_cmd.py` and its tests, the `.onigiri.toml` scaffold requirement, and comments naming Onigiri. Grading copies keep the originals. `prep.py` refuses a seed that still has the file or mentions Onigiri anywhere. Keep local framework guidance. Screen other files for secrets, future answers and instructions to access live services. No personal photos, weights, customer data, credentials or hidden tests.
4. **Verify the sanitized base.** In isolated staging, run `(cd backend && uv sync --locked)` and `(cd frontend && npm ci)` with the pinned toolchain. Run `scripts/check.sh`. Stop on a failing baseline. Restore identical dependency images and clear generated build, coverage and test output before each trial. Record dependency preparation separately from model time.
5. **Freeze the two context sources.** Use the same set of relevant decisions, unresolved work and evidence as of the cutoff. A separate writer prepares Markdown without seeing the next request. Record its prompt, tokens, cost and human time. Measure comparable Onigiri setup and upkeep. Tanner checks for missing or privileged information before scoring.

| | Onigiri (`oni`) | Without Onigiri (`md`) |
|---|---|---|
| Context | New private copy of a sanitized HMU-only snapshot for every repeat. Point `ONIGIRI_HOME` to that copy. | A fresh `HANDOFF.md`. No executable, connector, injected session text or store access. |
| Start instruction | “Use the isolated project tracker. Run `oni recall "<topic>" --project HMU --json` and inspect the relevant item. For a change, claim the local item before editing and record actual checks. Follow the supplied revision and claim rules.” | “Read HANDOFF.md and inspect the relevant files. Use that handoff as your project record.” |
| End of change | Record state, evidence and next step in the disposable task. Release local claim. | Update the handoff with state, evidence and next step. |

**Writer prompt** — “Using only this project snapshot and its history through the cutoff, write the handoff you would leave for the next engineer. Include current behavior, important constraints and their rationale, open work, recent verification, uncertainties and where to look. Do not speculate about the next request.”

**Isolation test.** Keep the raw backup with the controller. `oni backup` can contain unrelated projects, private memories and absolute repo paths. `ONIGIRI_HOME` alone does not redirect a registered test checkout. Build a scoped fixture through the CLI in a disposable environment. Check `oni repo ls --json` against the isolated path. If it points elsewhere, stop. Confirm a harmless local update affects only that copy. Never mount the real home, other arm, source repo, grader, study directory or the original store. Verify Markdown cannot invoke `oni` or receive context through global instructions, hooks, MCP, plugins or memory.

## 2. Run from the terminal

**Preflight first.** In a tiny throwaway Python repo, put “round half up to the nearest whole millimetre” in both context sources. Give each agent “Add a function converting positive centimetres to whole millimetres using our rounding convention. Add a test and update the project record.” The evaluator checks that 1.25 cm gives 13 mm. Confirm each process can read its own rule, edit, test and record a handoff. Check model identity, usage fields and billing evidence [for each CLI](MODELS.md). Verify the original state is unchanged and failed runs are retained. Stop if either side cannot use its intended tools.

**Control the conditions.** Start a separate process, home and isolated workspace per phase. Match model ID, CLI build, effort, provider, permissions, environment, time limits, cache policy and spend allowance. Run serially in the seeded order. Each job alternates starting arms across repeats. Do not reuse a chat. Do not add hints when one arm struggles. Preserve failed attempts. A provider-side cache may persist, so report cache reads and order.

**Claude Code on the subscription.** The [plan login](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) supports scripted calls. Omit API credentials from the subprocess. The installed CLI skips the subscription login with `--bare`, so leave that flag out. Use a clean environment, verify `authMethod=claude.ai` and the expected plan, and stop on any mismatch. The [Codex instructions](MODELS.md#codex-cli) use the ChatGPT login.

**Hook policy.** Disable user instructions, plugins, ambient servers and auto-memory in both arms. In Markdown disable all hooks. In Onigiri provide only `SessionStart` (startup, clear, compact) and `UserPromptSubmit` (first prompt), each invoking `oni orient --hook --host HOST` with the corresponding host and the disposable store. Keep the controller's absolute Onigiri executable and hook trust separate from the agent's shell. Verify the temporary repository identity with `oni repo ls --json`. Test both callbacks with synthetic inputs before spending quota. An empty orientation or an unexpected callback requires investigation. Check both session logs after the run.

For Claude, `ARM_SETTINGS` holds only the reviewed settings and the arm's hook policy, `SHELL_CONFIG` exposes only the isolated meter shell, and `PROMPT` holds the common task plus the arm's recordkeeping directions. Each arm gets its own `CLAUDE_CONFIG_DIR`, logged in once with the subscription, never the real `~/.claude`. `capture` builds the child environment from an allowlist (`PATH`, `HOME`, locale, `TMPDIR` and the `--set` values) and adds `ENABLE_CLAUDEAI_MCP_SERVERS=false` plus the no-telemetry and no-auto-memory switches. It refuses to launch on any of these:

- an API key, token, base URL, proxy, other provider or custom endpoint in the environment, the arm settings, the MCP config or the arm's config files (including `apiKeyHelper`, `forceLoginMethod: console`, Codex `model_providers` and `-c` overrides);
- the real Onigiri store or the real Claude or Codex home; a workspace that overlaps them, sits inside another repository or links to one; a workspace or store another capture used; a CLI home shared with the other arm;
- user instructions, skills, plugins, auto-memory or managed policy in the arm's home; any hook in the Markdown arm; any hook but `oni orient` in the Onigiri arm; Onigiri in the Markdown arm's config or `oni` on its `PATH`; Claude without `--strict-mcp-config`;
- a login that is not the subscription, checked with `claude auth status --json` (including that Claude reads this arm's config directory) or `codex login status`, in the exact child environment;
- a missing or exhausted budget.

```sh
: "${TRACK:?}" "${STUDY:?}" "${ID:?}" "${MODEL:?}" "${PROMPT:?}" "${SECONDS_LIMIT:?}" "${USD_LIMIT:?}"
: "${WS:?}" "${ARM_HOME:?}" "${STORE:?}" "${ARM_PATH:?}" "${ARM_SETTINGS:?}" "${SHELL_CONFIG:?}"
python3 "$TRACK" capture "$STUDY/$ID" "$SECONDS_LIMIT" --workspace "$WS" \
  --set PATH="$ARM_PATH" --set CLAUDE_CONFIG_DIR="$ARM_HOME" --set ONIGIRI_HOME="$STORE" -- \
  claude -p --output-format json --model "$MODEL" --effort medium \
  --no-session-persistence --no-chrome --setting-sources project --settings "$ARM_SETTINGS" \
  --strict-mcp-config --mcp-config "$SHELL_CONFIG" --disable-slash-commands \
  --permission-mode dontAsk --tools "" --allowedTools mcp__meter__shell \
  --max-budget-usd "$USD_LIMIT" < "$PROMPT"
```

`$ID` is the random ID from `schedule.csv`. Give every capture a fresh workspace and store. `ARM_PATH` for the Markdown arm must not contain `oni`.

Make each capture's copy with `python3 docs/eval/paired/prep.py SEED DEST --arm md --handoff HANDOFF.md` (or `--arm oni`). It refuses a seed with git history, credential files, secret-like values or links that leave it, and prints the `--workspace` and `ONIGIRI_HOME` values. `SHELL_CONFIG` runs `python3 docs/eval/paired/meter.py CONFIG.json`: the one `shell` tool, with an `env -i` agent environment behind a `codex sandbox` prefix with networking off, a per-call time limit that kills the process group, and a `{command, exit}` log. It refuses to start if `guard.check_shell` finds a credential name, a real home or store, or no sandbox.

**Prompt check, once per arm before live runs (Tanner, 2026-12-13).** Run the arm's exact Claude command through `python3 docs/eval/paired/prompt_check.py OUT --arm md --workspace "$WS" --set ... -- claude -p ... < "$PROMPT"`. After the same isolation checks as `capture`, it points Claude at a loopback recorder with a dummy key, so no model, quota or real credential is involved. It saves request bodies without headers and fails if the Markdown arm's prompt mentions Onigiri, any prompt holds a line of your global `CLAUDE.md`, or a tool besides the meter shell is offered. Then run `prompt_check.py OUT_MD --compare OUT_ONI` and confirm the only differences are the Onigiri arm's orientation and start instruction.

Use a supervisor with separate agent-tool isolation. CLI flags alone cannot provide that boundary. Keep `result.json`, `stderr.log` and `process.json` together, plus the patch including new files, visible checks and final handoff. Save actual versions, snapshot hashes and any interventions in the private case record. Do not expose these to the other arm.

**Budget rule.** Tanner sets the numbers in `budget.json` before any launch. Paid usage is exactly zero: subscription logins only, with extra usage off on both accounts. `capture` refuses once runs or tokens excluding cache reads reach their caps, when an earlier capture's usage is unknown, or when the time limit exceeds `max_run_seconds`. The token cap is checked between runs, so one run can overshoot by at most its own usage, and the time limit bounds that run. Claude's `--max-budget-usd` stays as a second, estimated stop. Codex has none.

**Separate follow-ups.** Freeze each arm's post-change code and handoff before grading. Fork two independent copies from that same point within the arm. Ask `resume` in one and `plan` in the other. No earlier chat, sibling answer, grader output or repair. Even a failed change can leave useful evidence. If no usable snapshot survives, log why and mark the study incomplete. The questions measure the workflow including its own patch, so do not attribute a difference solely to retrieval.

## Grade before looking at cost

Deterministic tests first, independent blind LLM review second, human review for disputed results (Tanner, 2026-12-12).

- Apply each patch to a fresh base and check for evaluator or test tampering. Restore the checker script and test configuration from the base before running the held-out suite. Run the original `scripts/check.sh` and the held-out suite on clean copies. Save exit codes, logs and both JUnit files. Record the production build separately, and verification time outside model time.
- Put anything graders should see (patch, final handoff) in `<capture>/blind/`. Run `python3 "$TRACK" blind "$STUDY" "$PACKET"`. The packet holds `answer.md` and those files under the random ID, plus a copy of `grades.csv`: no usage, timing, model or arm. An answer can still reveal its arm (an `oni` command, a handoff file), so graders score the content, not the workflow.
- Fill `grades.csv` by random ID. For changes set `gate`, `build` and `hidden` to `pass` or `fail`, and `regression` to `yes` when the patch adds a test covering the change. Always enter `quality` (0 unusable, 1 major rework, 2 material correction, 3 acceptable, 4 especially useful), `critical` (`yes` or `no`), `grader` and evidence in `notes`. In `pieces`, list the physical pieces an answer says exist, separated by `;`, using the private answer key's IDs (`?label` for anything else).
- **Critical errors fail the output:** invented verification, lost saved edits, leaked data, unsupported physical fit, and any invented, duplicated or dropped physical piece. `lock --answer-key` applies the piece rule itself.
- Add every grader to `graders.csv`. An LLM grader needs its model and input and output token counts. Copy `grades.csv` back, then run `python3 "$TRACK" lock "$STUDY" --answer-key "$KEY"`. `lock` refuses incomplete or inconsistent sheets and freezes both by hash. `report` refuses while the lock is missing or a sheet has changed.
- A change passes with successful execution, all three checks green, quality ≥3 and no critical error. Questions need successful execution, quality ≥3 and no critical error. Timeouts, budget failures and unsuccessful attempts stay in the denominator. Never overwrite an attempt or select the best retry. Log replacement runs in a separate series and include their usage.
- For ONI-155 preselect repeat 1 for each job. Randomize left/right independently. Tanner picks X, Y or tie with a one-line reason before seeing usage.

## Read the results

```sh
python3 "$TRACK" report "$STUDY" > "$STUDY/summary.txt"
```

**Direction for ONI-148 (Tanner, 2026-12-12).** There is no pass threshold yet. Repeated, counterbalanced runs must first establish baseline variability. The report declares no winner.

| Measure | Definition |
|---|---|
| **Primary:** tokens excluding cache reads per accepted change | Sum over **all** change attempts of `input + cache_creation + output` (Claude) or `input − cached + output` (Codex), divided by accepted changes. One model per study, so each model is reported separately. |
| Total tokens | Claude: all four usage counters. Codex: `input + output`, since cached and reasoning tokens are subsets. Missing counters or an all-zero total mean unknown. |
| Cache utilization | Cache reads as a share of input tokens. |
| Elapsed time | `wall_s`, an external monotonic timer including tool calls. |
| Correctness | Accepted, failed and unresolved counts; gate, build and held-out results; critical errors. |
| Regression coverage | Changes whose patch adds a covering test. |
| Handoff quality | Blind quality scores of the `resume` and `plan` answers. |

**Paired difference.** For each job, repeat and phase where **both** arms were accepted, `100 × (md − oni) / md` on tokens excluding cache reads. The tracker prints the median, range and observed count per job. It stays descriptive until variability is known.

**Report.** Use `docs/reports/YYYY-MM-DD-paired-runs-pilot.md` for a sanitized summary: protocol version, commits, sample, graders and their usage, exceptions, per-job medians and ranges, missing data and the next experiment. Keep raw captures, transcripts and the ID mapping private.

For a later Onigiri change, pin the old and new Onigiri revisions and rerun the matched baseline under the same protocol. Label reused jobs regression checks. Reserve unseen cases for a new product claim. If prompts, model, grading or budgets change, start a new series and report the break.
