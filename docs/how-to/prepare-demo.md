# Prepare the practice project

For a helper comfortable using a terminal, or an assistant helping a learner.
Allow about 10–15 minutes for first setup, depending on downloads. The commands
below use macOS or Linux shell syntax. A Windows-specific setup guide is future work.

**Result:** a fictional Community workshop project in its own temporary store,
served at <http://127.0.0.1:8876/> on the learner's computer.

## Before you begin

You need a local checkout of the Onigiri repository, Python 3.12 or later, and
[uv](https://docs.astral.sh/uv/getting-started/installation/). Run the commands
from that checkout's root, where `pyproject.toml` lives. First install its dependencies:

```sh
uv sync
```

The browser UI does not yet create projects or tasks. This setup supplies them.
It does not register a repository or add sample data to the normal store.

## Create a fresh practice store

Run this entire block in one terminal. It runs in a separate shell, so its
`ONIGIRI_HOME` setting cannot change your usual terminal's store.

```sh
bash <<'DEMO'
set -eu
ONIGIRI_DEMO_HOME=$(mktemp -d "${TMPDIR:-/tmp}/onigiri-docs.XXXXXX")
export ONIGIRI_HOME="$ONIGIRI_DEMO_HOME"

uv run oni add --kind project --title 'Community workshop' --slug DOCS --actor agent:demo --json
uv run oni add --kind epic --parent DOCS --title 'First workshop' --actor agent:demo --json
uv run oni add --kind story --parent DOCS-1 --title 'Guests can find the time and place' --body 'Done when: the invitation has a confirmed time and venue, and a person has reviewed it before sharing.' --actor agent:demo --json
uv run oni add --kind task --parent DOCS-2 --title 'Confirm venue' --body 'Check that Library meeting room A is available on Thursday at 18:00. Practice data only; no booking has been made.' --actor agent:demo --json
uv run oni add --kind task --parent DOCS-2 --title 'Draft invitation' --body 'Draft a short invitation. The venue must be confirmed before anyone sends it. Read the Invitation handoff note for the draft.' --actor agent:demo --json
uv run oni add --kind task --parent DOCS-2 --title 'Review: approve the invitation' --body 'A person checks the time, venue, and wording before approving the invitation. This practice task starts unapproved.' --actor agent:demo --json
uv run oni show DOCS-4 --json
uv run oni set DOCS-4 --status working --expected-revision 1 --actor agent:demo --json
uv run oni note new --title 'Invitation handoff' --kind handoff --body 'Fictional practice draft: Join our community workshop on Thursday at 18:00 in Library meeting room A. Venue availability is not confirmed. Next: confirm the venue, then ask a person to review the invitation. Nothing has been sent or booked.' --actor agent:demo --json
uv run oni link note:invitation-handoff documents item:DOCS-4 --actor agent:demo --json
uv run oni --json --actor agent:demo label note:invitation-handoff +review-needed
uv run oni tree DOCS --json
printf '\nPractice store: %s\n' "$ONIGIRI_DEMO_HOME"
printf 'Keep this terminal open. Open http://127.0.0.1:8876/ in your browser.\n'
uv run oni serve --port 8876
DEMO
```

The fixed keys and revision above apply only to this newly created store. For
real work or a changed demo, read `oni show KEY --json` again before a mutation.

## Check the starting point

Open <http://127.0.0.1:8876/>. Open **Your view**, select **DOCS**, open
**Projects**, and choose **Expand all**. You should find:

| Key | Item | Starting status |
| --- | --- | --- |
| DOCS | Community workshop | backlog |
| DOCS-1 | First workshop | backlog |
| DOCS-2 | Guests can find the time and place | backlog |
| DOCS-3 | Confirm venue | backlog |
| DOCS-4 | Draft invitation | working |
| DOCS-5 | Review: approve the invitation | backlog |

Open **Notes** to find **Invitation handoff**. The actor `agent:demo` represents
scripted practice activity, not a real agent session. No task is already approved.
Give the learner the [QuickStart](../quickstart.md).

## Stop, resume, or reset

Press **Control+C** in the server terminal to stop the practice server. The
temporary store remains until your system cleans it up. Save the printed path if
you want to resume; use that exact directory in this command:

```sh
ONIGIRI_HOME='/the/printed/practice/directory' uv run oni serve --port 8876
```

To reset, stop the server and rerun the full setup block. It creates a new
directory each time. Keep practice servers and real-work servers on different
ports; your normal `oni serve` default is 8766. If the page does not load, use
[troubleshooting](troubleshooting.md).
