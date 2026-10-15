# Routines

Four scheduled jobs, all optional, all local.

| Agent | Schedule | Command |
|---|---|---|
| `morning-brief` | weekdays 07:00 | `oni brief --publish --push` |
| `evening-digest` | weekdays 18:00 | `oni digest --publish --push` |
| `markdown-export` | nightly 23:30 | `oni export --md --commit` |
| `calendar` | always up | `oni serve-ics` |

    oni install-agents                 # prints the four plists, writes nothing
    oni install-agents --write         # writes them to ~/Library/LaunchAgents
    launchctl bootstrap gui/$UID ~/Library/LaunchAgents/local.onigiri.calendar.plist
    launchctl bootout   gui/$UID/local.onigiri.calendar

launchd rather than cron: with the lid shut at 07:00 cron skips the job forever,
while `StartCalendarInterval` fires on wake.

## Configuration

`$ONIGIRI_HOME/config.toml`, every key optional:

```toml
[ntfy]
server = "https://ntfy.sh"   # or your own
topic  = ""                  # no default; nothing is pushed without one
cache  = false               # false on ntfy.sh, true when self-hosting — see below

[ics]
port = 8765
```

## Notifications

`oni brief` and `oni digest` only render a summary. Add `--publish` to save it
as a note; `--push` then optionally sends that saved note to ntfy. A dead ntfy
server costs you a phone alert and never a record — the notification service is
not the system of record, so `oni search` still finds every published brief.

ntfy topics are unauthenticated: anyone who knows the topic can read it. Use a
long random name, or self-host. The default sends `Cache: no`, which turns off
the server's 12-hour retention; there is nothing to gain from a copy on someone
else's disk when the note is already yours.

### `cache` inverts when you self-host

`cache = false` is right for public ntfy.sh and wrong for a server you own. It
is the one setting whose correct value flips with where the server lives:

| Server | Set | Why |
|---|---|---|
| `https://ntfy.sh` | `cache = false` | Deliver and forget. The note is already yours; don't leave your day on someone else's disk. |
| Self-hosted | `cache = true` | It's your disk. Retention is what gives the app scrollable history — and on iOS it is what makes the message arrive with a body at all. |

**On iOS this is not cosmetic.** Apple only delivers push through APNs, which
only ntfy.sh operates, so a self-hosted server needs `upstream-base-url:
"https://ntfy.sh"` in its own config. That upstream carries a wake-up poll
containing a topic hash and no message body — your brief never leaves your
network. But it means the phone is *woken*, then **fetches the body from your
server**. With `Cache: no` there is nothing stored to fetch, so the notification
arrives without the brief in it, and nothing persists in the app's subscription
list. The symptom looks like a formatting bug and is not one.

A quick way to tell retention is working, against your own server:

```bash
curl -s "http://127.0.0.1:8090/<your-topic>/json?poll=1"
```

An empty result after a successful `oni brief --publish --push` means `Cache: no` is still
in play — set `cache = true`.

### Reaching your own server from the same machine

Point `[ntfy].server` at `http://127.0.0.1:<port>`, not the LAN address, when
Onigiri and ntfy run on the same Mac. macOS 26 gates local-network access per
executable and *silently blackholes* connections rather than refusing them, so a
LAN address makes `oni brief --publish --push` fail with an opaque `URLError: timed out`
while `curl` from the same shell succeeds. Loopback is not subject to that gate.
Your phone still uses the LAN address, via the server's own `base-url`.

A push that fails is recorded as an event and shows up in that evening's digest
under "Needs attention", alongside any task forced past a red test.

## Calendar

`oni serve-ics` binds `127.0.0.1` and renders the feed from the database on
every request, so there is no file to go stale. Subscribe in Calendar.app:

    File → New Calendar Subscription → http://127.0.0.1:8765/calendar.ics

**Set Location to "On My Mac", not iCloud.** This is the one setting that decides
whether the subscription works at all. An iCloud-located subscription is fetched
by *Apple's servers*, not by this Mac — and `127.0.0.1` means nothing to them, so
it fails silently: no error, no events, just an empty calendar that never
refreshes. "On My Mac" makes this Mac do the fetching, which is the only way a
loopback feed can work.

The consequence is that **the calendar is Mac-only. Your iPhone cannot see it.**
An iCloud subscription would sync to the phone but cannot reach loopback; a
direct subscription on the phone would need this Mac reachable over the LAN,
which `serve` refuses. That is the design working as intended, not a gap — for
awareness away from the desk, use `oni brief --publish --push`, which goes to your phone
over ntfy.

Set the refresh to 5 minutes. Subscribed calendars are read-only in Calendar.app,
which is correct — this is a projection of the planning system, not a place to
hand-edit. Items update in place rather than duplicating, because each event
carries a stable `UID` derived from the item key and a `SEQUENCE` derived from
its event count.

**Google Calendar does not work this way, and the difference matters.** An "On My
Mac" subscription fetches from this machine, so loopback is enough. Google
fetches subscribed URLs *from Google's servers* — as does iCloud — where
`127.0.0.1` means nothing. Reaching either would need a publicly routable URL,
which puts your task titles on the open internet at a guessable address. `oni serve-ics` refuses a non-loopback bind for that reason. If you
want it anyway, put an authenticated tunnel in front of it deliberately;
Onigiri will not hand you a flag that quietly publishes.

If you just want a file — to hand to some other calendar app, or to inspect —
`oni export --ics` writes one to `$ONIGIRI_HOME/calendar.ics` (or a path you
give it) instead of serving it.

## Markdown export

`oni export --md` writes a projection to `$ONIGIRI_HOME/export`:

    index.md              every project, open and red counts
    projects/AUTH.md      one project's whole tree
    notes/<slug>.md       one file per note

Nothing reads these back. Deleting them is a rebuild, not data loss — regenerating
produces byte-identical files, and files left behind by deleted rows are removed.

`oni export --md DIR` writes somewhere else — and **takes ownership of `DIR`**.
On every run it prunes `.md` files under `projects/` and `notes/` that this
run did not just write, so that deleting the whole tree is a rebuild rather
than data loss. That is safe only in a directory Onigiri already exported
into. A non-empty `DIR` it has never touched before — a notes vault, an
Obsidian folder, anything with a `notes/` subdirectory of its own — is
**refused outright**, precisely because pruning it would delete files that
were never Onigiri's. Point `--md` at an empty directory, or one it already
owns; the first successful export marks it (a `.onigiri-export` file) and
every run after that is safe. `DIR/index.md` is likewise only ever touched
inside a directory Onigiri owns.

`--commit` git-commits the destination, so it has to be a git repo. The
default directory (`$ONIGIRI_HOME/export`, used when `--md` is given with no
`DIR`) is git-initialized automatically the first time `--commit` is used —
it is Onigiri's own directory, so nothing else could have set up a repo
there. A directory you supply is never auto-initialized: `--commit` on a
non-repo `DIR` still errors, telling you to `git init` it yourself or drop
`--commit`.

It will never be a repo Onigiri manages: exporting into a registered repo is
refused outright. Repo to planner is a name; planner to repo is nothing
(see [testing.md](testing.md) §6).

## Release activation (after developer review)

This worktree/branch is a **review candidate**, not the running copy. The
user's installed default `oni` is a separate executable (`oni doctor --json`
prints both `invocation.path` and `executable.path` so you can tell which one
ran), and the live database stays at its current schema until a developer
deliberately approves activation. Do not treat an ordinary read against the
live store as harmless "just in case" while a schema migration is pending —
reads against the wrong copy still report the wrong state.

Steps to run only after developer sign-off, in order. Every command names the
reviewed executable (`ONI`) and the store (`ONIGIRI_HOME`) explicitly; never
rely on whichever `oni` is first on `PATH`. Backup and `doctor` do **not**
migrate. The first ordinary command (any one that is not `backup`, `doctor`, or
a read-only summary such as `context`/`history`/`exceptions`/`rollup`/unpublished
`brief`/`digest`) runs the migration, so step 4 is the deliberate one.

```bash activation
# Set first (plain or exported): ONI=/path/to/reviewed/bin/oni
#   ONIGIRI_HOME=/path/to/store   ARCHIVE=/new/path/pre.db
set -euo pipefail
for v in ONI ONIGIRI_HOME ARCHIVE; do
  [ -n "${!v:-}" ] || { echo "$v must be set and nonempty" >&2; exit 1; }
done
export ONIGIRI_HOME   # every oni call below uses this store, never the default
schema() { "$ONI" doctor --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["store"]["schema_version"])'; }
# 1. Precondition: the store is still schema 1 (stop here if not).
[ "$(schema)" = 1 ] || { echo "expected schema 1, found $(schema)" >&2; exit 1; }
# 2. Back up to a NEW path (refuses to overwrite; does not migrate).
"$ONI" backup "$ARCHIVE" --json
# 3. (Stop any running `oni serve` / `oni serve-ics` before this point.)
# 4. Migrate: first ordinary command upgrades the store in one transaction per step.
"$ONI" ls --kind project --json > /dev/null
# 5. Verify: the store must now be schema 3 (the backup is untouched, still schema 1).
[ "$(schema)" = 3 ] || { echo "migration failed: schema is $(schema)" >&2; exit 1; }
```

| Step | Why |
|---|---|
| 1. Precondition | A wrong or already-upgraded store aborts before anything changes. |
| 2. Back up | New destination only; reports validated key/link/evidence/event counts. |
| 3. Stop old servers | A running server holds the old store open during migration. |
| 4. Migrate | The only step that changes the schema; each upgrade step (1→2, 2→3) commits separately and rolls back on its own failure, so a failure exits non-zero leaving the store at schema 1 or 2 (never partial within a step). Do not retry blindly: see Rollback. |
| 5. Verify | `schema_version` 3 confirms the migration; the backup stays schema 1 for rollback. |
| 6. Serve | `ONIGIRI_HOME=... "$ONI" serve` and check the release's board/table view. Install the reviewed build consistently first (same executable in shell, launchd plists, server); `doctor` flags a mismatch via `matches_invocation`. |

**Rollback**: if step 4 fails, or step 5 reports a schema other than 3, stop. Restore from the step-2 backup into a *fresh* path — never
overwrite the original live database file in place — so the pre-activation
original is always still on disk to fall back to.

**Evidence**: measured pilot results for this workflow are in
[docs/reports/2026-09-20-oni-32-acceptance-pilot.md](reports/2026-09-20-oni-32-acceptance-pilot.md),
which used only an isolated preview store, never the live one. Its packet
reads were against a **known key** (`ONI-32`), not discovery/search, and its
byte/time figures are a **current, single-run capture** — compare against the
**historical** (unmeasured-time) baseline in
[docs/reports/2026-09-19-agent-workflow-baseline.md](reports/2026-09-19-agent-workflow-baseline.md)
only as different capture states, not a controlled speed comparison. The
pilot's fresh-model first-pass rate was **2 of 3** (one worker initially
called present fields absent and needed a prompted correction) — report that
count as-is, not as 2/2.
