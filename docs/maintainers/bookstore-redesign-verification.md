# Bookstore redesign verification

Checked December 1, 2026, on macOS with Python 3.13. Work is tracked under
ONI-139: implementation ONI-179 and ONI-180, verification ONI-181, human review
ONI-182. Tanner approved the design and Pocket Friend in chat. Implementation
approval remains with Tanner; test results do not approve the human review.

## Delivered behavior

Pocket Friend is the selected original PNG, copied unchanged into the app's
bundled assets and used for the sidebar and favicon. All assets work locally;
there is no remote font or image service dependency. The shared browser UI uses
paper/sage colors, rounded headings, outlined cards, and a persistent sidebar.
Today separates current work, readable attention reasons, and waiting work.
Multiple attention reasons share one item row; duplicate handoff links share one
note row. Active lists are complete behind Show more, while bounded attention
lists disclose truncation. Project health remains available in a disclosure.
Task titles and descriptions precede technical metadata. Existing URLs, project
and history filters, board status gates, notes, goals, charts, and audit context
remain available. The installed app uses a newer schema4 source worktree; the redesign was also integrated there, preserving workspace panes, drafts, creation/editing and terminal sessions. The matching Mac bundle and Pocket Friend ICNS icon are included.

## Automated checks

- Root shared UI suite: 1,153 passed; coverage 95.39%. The added attention-order test also passes.
- Current desktop source: final full suite 1,502 passed; coverage 93.36%, above 80%.
- All 10 standalone JavaScript suites pass, including workspace refresh, drafts and terminals.
- New Today tests cover scoping, unchanged data on reads, waiting parents,
  cross-project blockers, review links, deduplication, bounded-result disclosure,
  505 active items, more than 200 dependency edges, and hidden dropped blockers.
- Web suite after the browser refinements: 192 passed.
- JavaScript syntax and git whitespace checks pass.
- MkDocs strict build passes using the cached environment with `uv run --offline
  --with-requirements requirements-docs.txt mkdocs build --strict`.
- Local socket tests require loopback access outside the sandbox. They pass with
  that permission; there were no application failures in the initial baseline.

## Browser evidence

Used an isolated temporary ONIGIRI_HOME and fictional Community workshop data
on port 8877. No real project data was edited during browser verification.

- Desktop: two-column Today, local logo, complete attention reasons and blockers.
- Phone: measured CSS viewport widths 389 and 320; document scroll width equals
  its client width. At 320, primary navigation wraps into two columns. Temporary
  browser viewport overrides were reset afterward.
- Project selection persists across Today, Projects, Table, Board, Notes and
  Charts. Projects expands the hierarchy and opens named outcomes. Item body
  appears before Context. Tab then Return on Skip to content focuses main.
- Table filters return the expected backlog tasks under the selected story.
- Saved a note, saw Saved, then reloaded and verified the feedback remained.
- Dragged a backlog task into Working and verified its position after reload.
  Attempted Done without evidence: the card kept its previous status and the
  explanatory error remained visible after refresh. Empty columns now provide
  a larger drop area. Board animation respects reduced-motion preference.
- Charts render through the bundled Vega assets with no console errors.
- Human review tasks remained unapproved throughout the fixture exercise.

Review found and fixed four issues before delivery: bounded dependency data
leaking blocked tasks into Continue; hidden dropped blockers changing
classification; hierarchy accessible names omitting titles; waiting counts
inheriting unrelated attention truncation. A second review found no remaining
important issues. Story-level blocker semantics agree with existing completion
assessment: only a done blocker resolves its dependency.

## Current desktop integration

The root main checkout at `5dcb167` supports schema3. The installed CLI package's
source metadata identified `.claude/worktrees/voice-tracking-ui-plan-d5f967`
(branch dev, base `418d984`) as the schema4 source of the installed app.
The normal-store schema guard refused the older checkout as designed. No database
guard was bypassed, no schema was downgraded, and no data file was inspected.
The code was ported into the matching newer worktree. It retains all pane IDs,
project inspection behavior, item creation/editing, unsaved draft handling, and
Sessions/terminal assets. The native icon packages the exact approved PNG.

The native build verifies both the app and its mounted local DMG: self-check
reports schema4/resources OK; bundled CLI create/read/error tests, web page and
assets, missing-store/startup/first-prompt/dedup checks all pass. An ad-hoc code
signature verifies locally. No public release signing or notarization is claimed.
The installed app was replaced after preserving the previous bundle at
`build/app-backups/before-bookstore-20261201-srm_ll8m/Onigiri.app`.
The installed self-check reports schema4 and resources OK.

Screenshots in `output/design/2026-12-01-bookstore-redesign/`:
`today-desktop.jpg`, `today-mobile.jpg`, `board-refusal.jpg`.
These screenshots show fictional practice data. The separate local app at port
8878 uses the normal store for Tanner's review.

## Installed acceptance

`/Applications/Onigiri.app` was replaced with the verified schema4 bundle after
backing up the previous app. Opened the installed app through the native UI;
Today loaded the existing store, Pocket Friend and Sessions were visible, and
selecting ONI narrowed the view to the real project. No task or review approval
was changed through that acceptance check. The app is left open on Today with
ONI selected. `installed-onigiri.jpg` captures the installed window before the
implementation tasks were closed in the CLI.
