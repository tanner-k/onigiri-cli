# Demo project

`seed.sh` builds a made-up store, "Trailhead mobile app", with two releases,
five features, eleven tasks, notes, a goal and a recorded decision. Agents and
a human are working side by side in it: some tasks are done on a green test,
one task's test is red on purpose, and `trailhead-app/` is the small managed
repo the test gate runs against.

    ONIGIRI_HOME=/tmp/oni-demo examples/demo/seed.sh
    ONIGIRI_HOME=/tmp/oni-demo uv run oni tree TRAIL
    ONIGIRI_HOME=/tmp/oni-demo uv run oni serve

It never touches your real store, and it refuses to run where a store already
exists. Its test gate needs `pytest` on the `python3` that runs it.

## Recording the README clips

`record.py` runs each scene in `scenes/` for real and renders the output to a
GIF with Pillow (a dev-only dependency). Each scene needs its own copy of the
demo store, at the `ONIGIRI_HOME` the scene names, and `oni` on `PATH`:

    cp -R /tmp/oni-demo /tmp/oni-scene-claims
    uv run python examples/demo/record.py examples/demo/scenes/claims.json docs/media/claims.gif
