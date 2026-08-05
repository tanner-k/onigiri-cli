# Routines

Four scheduled jobs, all optional, all local.

| Agent | Schedule | Command |
|---|---|---|
| `morning-brief` | weekdays 07:00 | `oni brief --push` |
| `evening-digest` | weekdays 18:00 | `oni digest --push` |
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
cache  = false                # true leaves a copy on the server for 12 hours

[ics]
port = 8765
```

## Notifications

`oni brief` and `oni digest` write a `note` row **before** they push. A dead
ntfy server costs you a phone alert and never a record — the notification
service is not the system of record, so `oni search` still finds every brief you
have ever generated.

ntfy topics are unauthenticated: anyone who knows the topic can read it. Use a
long random name, or self-host. The default sends `Cache: no`, which turns off
the server's 12-hour retention; there is nothing to gain from a copy on someone
else's disk when the note is already yours.

A push that fails is recorded as an event and shows up in that evening's digest
under "Needs attention", alongside any task forced past a red test.

## Calendar

`oni serve-ics` binds `127.0.0.1` and renders the feed from the database on
every request, so there is no file to go stale. Subscribe in Calendar.app:

    File → New Calendar Subscription → http://127.0.0.1:8765/calendar.ics

Set the refresh to 5 minutes. Subscribed calendars are read-only in Calendar.app,
which is correct — this is a projection of the planning system, not a place to
hand-edit. Items update in place rather than duplicating, because each event
carries a stable `UID` derived from the item key and a `SEQUENCE` derived from
its event count.

**Google Calendar does not work this way, and the difference matters.** Apple
fetches from this machine, so loopback is enough. Google fetches subscribed URLs
*from Google's servers*, where `127.0.0.1` means nothing — it needs a publicly
reachable URL, which puts your task titles on the open internet at a guessable
address. `oni serve-ics` refuses a non-loopback bind for that reason. If you
want it anyway, put an authenticated tunnel in front of it deliberately;
Onigiri will not hand you a flag that quietly publishes.

If you just want a file — to hand to some other calendar app, or to inspect —
`oni export --ics` writes one to `$ONIGIRI_HOME/calendar.ics` (or a path you
give it) instead of serving it.

## Markdown export

`oni export --md` writes a projection to `$ONIGIRI_HOME/export`:

    index.md              every project, open and red counts, what is unfiled
    projects/AUTH.md      one project's whole tree
    notes/<slug>.md       one file per note

Nothing reads these back. Deleting them is a rebuild, not data loss — regenerating
produces byte-identical files, and files left behind by deleted rows are removed.

`oni export --md DIR` writes somewhere else. `--commit` git-commits the
destination, so it has to be a git repo you own.
It will never be a repo Onigiri manages: exporting into a registered repo is
refused outright. Repo to planner is a name; planner to repo is nothing
(see [testing.md](testing.md) §6).
