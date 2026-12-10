# Local session hooks

Onigiri can supply project context to Claude Code and Codex through their native
local command hooks. No daemon or running desktop app is needed. These hooks
apply to local desktop/CLI sessions, including worktrees; local settings and the
SQLite store do not transfer to cloud sessions.

`SessionStart` on `startup` or `clear` supplies an overview of at most 2,000
characters. Resume and fork inherit context. `UserPromptSubmit` uses JSON stdin
to recall the first eligible prompt's topic, with at most eight matches and
6,000 characters; later prompts are quiet.

When `SessionStart` has source `compact`, Onigiri rebuilds that overview and
retrieves current records using the last successful automatic lookup's bounded query.
The recovered section is labeled **Previous retrieval topic; current records**:
it is context to inspect, not a new instruction or a claim about the current
task. The combined overview and matches fit 6,000 characters. Results come from
the current store; no old rendered packet is replayed. Current/nonlive memory
filtering remains the same as `oni recall`, including its limits: source excerpt
matching does not establish semantic truth.

Compaction also allows one new eligible prompt lookup. `clear` allows a fresh
lookup while forgetting the previous query. Blank and slash-command prompts do
not consume that lookup. Repeated compactions before another prompt retain the
previous query. A lookup with no matches (for example, `continue`) consumes the
new lookup but preserves the previous useful query; a lookup with matches replaces
it. Later prompts neither search nor update the saved query.

Prompt text is never interpolated into a shell command. Both hosts receive JSON
through `hookSpecificOutput.additionalContext`, with the matching `hookEventName`.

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
lock timeout. If private session state cannot be read or locked, compaction
falls back to the overview; manual recall remains available. Hook logging is
best effort: `trigger` records `session-start` (including compaction) or
`first-prompt` separately from actor attribution. Recovery logs the prior query
when available. Hooks read project state, but best-effort usage logging writes
telemetry and may initialize its existing telemetry column; they are not a
strictly read-only process.

## Private recovery state

Session markers retain only the at-most-16 search terms from the first 2,000
characters used for the last lookup with matches, a claimed flag and a hash of the store,
resolved checkout and selected project identities. They do not contain a full
raw prompt, transcript, decision body or result packet. Query terms may still be
sensitive; the files are mode 0600 in owned mode-0700 folders under the system
temporary directory (`onigiri-orient-<uid>/<host>`), and are not encrypted.
Hosts and sessions have separate hashed names; another checkout cannot recover
the saved topic. Subdirectories of the same checkout share its scope.

State reads are capped at 16 KiB. Claims and resets use a bounded local file
lock on the same inode, so clearing a claim cannot unlink a newer one. An eligible
lookup holds that lock through saving its query, so a later clear cannot be
overwritten by that lookup. Invalid
or interrupted state loses only the cached query; compaction/reset can rearm
it. Symlinks and nonprivate state files are refused. Clear/reset removes the
cached query, and the marker directory can be removed when no affected sessions
are running. There is no promised automatic retention period; the OS may clear
its temporary directory independently.

## Compaction delivery depends on the host

The integration reuses the existing compact `SessionStart` event. No additional
`PreCompact` or `PostCompact` handler is required, and the hook never asks an
agent to approve a decision or mark work done automatically.

Current [Codex documentation](https://learn.chatgpt.com/docs/hooks#sessionstart)
and [Claude Code documentation](https://code.claude.com/docs/en/hooks#sessionstart)
describe compact startup events. The installed clients inspected for this
change were Codex CLI **0.134.0** and Claude Code **2.1.311**. In pinned Codex
0.134.0 source, mid-turn compaction queues a startup hook, while dispatch appears
to occur at the beginning of the next turn. Immediate mid-turn recovery is
therefore not guaranteed for that version. Onigiri refreshes when the host
delivers the event; adapter tests alone do not establish host timing. See the
[pinned turn loop](https://github.com/openai/codex/blob/rust-v0.134.0/codex-rs/core/src/session/turn.rs).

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

Repeat the second command: it should emit nothing. Then deliver `SessionStart`
with the same session ID and `source` set to `compact`: it should show current
overview and matching records for the previous topic, if any. The next eligible
prompt should emit its lookup once; the following prompt should be quiet. A
`clear` startup event must not recover the old topic. Use `--host claude` with a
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
