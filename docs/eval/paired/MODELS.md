# Comparing Onigiri across models

ONI-145 · 2026-12-12 · Subscription logins only · First preflight (private pilot archive)

**Each model is its own control.** Give Sonnet a Markdown handoff, then compare it with Sonnet using Onigiri. Repeat for each model, varying which side goes first. Keep the model, CLI version, reasoning effort, account type, limits and starting files fixed inside each pair. The effect of Onigiri is the difference within that pair. Compare the direction and size of that effect across models. Pooling raw tokens or ranking providers would also measure differences in tokenizers and CLI behavior.

## Start with two models, then check two more

| Wave | Claude Code | OpenAI Codex CLI | Additional invocations |
|---|---|---|---:|
| Measurement check | Sonnet 5.5 | GPT-6.2 Sol | 4 tiny runs, one per arm per model |
| [Mixed-material rehearsal](ideas/README.md) | Sonnet 5.5 | GPT-6.2 Sol | 12 runs, four changes and eight follow-ups |
| Advanced rehearsal (private pilot archive) | Opus 5.5 | GPT-6.2 Astra | 4 changes and 8 follow-ups completed. One separate GPT-6.3 launch was rejected before inference. |
| Updated Codex CLI (private pilot archive) | — | GPT-6.3 Astra | 2 changes and 4 fresh follow-ups completed on CLI 0.177.4. |

These are proposed [Anthropic](https://platform.claude.com/docs/en/models/overview) and [OpenAI](https://developers.openai.com/codex/models/) models. Verify each exact ID in the intended account before use. Disable fallback. Predeclare replacements if unavailable. Medium effort is a starting setting where supported. Treat each CLI's effort scale separately.

**Stop after the four tiny runs** if isolation, attribution, quota visibility or grading fails. Check again after the first two HMU coding pairs. Finish both sides of a planned comparison before interpreting results. Add models based on available budget and coverage, never on which results look favorable. If skipping questions, report that phase as unrun. No automatic retries or paid judge calls.

The original five-job pilot is 90 invocations per model with both follow-ups. Before scoring, name the primary model and the replication model. Start with one full pilot. Replicate on the other provider only within a separate cap. All four full pilots would take 360 invocations. The rehearsal evaluates the setup and stays out of the scored sample.

## How the frameworks fit

Keep the actual [build, hidden tests, blind review and task-specific rubric](README.md#grade-before-looking-at-cost). The tracker handles raw CLI usage and pairing. The [local lab](lab/README.md) installs Promptfoo and LangSmith separately from Onigiri.

- **Promptfoo** runs the two local replay providers and checks their outputs. Use [serial execution](https://www.promptfoo.dev/docs/usage/command-line/) and [disable result caching](https://www.promptfoo.dev/docs/configuration/caching/) so every repeat actually runs. For live work the runner owns repeats, isolation and budget enforcement.
- **LangSmith** replays those outputs through the Python SDK on the same examples. Verify that its scores agree with Promptfoo before interpreting any comparison. Keep hosted traces separate from private local records.
- **DeepEval** is worth revisiting for [tracing individual agent steps](https://deepeval.com/docs/getting-started-agents) if we need to explain where context was lost. Its [task completion metric](https://deepeval.com/docs/metrics-task-completion) uses a model judge. Keep the independent build and human judgment authoritative.

## Prepare four independent worksheets

From the Onigiri root. These commands only write local files. Use a private durable directory for real measurements. Seeds reverse the starting arm between the two models in each wave. Set `JOB=HMU-14` to use the shorter [seam exercise](HMU-14.md) in place of the proposed mixed-material rehearsal. Choose before seeing results.

```sh
umask 077
ROOT="$(mktemp -d)"
TRACK="$PWD/docs/eval/paired/track.py"
JOB=HMU-IDEAS
python3 "$TRACK" init "$ROOT/sonnet" "$JOB" --cli claude --model claude-sonnet-5-5 --seed 145 \
  --max-runs "$RUNS" --max-tokens "$TOKENS" --max-run-seconds "$SECONDS_LIMIT"
python3 "$TRACK" init "$ROOT/sol" "$JOB" --cli codex --model gpt-6.2-sol --seed 146 \
  --max-runs "$RUNS" --max-tokens "$TOKENS" --max-run-seconds "$SECONDS_LIMIT"
python3 "$TRACK" init "$ROOT/opus" "$JOB" --cli claude --model claude-opus-5-5 --seed 147 \
  --max-runs "$RUNS" --max-tokens "$TOKENS" --max-run-seconds "$SECONDS_LIMIT"
python3 "$TRACK" init "$ROOT/astra" "$JOB" --cli codex --model gpt-6.2-astra --seed 148 \
  --max-runs "$RUNS" --max-tokens "$TOKENS" --max-run-seconds "$SECONDS_LIMIT"
printf 'Worksheets in %s\n' "$ROOT"
```

## Codex CLI

Use the same [isolated operator setup](README.md#2-run-from-the-terminal) as Claude. The following command consumes usage. Run inside the prepared disposable copy. Use a different clean Codex home for each arm. The login must report ChatGPT. Verify with `codex debug prompt-input` that global instructions and the other arm are absent. A first attempt showed that `--ignore-user-config` alone still allowed the global Onigiri instructions. Use `hooks/list` in the Codex app server to verify the enabled commands and their trust state. The private Onigiri store must be writable only in its own arm. For questions mount code read-only and limit tools to inspection. Keep supervisor results inaccessible to the worker.

The controller provides a verified workspace-only permission profile called `meter`, a minimal tool environment, no network access for tools and the correct disposable `ONIGIRI_HOME` for Onigiri. The isolated Codex config holds the reviewed trust records only in that arm. Use the [hook policy](README.md#2-run-from-the-terminal). Fail closed if the profile or the intended hooks are unavailable.

```sh
# capture builds the child environment from an allowlist, refuses API keys, base URLs and
# custom providers, checks the arm's isolation, budget and `codex login status`, then launches.
: "${TRACK:?}" "${STUDY:?}" "${ID:?}" "${MODEL:?}" "${PROMPT:?}" "${SECONDS_LIMIT:?}" "${ARM:?}"
: "${WS:?}" "${ARM_HOME:?}" "${STORE:?}" "${ARM_PATH:?}"
case "$ARM" in
  md) HOOK_FLAG=--disable ;;
  oni) HOOK_FLAG=--enable ;;
  *) exit 1 ;;
esac
python3 "$TRACK" capture "$STUDY/$ID" "$SECONDS_LIMIT" --workspace "$WS" \
  --set PATH="$ARM_PATH" --set CODEX_HOME="$ARM_HOME" --set ONIGIRI_HOME="$STORE" -- \
  codex exec --json --ephemeral --skip-git-repo-check --model "$MODEL" \
  --disable plugins --disable apps --disable shell_snapshot "$HOOK_FLAG" hooks \
  -c 'default_permissions="meter"' -c 'approval_policy="never"' -c 'allow_login_shell=false' \
  -c 'model_reasoning_effort="medium"' -c 'web_search="disabled"' - < "$PROMPT"
```

Keep one fresh user turn per phase. The tracker stores the [JSONL event stream](https://developers.openai.com/codex/noninteractive/) in `result.json`. It records the explicit model flag and any observed model ID separately. Inspect `turn.completed` for input and output tokens. Add those two totals once. [Cached inputs](https://developers.openai.com/api/docs/guides/prompt-caching) and [reasoning outputs](https://developers.openai.com/api/docs/guides/reasoning) are subsets. One Codex user turn can include many tool calls. Never equate that count with Claude's internal turns.

If the actual model is absent, label the result by requested model and verify routing independently before making a model-specific claim. Missing cost remains unknown. Record provider evidence separately before treating ONI-147's cost requirement as met.

## Keep usage conservative

Use [Claude plan authentication](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan) and [ChatGPT sign-in](https://developers.openai.com/codex/auth/). Never fall back to an API key. Check remaining plan usage and stop before overflow. A CLI list-price estimate is distinct from a charge. Keep unknown costs blank.

Set separate caps for included quota and incremental dollars. Keep a time limit per session. Codex's command above has no dollar cap, so `budget.json` caps runs, tokens excluding cache reads and seconds per run, with paid usage fixed at zero. Check quota and spend outside the CLI and stop when the next pair cannot fit. Forecast the next wave using the higher observed usage of the two arms for each phase times the number of planned sessions in that phase, plus setup and headroom. Report token traffic, subscription consumption, estimated cost and actual charges separately.
