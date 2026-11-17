# Voice plan progress

Plan: docs/plans/2026-08-05-onigiri-voice.md
Base: be72399

Task 4: complete (commits f43868f..1e7a7ba, review clean after one fix)
  Fixed: word-boundary guard was untested; regression test added and mutation-verified.
Task 5: complete (commits 1e7a7ba..8b04b83, review clean after one fix)
  Fixed: partial write now raises CaptureError and leaves audio in place; goal-body asymmetry pinned.
  Minor (deferred): capture._note_title truncates mid-word at 60 chars.
Task 6: complete (commits 8b04b83..45a5736, review clean, no findings)
Task 7: complete (commits 45a5736..b62aef5, review clean)
  Minor (deferred): no CLI-level test for `oni capture` with no FILE (mic branch); capture.record itself is unit-tested.
Task 8: complete (commits b62aef5..1fb2519, review clean, no findings)

ALL 8 TASKS COMPLETE. Final whole-branch review next.

Final review: 4 Important + 3 Minor findings, all fixed in 8cf6f14 (done inline; the fix subagent hit a session limit).
  NOT fixed, surfaced to user: Transcript.segments/language/Segment.confidence have no consumer yet (~45 lines). Plan-mandated by spec 9.2/9.3; the web UI plan is the intended consumer.
  Accepted as-is: test_config/test_segment cosmetics, _note_title mid-word cut.
BRANCH COMPLETE.


# Web plan progress

Plan: docs/plans/2026-08-05-onigiri-web.md
Base: b9cb6c5

Web Task 1: complete (commits ff8ffcd..447deac, review clean after one fix)
  Critical from my brief: `oni label KEY -wip` was unreachable (argparse read -wip as a flag). Fixed with REMAINDER + `--` guard, mutation-verified.
Web Task 2: complete (commit 48bc9b7). Reviewed directly by controller: verified real minified JS at named versions with banners intact, LICENSES accurate, no sentry-sdk/fastapi-cloud-cli, wheel ships assets, diff minimal (pyproject/__init__/tests/uv.lock only).
Web Task 3: complete (commits 48bc9b7..41047a4, review clean after fixes)
  Implementer escalated BLOCKED on TestClient needing an HTTP client; controller added httpx2 to the DEV group (runtime deps unchanged) and fixed the brief brief test fixture (TestClient sends Host: testserver, which the guard correctly refuses).
  Important x2 from my brief: guard failed open on empty Host and on localhost:8766@evil.com. Fixed, mutation-verified (5 of 8 hostile hosts passed the old guard).
  Also: added missing static/app.js (base.html 404d on every page), closed serve() connection, dropped unused import.
Web Task 4: complete (commits 41047a4..9af5f01, review clean after one fix round)
  Important: a typo in the free-text under= filter 500d the page (uncaught KeyError). Fixed -> 200 with an explanatory empty state.
  Minors fixed: silent search truncation now surfaced; a test that overclaimed its coverage now mutation-verified.
  Accepted: N+1 on labels.for_ident per row, ponytail-commented with a real 200-row ceiling and a named upgrade path (labels.for_idents).
Web Task 5: complete (commit ed931eb, review clean, minors only)
  Body renders as escaped plain text, not marked-parsed (marked does not sanitize, no sanitizer vendored). No |safe anywhere, no innerHTML.
  Reviewer verified the (item_key, ts) index claim with EXPLAIN QUERY PLAN.
  Rigor lapse: implementer reported 574 passing; real number was 610 (diff was additions-only, nothing deleted).
Web Task 6: complete (commits ed931eb..a6818f4, review clean after one fix round)
  Critical: revert() snapped cards back to the WRONG order on same-column drags (Sortable has already moved the node at onEnd). Fixed by removing the node before computing the reference; verified by simulation across all four drag cases.
  Important x2: neighbour keys from the client were unvalidated; equal neighbour positions produced a tie. Both fixed with tests.
  Design confirmed: the board cannot force a task to Done -- no --force path in the browser is deliberate. Task 10 MUST document it and point at `oni set --force --reason`.
Web Task 7: complete (commits a6818f4..HEAD, review clean after fixes)
  XSS: preview is an <iframe sandbox> with a bare sandbox attribute, srcdoc set as a JS property, no |safe anywhere. Chosen over DOM scrubbing because a closed trust boundary beats an enumerated blocklist.
  Fixed: no regression guard on the sandbox attribute (now mutation-verified); NoteEdit silently ignored unknown fields (now 422).
Web Task 8: complete (commit 48d4480). Verified live by controller: empty store renders a welcome page (200, no crash), populated store shows red/unfiled/goals/projects, HTML in a project title escaped. Full suite 650 passed, 96.35%.
  Accepted: one query per goal for advancing epics, ponytail-commented.
Web Task 9: complete (commits e5eeadd..HEAD, review clean after fixes)
  IMPORTANT CORRECTION TO THE PLAN: mode=ro does NOT block ATTACH DATABASE or PRAGMA writable_schema. My plan asserted it did. Closed with a deny-by-default sqlite3 authorizer (reads only).
  Fixed: hostile-label escaping test was vacuous (payload never reached the data); array-form encoding fields skipped validation.
  Verified by controller: INSERT/UPDATE/DELETE/ATTACH/PRAGMA writable_schema all refused, db unchanged, no attached file; 3 charts render; script order vega->vega-lite->vega-embed; broken config does not 500 the page.
Web Task 10: complete (commit 5c32d3b). docs/web.md written; spec amended in 3 places (polars omitted, server-side ordering, mode=ro insufficiency); README + CLAUDE.md updated; AGENTS.md symlink intact.
  Implementer caught 2 drafting errors (no --host flag; /charts is not purely event-table) and one spec/code mismatch (spec said port 8765, actual 8766).

ALL 10 WEB TASKS COMPLETE. Final whole-branch review next.

Final whole-branch review (opus): 3 Important + 6 Minor, ALL FIXED in b4cc77a..18bc73a.
  Important: partial-capture message always said 0 items; every goal link on the summary was a 404; summary rollup counts silently capped at 200.
  All three were in Task 8 (summary view) -- the one task dispatched to a cheaper model, and the one with tautological tests. Signal worth remembering.
  Minors fixed: CSRF defence pinned + documented (it rested on a FastAPI content-type detail); false "shell-quoted" claim corrected in config.py and docs/voice.md; dead index.html deleted; stale build-plan docstrings rewritten.

BRANCH COMPLETE. 673 passing, 95.86%. Verified live: voice capture -> web UI end to end, all six routes 200, titles escaped, labels filter, Done gate holds.


# Item hierarchy colors progress

Plan: docs/superpowers/plans/2026-09-02-item-hierarchy-colors.md
Base: 8d9a1a5

Task 1: complete (commits 8d9a1a5..d21911a, review clean)
  Verified by controller: tests/test_web_assets.py passed (14/14).
Task 2: complete (commits d21911a..8de71ba, review clean)
  Verified by controller: Board/Table web-view selection passed (10/10); Task 1 contract already verified.
Task 3: complete (commits 8de71ba..a6e549a, review clean after human scope resolution)
  Verified by controller: tests/test_web_views.py passed (56/56).
  Human resolution: the no-clipping check covers changed hierarchy-color content; the pre-existing narrow Item History-table overflow remains out of scope.

ALL 3 ITEM HIERARCHY COLOR TASKS COMPLETE. Final whole-branch review next.

Final whole-branch review (gpt-5.6-sol): ready to merge, no Critical, Important, or Minor findings.

BRANCH COMPLETE. 628 passing, 95.63% coverage, git diff check clean. Controller browser QA passed Summary, Board, Table, and Item at 375px/1024px in light/dark with exact semantic colors, written kind cues, visible focus rings, no changed-content overflow, and no console errors.


# Mac desktop build — dev from 5dcb167
User authorized 2026-10-23: build Mac app with Claude; defer MCP; keep CLI/web/local server.
Runtime: Claude implemented desktop/**, app.py, desktop tests and guard expectations.
DB safety: complete and independently reviewed after source-writer transaction fix.
Packaging: PyInstaller selected after py2app's uv-Python built-in zlib incompatibility; frozen CLI/web and mounted-DMG checks pass.
Daily UI: complete and independently reviewed; uncertain create outcome retains draft and requires an explicit retry.
Baseline: 1135 pass plus 2 sandbox loopback failures; escalated ICS rerun all 19 pass.
User confirmed no Apple Developer identity yet: build/test locally first. Ad-hoc build only; public signing/notarization deferred.
Native acceptance fixed Cancel-to-hide, duplicate View menu, fail-open native adapter, and WebKit cookie-clear race. Cancel/relaunch, Navigate menu, HTTPS browser handoff, blocked file link, second-launch focus, Quit/server cleanup, keyboard creation, and stale-edit draft retention checked with disposable stores.
Whole-change review found external subresources bypassed navigation hooks. Claude added desktop-only CSP and real WebKit regression: five foreign vectors observed before, none after; preview/local assets/charts still render. Re-review approved, no Critical/Important findings remain.
Final full suite: 1262 passed, 94.22% coverage. Node client behavior test and diff/shell checks pass. Final rebuilt app and mounted DMG verified. Frozen UI launch/preview/charts/Quit pass; zero cross-origin probe hits. All owned test servers stopped. Acceptance evidence: docs/reports/2026-10-23-desktop-local-acceptance.md.

# Session orientation hooks — dev from 5035a38

User authorized 2026-11-05: build and set up hooks for both Claude Code and Codex; coordinate with Claude.
ONI-94 working; ONI-95/96/97 claimed by Codex session 01a169ac-4a02-7583-a310-9563d0f8fe43. Claim credentials are private scratch /tmp/onigiri-session-hook-claims.json.
Real Claude desktop session local_9286a52a-5c5e-4c86-b8fd-383a8b594986 owns core, CLI, telemetry migration, tests and implementation plan. Brief /tmp/onigiri-session-core-brief.md; report /tmp/onigiri-session-core-report.md.
Codex native hook contract confirmed: ~/.codex/hooks.json, SessionStart/UserPromptSubmit, JSON hookSpecificOutput.additionalContext. Bundled host CLI 0.165.0-alpha.1.2 supports hooks; Homebrew CLI 0.134.0 does not parse the user's ultra reasoning setting. Contract report /tmp/onigiri-codex-hook-contract.md.
Host templates/shared instructions drafted and validated. Root owns installation, app/CLI update, native host smoke checks, independent review and final integration. Settings/trust are not yet changed. Preserve existing hooks and do not fabricate trust hashes.
Trigger migration/logging slice reviewed clean. Initial whole-change review found four P2 cases (long-prompt overflow, fifth long decision omitted, reverse no-origin worktree matching, hidden/duplicate telemetry IDs); Claude is fixing the consolidated list with regressions. Review /tmp/onigiri-session-final-review.md.
Pre-fix full suite: 1374 pass, 94.41%; initial hook benchmark ~83ms. Read-only actual-store orientation maps main and dev worktree to ONI, fde-portfolio to JDRC+LPS, and /private/tmp to silence. Core report /tmp/onigiri-session-core-report.md.
Backup saved at /Users/tannerkunz/.local/share/onigiri/backups/session-hooks-20261106T054249Z (database + prior settings/instructions/uv receipt). One-time installer preview /tmp/onigiri-install-session-hooks.py preserves existing hooks/instructions; not applied yet.
Codex CUA control is blocked by the tool for safety; normal native hook review must be completed by the user after exact entries are installed. Supported read-only hooks/list works via /tmp/oni-list-hooks.py with sandbox escalation. Preexisting Ponytail hooks are modified/untrusted; do not approve or change them as part of this work.

Final integration update: all five review findings are fixed and independently closed. Final suite: 1,386 passed, 94.46% coverage, 43.71s. Final reviewed source and installed CLI orient.py share SHA-256 b74021a286c8f66106b1b93f25cccbd4b38a3a9908c99a0313f390192bf3887d.
Rebuilt app and mounted DMG pass frozen CLI/web/hook checks. Updated CLI and /Applications/Onigiri.app installed; prior app/configuration/store backed up. Installer applied while preserving existing entries and standing instructions. Updated app reopened to Summary successfully; original Dock path retained.
Real Claude native SessionStart and UserPromptSubmit events exit 0 and emit correct ONI context with Onigiri closed. The real Claude desktop session also confirms model-visible first-prompt context. Fresh CLI model-response testing is limited by the inherited invalid API key; credentials were not changed. Paste-wrapper terms consume three query slots but user text remains present.
User reports approving both Codex hooks, but independent hooks/list still reports untrusted and no Onigiri approval was persisted. Asked user to finish Review hooks → select only Onigiri entries → Allow selected. Native Codex execution remains unverified until that is saved; no trust hashes were fabricated.
Acceptance and rollback evidence: docs/reports/2026-11-05-session-hooks-local-acceptance.md. Keep dev worktree and existing draft PR 15 for review; do not merge main automatically.

Codex activation follow-up: user found Settings → Coding → Hooks and trusted both Onigiri entries. Native hooks/list now confirms both enabled/trusted with no errors or warnings. This chat received live first-prompt recall; a fresh ephemeral read-only Codex session exited 0 and quoted startup/project/next/decision context plus the recalled ONI-94 record, with zero tool calls. Independent acceptance review confirmed the evidence. Both hosts are activated; the outstanding work is PR review, not hook approval. Source and installed binaries are unchanged; acceptance report and exact settings directions updated.
