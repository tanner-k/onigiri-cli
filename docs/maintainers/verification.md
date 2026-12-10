# Documentation scaffold verification

Checked 2026-11-28 on macOS with Python 3.13 and MkDocs 1.6.1.
Product checkout: `5dcb167` (documentation changes are in the working tree).
CI is configured for Python 3.12; no remote CI run is claimed here.

## Evidence

| Requirement | Check and result |
| --- | --- |
| A clear starting point | README links the documentation home, QuickStart, walkthroughs, videos, and contributor guide. Generated navigation opens in the browser. |
| Repeatable setup separate from real work | Extracted and ran the entire shell block from `how-to/prepare-demo.md`, without rewriting its commands. Fresh temporary `ONIGIRI_HOME` contained exactly DOCS and DOCS-1 through DOCS-5, plus the labeled, linked handoff note. No repository was registered. |
| QuickStart matches the product | In the running browser: selected Community workshop, expanded Hierarchy, opened DOCS-2 and DOCS-4, inspected outcome/Context/History, opened grouped Board. Names, keys, and initial states matched. |
| First walkthrough works | Table filters `kind=task`, `status=backlog`, `under=DOCS-2` returned DOCS-3 and DOCS-5. Dragged DOCS-3 to Working; reload and CLI state confirmed persistence; History recorded `human`. |
| Review walkthrough works | Opened the linked Invitation handoff, appended the documented feedback, saw `Saved.`, reloaded, and confirmed saved text via browser and CLI. DOCS-5 remained backlog. |
| Completion explanation is accurate | A POST to `/api/items/DOCS-3/move` requesting `done` with its current revision returned HTTP 409, naming missing evidence. CLI confirmed unchanged revision and `working` status. The browser also left the card open after a Done drag. |
| Video scaffolding is usable and honest | Three briefs include audience problem, visible proof, duration, and next lesson; first clip has a timed storyboard and complete draft narration. All explicitly distinguish scripts from recordings and describe captions/transcripts still to produce. |
| Preview/build works | `uv run --with-requirements requirements-docs.txt mkdocs build --strict` exits 0. Preview opens at port 8000. Search for `venue` with keyboard input returns relevant tutorial sections. |
| Links and publication boundary | Checked 19 Markdown files, including contributor pages and README: 62 local link targets resolve; final newlines and trailing whitespace are clean. The generated search index contains 11 reader pages, and internal record/contributor directories are absent from `site/`. External repository links were not individually fetched. |
| Existing documentation contract remains intact | `uv run pytest tests/test_docs.py::test_maintained_docs_show_goal_addresses_and_typed_cli_refs --no-cov`: 1 passed. |
| Maintenance workflow exists | Contributor guide covers authoring, review, accessibility, assets, hosting choices, production sequence, effort estimates, and update triggers; three reusable templates are linked. |

The sandbox initially refused the local socket; rerunning with authorized local
server access succeeded. This was an environment restriction, not a change to the
setup instructions. A temporary `UV_CACHE_DIR` was used for sandbox compatibility.

One content subagent audited the product, drafted the learner/video pages, and
reviewed the integrated scaffold. Its final review led to explicit practice-store
paths in agent handoffs and port recovery, plus consistent media asset conventions.

## Checks still needed before a public content release

- First-time-reader trials, measured learning times, and editorial approval.
- Windows setup verification; the current shell guide covers macOS/Linux syntax,
  and this runtime check was on macOS only.
- Real screenshots, timed rehearsal, recording, captions, and final transcripts.
- Host selection, deployed links, keyboard review of the full published site, and
  playback checks. The default theme was used without customization.
- Full application regression suite was not rerun: this change adds documentation
  and documentation build configuration, with no application source changes.

ONI-174 tracks learner trials and initial media production. ONI-175 remains the
human review task. These are next production steps, not unfinished scaffolding.
