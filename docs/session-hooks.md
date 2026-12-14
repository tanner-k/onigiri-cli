# Local session hooks

Onigiri can supply project context to Claude Code and Codex through their native
local command hooks. No daemon or running desktop app is needed. These hooks
apply to local desktop/CLI sessions, including worktrees; local settings and the
SQLite store do not transfer to cloud sessions.

`SessionStart` on `startup`, `clear`, or `compact` supplies an overview of at most
2,000 characters, naming work in progress and the next item. Its last line tells
the agent to read a named item with `oni show KEY`, find others with `oni recall`,
and claim or add the item before changing code. Resume and fork inherit context.
`UserPromptSubmit` uses JSON stdin to recall the first prompt's topic once per
session, with at most eight matches and 6,000 characters; later prompts are quiet. Prompt text is never
interpolated into a shell command. Both hosts receive JSON through
`hookSpecificOutput.additionalContext`, with the matching `hookEventName`.

Automatic selection uses existing tracked repository identities in SQLite,
including shared worktree identity, for at most three active projects. Advisory
`.onigiri.toml` project keys do not select projects. Untracked directories are
quiet. Manual mappings, including non-git work, remain usable through
`oni recall "<topic>" --project KEY --json`.

For repositories without an `origin` remote, register the checkout or worktree
root. A registration pointing only to a subdirectory needs explicit
`--project KEY` recall; the hook does not infer nested-repository mappings.

Missing executables, unavailable or locked stores, and malformed input fail
quietly. Hooks have a two-second host timeout and store access uses a short
lock timeout. Hook logging is best effort: `trigger` records `session-start` or
`first-prompt` separately from actor attribution.

## Install on this machine

1. Update the installed Onigiri CLI to a version with `oni orient --hook --host`
   support before enabling hooks. Back up existing configuration and instruction
   files before editing them.
   Update the desktop app and installed CLI together when the store schema changes.
   Hooks call the configured absolute CLI path; the app's bundled CLI on `PATH`
   cannot replace it. An older CLI may quietly omit context for a newer store.
2. Replace **both** occurrences of `/Users/you/.local/bin/oni` in each handler
   with the absolute path of your installed executable. Keep shell quoting;
   the `[ ! -x '…' ] || '…' … || true` wrapper makes a missing executable
   successful and prevents an older or downgraded CLI's exit code 2 from blocking
   `UserPromptSubmit`.
3. Merge the arrays from [Claude's template](../examples/hooks/claude.json) into
   `~/.claude/settings.json`, and [Codex's template](../examples/hooks/codex.json)
   into `~/.codex/hooks.json`. Preserve existing keys and hook handlers; do not
   replace either file wholesale. Each template contains only the two events.
4. Append the section in [agent-context.md](agent-context.md) to both
   `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`, preserving existing instructions.
   That file is the maintained source: propagate future changes to both copies.
5. Inspect the exact commands in each host's native hook UI. For Codex, use
   `/hooks` in the CLI, the composer’s **Review hooks**, or
   **Settings → Coding → Hooks** in the desktop app. In settings, select the
   **Local** host, then **From Config → User config**, and click **Trust** beside
   each Onigiri entry. The composer banner is not required. Follow normal trust
   review; never fabricate or copy trust hashes. Changed hook
   commands or executable behavior may require review again.

The templates label the handlers **Onigiri — Session context** and
**Onigiri — First-prompt recall** through `statusMessage`. Codex uses this field
as the settings-row label; Claude Code shows it while the handler runs. Codex
includes this metadata in its trusted definition, so adding or changing a label
requires trusting that hook again through the normal UI.

See the official [Codex hooks documentation](https://learn.chatgpt.com/docs/hooks)
and [Claude Code hooks documentation](https://code.claude.com/docs/en/hooks)
for host settings and review behavior.

## Smoke checks

After replacing the executable path, feed hook JSON directly to check adapter
output (substitute a tracked checkout path and use a fresh session ID per run):

```sh
printf '%s\n' '{"hook_event_name":"SessionStart","session_id":"oni-smoke-1","cwd":"/path/to/tracked/repo","source":"startup"}' |
  '/Users/you/.local/bin/oni' orient --hook --host codex
printf '%s\n' '{"hook_event_name":"UserPromptSubmit","session_id":"oni-smoke-1","cwd":"/path/to/tracked/repo","prompt":"session orientation hooks"}' |
  '/Users/you/.local/bin/oni' orient --hook --host codex
```

Repeat the second command: it should emit nothing. Use `--host claude` with a
fresh session ID to check Claude output. Matching data should appear as JSON
`hookSpecificOutput.additionalContext`; an untracked repo or no topic matches
may correctly produce nothing.

Direct piping checks the adapter, not host integration. After native trust
review, open a fresh local chat in a tracked repository and inspect hook activity
and model-visible Onigiri context. Check the first prompt, quiet later prompts,
and refreshed context after clear/reset and compaction. These templates alone
are not evidence that installation or live host verification has succeeded.

## Uninstall

Remove only the exact Onigiri handlers from the two configuration files and the
`## Onigiri project context` section copied into each global instruction file.
Retain all other hooks and instructions. The SQLite store remains untouched.
