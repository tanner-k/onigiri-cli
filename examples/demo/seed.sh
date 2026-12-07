#!/usr/bin/env bash
# Build a demo Onigiri store for screenshots and walkthroughs.
#
# Everything here is made up: a fictional hiking-app team called Trailhead.
# It writes to its own store, never to your real one:
#
#     ONIGIRI_HOME=/tmp/oni-demo examples/demo/seed.sh
#     ONIGIRI_HOME=/tmp/oni-demo uv run oni serve
#
# Set ONI to change how the CLI is invoked (default: `uv run oni`).
set -euo pipefail

: "${ONIGIRI_HOME:?set ONIGIRI_HOME to an empty directory for the demo store}"
if [ -e "$ONIGIRI_HOME/onigiri.db" ]; then
    echo "refusing: $ONIGIRI_HOME already has a store" >&2
    exit 1
fi
mkdir -p "$ONIGIRI_HOME"
export ONIGIRI_HOME
read -r -a ONI_CMD <<< "${ONI:-uv run oni}"
here="$(cd "$(dirname "$0")" && pwd)"

oni() { "${ONI_CMD[@]}" "$@"; }
q() { oni "$@" > /dev/null; }
rev() { oni show "$1" --json | jq -r .revision; }
status() { q set "$1" --status "$2" --expected-revision "$(rev "$1")" "${@:3}"; }
in_days() { python3 -c "import datetime,sys;print(datetime.date.today()+datetime.timedelta(days=int(sys.argv[1])))" "$1"; }

# A small managed repo, so the test gate has something real to run.
repo="$ONIGIRI_HOME/trailhead-app"
cp -R "$here/trailhead-app" "$repo"
git -C "$repo" init -q
git -C "$repo" add -A
git -C "$repo" -c user.name=demo -c user.email=demo@example.com commit -q -m "Trailhead demo app"
q repo add "$repo"

# Project, releases, features
q add --kind project --title "Trailhead mobile app" --slug TRAIL \
      --body "Plan, share and follow hiking routes, even with no signal."
q add --kind epic  --title "v1.0 Public beta"  --parent TRAIL --due "$(in_days 12)" --priority 3   # TRAIL-1
q add --kind epic  --title "v1.1 Offline maps" --parent TRAIL --due "$(in_days 40)" --priority 2   # TRAIL-2

q add --kind story --title "Sign in with email link" --parent TRAIL-1 --priority 3   # TRAIL-3
q add --kind story --title "Plan a trip"             --parent TRAIL-1 --priority 3   # TRAIL-4
q add --kind story --title "Share a route"           --parent TRAIL-1 --priority 1   # TRAIL-5
q add --kind story --title "Download map tiles"      --parent TRAIL-2 --priority 2   # TRAIL-6
q add --kind story --title "Follow a route offline"  --parent TRAIL-2 --priority 1   # TRAIL-7

# Tasks (TRAIL-8 onward)
t() { q add --kind task --parent "$1" --title "$2" "${@:3}"; }
t TRAIL-3 "Send the sign-in email"               --repo "$repo" --test tests/test_auth.py::test_sign_in_link_expires --priority 3
t TRAIL-3 "Expire links after 15 minutes"        --repo "$repo" --test tests/test_auth.py::test_expired_link_rejected --priority 3
t TRAIL-4 "Estimate hiking time from elevation"  --repo "$repo" --test tests/test_planner.py::test_naismith_estimate --priority 3
t TRAIL-4 "Pick a start date and party size"     --priority 2 --due "$(in_days 3)"
t TRAIL-4 "Warn when sunset beats the finish"    --repo "$repo" --test tests/test_planner.py::test_sunset_warning --priority 2 --due "$(in_days 5)" \
  --body "Done when: a trip whose estimated finish, descent included, is after local sunset shows a warning before it is saved."
t TRAIL-5 "Generate a share link"                --priority 1
t TRAIL-5 "Preview card for shared routes"       --priority 1
t TRAIL-6 "Choose a tile cache format"           --priority 2 \
  --body "Compare MBTiles and a plain tile folder for resumable downloads and easy deletion."
t TRAIL-6 "Download tiles in the background"     --priority 2
t TRAIL-7 "Show position on a cached map"        --priority 1
t TRAIL-4 "Check the weather API rate limits"    --priority 2 --actor agent:claude

# Work in motion: agents and the human working side by side
q test TRAIL-8  --expected-revision "$(rev TRAIL-8)"  --actor agent:claude || true   # green
status TRAIL-8 done --actor agent:claude
q test TRAIL-9  --expected-revision "$(rev TRAIL-9)"  --actor agent:codex  || true   # green
status TRAIL-9 done --actor agent:codex
q test TRAIL-10 --expected-revision "$(rev TRAIL-10)" --actor agent:claude || true   # green
status TRAIL-10 done --actor agent:claude
q test TRAIL-12 --expected-revision "$(rev TRAIL-12)" --actor agent:claude 2> /dev/null || true   # red on purpose
status TRAIL-12 working --actor agent:claude
status TRAIL-11 working
status TRAIL-15 working --actor agent:codex
status TRAIL-18 waiting --actor agent:claude
status TRAIL-3 done
status TRAIL-4 working
status TRAIL-1 working
status TRAIL working

q link TRAIL-15 blocks TRAIL-16
q link TRAIL-12 blocks TRAIL-5
q label TRAIL-12 +bug
q label TRAIL-18 +research

# Notes, a goal, and a decision memory
q note new --kind decision --title "Cache map tiles in SQLite" \
      --body "One file per region keeps downloads resumable and easy to delete."
q note new --kind constraint --title "No location data leaves the phone" \
      --body "Routes are shared as links; live position never is."
q note new --title "Beta tester feedback, week 1" \
      --body "Testers want the hiking-time estimate shown before they save a trip."
q link TRAIL-6 documents cache-map-tiles-in-sqlite || true

q goal new --title "Beta reaches 500 weekly hikers" --measure "weekly active hikers" \
      --target "500" --accountability "Product" --checkin-cadence weekly
q link TRAIL-1 advances beta-reaches-500-weekly-hikers || true

q memory record --project TRAIL --kind decision --title "Hiking time uses Naismith's rule" \
      --applies-to TRAIL-4 --excerpt "Use Naismith's rule for now; we can tune it after beta." \
      --session demo-planning-chat --actor agent:claude

echo "Demo store ready in $ONIGIRI_HOME"
