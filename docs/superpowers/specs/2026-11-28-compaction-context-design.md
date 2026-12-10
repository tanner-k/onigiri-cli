# Current context after compaction

Date: 2026-11-28. First implementation increment toward the revised Plan 1.

Tanner authorized beginning Plan 1 with the context/compaction findings and a scoped exception to resume ONI-94. ONI-96 owns implementation; ONI-176 is Tanner's review. The other active stories remain untouched. The baseline is `dev` at `418d984`, matching the installed orientation implementation, in an isolated worktree.

## Outcome and boundary

When a configured host delivers `SessionStart` with `source=compact`, Onigiri supplies current project orientation and current records matching the last automatic retrieval query that returned matches. It also allows one fresh eligible prompt lookup after that compaction. The previous topic is explicitly labeled as previous; it is not treated as the user's current instruction. No rendered result packet is cached or replayed.

This increment makes the existing hook lifecycle useful across compaction. It does not change search ranking, collect every prompt, introduce embeddings, infer approvals, update project work, create a new host event integration, or establish competitive value. The configured Beads comparison still requires real frozen fixtures and its own prospective protocol.

## Alternatives considered

1. Rearm only the next prompt. Smallest change, but no topic recovery when the host continues without another prompt.
2. **Reuse the last bounded retrieval query and fetch current records.** Selected: reuses the existing search, project resolver and size controls, without preserving a transcript or trusting an old result packet.
3. Infer an active task from claims or summarize the transcript. Deferred: chat sessions and claim sessions are different identities; summarization adds cost and authority ambiguities.

## Data and lifecycle

- Startup: existing compact overview; no change to its 2,000-character ceiling.
- First eligible prompt: existing at-most-once retrieval. Save only bounded search terms and resolved project/workspace identity in private host/session state, using the same safe marker namespace.
- Later prompts: no new capture or retrieval.
- Compaction: securely read prior query only for the same resolved scope, release the consumed-prompt marker, and query the current store. Combine overview and recovered matches within 6,000 printed characters. Existing eight-match maximum remains an upper bound.
- Next eligible prompt: one new retrieval. Matches replace the remembered query; no matches consume the lookup but retain the previous useful query, so a no-hit `continue` cannot erase it. Later prompts stay quiet until another compaction. The lookup and state write share the existing lock to serialize with clear/reset.
- Clear/reset: discard previous query and rearm; do not recover an old topic into an intentionally cleared conversation.
- Resume/fork: retain the existing quiet behavior.

Legacy empty markers, missing/malformed/oversized state and invalid session identifiers must yield safe fallback to the overview, without preventing the next valid lookup where safe. Host and resolved workspace/project identity prevent unrelated sessions from sharing a topic. Stored strings are bounded search terms, never full messages or result bodies. Private state is mode 0600 in owned mode-0700 directories; never follow state symlinks. A reset/claim race must be serialized or explicitly prevented from erasing a newer claim. Concurrent prompt deliveries still produce at most one retrieval.

## Trust and failure behavior

All record retrieval uses the existing current-store checks. Proposed, rejected, superseded and mechanically stale memories remain excluded by recall; pending counts remain visible. Excerpt matching is not semantic truth. The hook never accepts a memory, closes a task or invents human approval.

Project state remains read-only. Existing best-effort usage telemetry is retained and documented separately; this is not a strictly read-only process. No new schema migration is introduced. Missing, locked or incompatible stores and malformed host input remain nonblocking. Shell commands never interpolate prompt text.

## Host contract

Reuse the existing `SessionStart` compact event and `UserPromptSubmit` templates for Claude Code and Codex. Do not add `PostCompact` merely because Beads uses it. Current official docs support the compact startup event; the installed Codex CLI is 0.134.0 and Claude Code is 2.1.311.

Pinned Codex 0.134.0 source queues compact startup hooks but appears to dispatch them only before the next turn when compaction occurs inside its sampling loop. Therefore the product guarantee begins when the host delivers the event. Native evidence must distinguish immediate continuation from next-turn delivery; JSON adapter tests alone cannot establish the former. Sources: [Codex hooks](https://learn.chatgpt.com/docs/hooks#sessionstart), [Claude hooks](https://code.claude.com/docs/en/hooks#sessionstart), [Codex 0.134 turn loop](https://github.com/openai/codex/blob/rust-v0.134.0/codex-rs/core/src/session/turn.rs).

## Acceptance

1. For both hosts, startup → first topic → quiet later prompt → compact → fresh recovered topic → one new topic → quiet works across repeated compactions.
2. Changed records appear fresh; nonlive memories are excluded, and the old output is never replayed.
3. Host, workspace and project scoping prevents a cached topic crossing boundaries.
4. Output, input and saved state remain bounded; clear/reset forgets the prior topic.
5. Concurrent claims/reset, invalid IDs, hostile paths, symlinks and malformed state fail safely.
6. Existing orientation and source tests pass without changing live project data; no new dependencies or host settings are necessary.
7. Independent review clears the implementation. Native verification and its exact limits are recorded honestly, with normal host trust review preserved.
