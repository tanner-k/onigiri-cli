# Optional shell terminals

Approved direction: Tanner requested an optional shell setting after discussing
normal terminal behavior, then chose “Remember my choice (Recommended)”. This
extends the existing workspace; implementation is authorized in this chat.

Add Shell alongside Claude Code and Codex in the launch selector, labeled Open
with. Remember the most recently launched type using the existing SQLite session
registry; capabilities returns `preferred_provider`. This survives native
relaunch without adding a separate settings store. A local unsent selection is
retained while browsing attachments, but explicit selection alone launches
nothing. If the remembered provider is unavailable, choose the first available
option and explain the fallback. Existing providers keep their behavior.

Shell opens the account's configured login shell (validated absolute executable,
platform fallback) interactively in the attached repository or selected Git
worktree. Ordinary commands and manually launched agents work normally; after
a child command exits, the same shell stays available. Hide/reveal and project
inspection never stop or retarget it. Existing project colors and task focus
remain. The opening agent request is hidden/disabled for Shell, and a nonempty
shell launch prompt is rejected by the API/manager rather than executed.

Shell has no managed conversation ID and does not inject model context. `exit`
ends it. Open new shell creates a fresh session with the previous attachment,
launch directory, and task focus; it does not restore shell jobs/environment or
a later `cd`. Claude/Codex invoked manually use their own conversation controls.
The app still warns before Quit, which stops all owned terminals and their
foreground/background job groups. Cancel leaves them running.

Use the existing PTY manager and authenticated endpoints. Add shell to the
provider enum through transactional schema v3→v4 migration with the existing
backup/locking path; preserve existing rows, IDs, references, and indexes. Older
binaries must reject schema 4. No arbitrary launch command API, new dependency,
second terminal transport, or general settings page is needed. A separate shell
subsystem would duplicate transport/lifecycle; wrapping every managed provider
in a shell would alter existing resume semantics. The explicit third option
keeps this change focused.

Acceptance: meaningful real-PTY command/child-return/exit checks; all-session job
cleanup on Stop/Quit; durable remembered choice; safe upgrade/rollback; API
validation/authentication; frontend labels/prompt/fallback/reopen; full suite,
independent review, and a distinct isolated preview. Do not bypass agent trust
prompts or modify live data to demonstrate shell operation.
