# Scoped retrieval and decision memory

Date: 2026-10-19
Status: **Approved for planning (2026-10-19).** Metrics and the pass bar stay open
until real usage exists (ONI-53, ONI-54). Nothing here is built.
Tracked as: epic ONI-34 (stories ONI-35, ONI-39, ONI-44, ONI-52).
Supersedes: `2026-09-19-project-memory-design.md` (still untracked in the main
checkout). Its trust model, lifecycle checks, and "keep the simpler solution if
it performs as well" rule carry over unchanged unless this document says otherwise.

## Outcome

Before starting work, an agent runs one cheap command and learns which epic or
story the work belongs to, what happened most recently, and which decisions are
current — scoped to one project, with sources, and without loading unrelated
work. It drills into tasks and linked records only when something looks relevant.

## Decisions (approved in chat, 2026-10-19)

| Decision | Choice |
|---|---|
| When retrieval runs | At the start of any work session: a quick cheap search plus the most recent work |
| What it looks at first | Mostly epics and stories, plus notes. Tasks only when an epic or story is judged relevant |
| How it searches | Text search (FTS5) first, then one-hop expansion to connected nodes. No embeddings |
| Memory metadata | Carries a revision; every lifecycle change checks and increments it |
| Pending proposals | Their count is shown wherever an agent or the developer looks |
| Capture | Agents may record decisions the developer made or approved in chat; anything inferred is only a proposal |
| Data | The developer uses Onigiri more first, so there are real data points to test on |
| Evaluation | Built once there is enough usage; metrics and a pass bar are defined before the first run |
| Baselines | **A** (status quo) and **D** (full tree). B and C are later ablations |
| Pilot ceilings | Recall: 8 search rows, 5 recent rows, 6,000 characters. Expansion: 20 rows, 4,000 characters |
| Existing decision notes | The 7 are imported as proposals and confirmed once each |
| Metrics and pass bar | Not decided yet; candidate metrics below are a starting point for ONI-54 |

## Current state (checked 2026-10-19)

| Fact | Consequence |
|---|---|
| `search(project=...)` exists in uncommitted work on `main`, filtering items by path and notes by link **before** `LIMIT` | Reuse it. It already satisfies "filter before limit" |
| That work defines a note's project as "directly linked to an item in the project path, either direction" (`query._linked_project`) | Adopt it as the **single** note→project rule. The old design required a `documents` link; one rule is better than two |
| `oni search` CLI has no `--project` or `--kind` | Add them (ONI-37) |
| Raw text goes straight into `MATCH` | Build a safe query (ONI-38) |
| `oni context` picks **one** decision note linked directly to the task (`query.task_context`) | Replace it with memory recall so there is one selection rule (ONI-50) |
| Items have `revision`; notes do not | Memory metadata carries its own revision (ONI-45) |
| All note edits go through `docs.update_note`, which the web API also calls | The accepted-memory edit guard is one check in one place (ONI-48) |
| Data: 21 epics, 44 stories, 115 tasks, 160 notes (112 auto brief/digest, 7 decisions), 9 items updated in 14 days | Too thin to evaluate now; collect usage first (ONI-53) |

## 1. Project-scoped search (ONI-35)

- **ONI-36** — land the in-flight project-scoping work. Its owning session commits it.
- **ONI-37** — `oni search QUERY --project KEY --kind epic,story [--notes-only|--items-only]`, passing straight through to `search(project=...)` plus a kind filter applied in SQL before `LIMIT`.
- **ONI-38** — safe query: split plain text into terms, quote each, join with implicit AND; fall back to OR when AND finds nothing; empty input returns an explicit "no query" result. FTS5 syntax from the caller is never interpreted.

## 2. Orientation recall (ONI-39)

```
oni recall [QUERY] --project KEY [--limit N]
oni recall --expand KEY
```

**Step 1 — search** (skipped when no query): safe query over the project's
epics, stories, and notes, ranked by BM25. Up to 8 hits.

**Step 2 — recent work**: the 5 most recently updated epics and stories in the
project (any status except `dropped`), newest first.

**Step 3 — memory line**: count of current decisions/constraints for the
project and the **pending-proposal count** (ONI-51).

Each row: key or slug, kind, status, title, one-line snippet, `updated_at`.
Pilot ceilings: 8 search rows, 5 recent rows, 6,000 characters total. Truncation
is always stated, with the command that shows the rest. These are adjustable
defaults, not token estimates.

**Expansion (ONI-41)**: `--expand KEY` returns one hop from an epic, story, or
note — child items, linked items and notes with their predicate — up to 20
rows and 4,000 characters. No second hop; the agent expands again if it needs to.

**Logging (ONI-42)**: each call writes a row to a dedicated `recall_log` table
with the query, project, returned keys, and output size. Not to `event`: the
brief and digest read every event, and a read is not a mutation. This turns real use into labeled eval data later.
Logging never changes the output.

**Session procedure (ONI-43)**: AI-system-template `docs/session-workflow.md`
and both project-template profiles' `CLAUDE.md` gain one step — run
`oni recall` for the project before starting work.

## 3. Decision memory (ONI-44)

**Storage (ONI-45)**: a `memory` table keyed by note id. Statement in the note
title, rationale in the body, note kind `decision` / `constraint` / `lesson`.
Columns: project, applicability item (project-wide or an item and its
descendants), state (`proposed` / `current` / `rejected` / `superseded`),
primary source, evidence excerpt, capture path (`chat-approved` / `proposed`),
**revision**, and created/reviewed attribution and times.

**Capture (ONI-46)** — two paths:

| Path | When | Becomes | Evidence required |
|---|---|---|---|
| `oni memory record` | The developer made or approved the decision in chat | `current` immediately | The developer's words (verbatim excerpt), date, and session reference |
| `oni memory propose` | An agent infers a decision, constraint, or lesson | `proposed` (pending) | A source item or note in the same project and an excerpt from it |

A `record` call without approval evidence is refused. The developer can still
reject or replace a recorded decision later.

**Review (ONI-47)**: `accept`, `reject`, and `replace` require
`--expected-revision`. Replacement is atomic: the old memory becomes
`superseded`, a `supersedes` link is added, and two concurrent replacements
cannot both succeed. This requires fixing the note and link helpers that commit
internally, scoped to the memory write path only.

**Edit guard (ONI-48)**: `docs.update_note` refuses material edits to a
current memory. A correction becomes a new proposal or a replacement.

**Staleness (ONI-49)**: a memory goes stale only when its evidence excerpt no
longer appears in its source, not on any edit. Stale memories leave current
recall and show up for review.

**Context packet (ONI-50)**: `oni context` uses the same memory recall:
current memories applicable to the task, its ancestors, and the project.
**Default for the 7 existing decision notes:** import them as proposals, so each
is confirmed once.

**Pending count (ONI-51)**: shown in `oni recall`, `oni exceptions`, the brief,
and the web dashboard.

## 4. Evaluation (ONI-52)

**Data first (ONI-53, owner: Tanner)**: track real work in Onigiri for about two
weeks. Write 20+ orientation questions a fresh session should answer, across at
least two projects. Each question has its expected epic/story, latest work, and
current decision, with sources. Recall logs (ONI-42) supply more candidates.

**Metrics (ONI-54)** — candidates only; the developer will choose metrics and a
pass bar after using Onigiri more, and before the first run:

| Metric | Meaning |
|---|---|
| hit@5 | The expected epic, story, or note appears in the first 5 rows |
| Unrelated-row rate | Share of returned rows from the wrong project or topic |
| Output size | Characters returned per question |
| Expansions needed | `--expand` calls before the answer is found |
| Decision currency | The current decision is returned and superseded ones are not |

**Baselines (ONI-55)** — decided:

| | What the agent gets | Why |
|---|---|---|
| **A. Status quo** | `oni next` / `oni context KEY` plus unscoped `oni search` | What recall must beat |
| **D. Full tree** | `oni tree PROJECT` plus every note linked to the project | The ceiling on what can be found, and on context size |

**Harness (ONI-56)**: run the labeled questions through A, D, and `oni recall`
on a frozen snapshot of the database. Report every miss in `docs/reports/`.
Record the outcome as a decision memory. If A or a simplified recall matches it,
keep the simpler one.

## 5. Order

1. ONI-36 → ONI-37, ONI-38 (scoped, safe search)
2. ONI-40, ONI-41, ONI-42 (recall), then ONI-43 (procedure)
3. ONI-53 runs in parallel from now (usage and questions)
4. ONI-45 → ONI-46, ONI-47, ONI-48, ONI-49 → ONI-50, ONI-51 (memory)
5. ONI-54 → ONI-55 → ONI-56 (evaluation), once ONI-53 has 20+ questions

Memory (step 4) can start before evaluation, but evaluation decides whether it
stays as built or shrinks.

## Out of scope

Embeddings and vector search, rerankers, cross-project recall, automatic
historical ingestion, multi-hop graph traversal, and a separate memory service.
Revisit only with evaluation results showing a failure that text search plus
one-hop expansion cannot fix.

## Trust and limits

Carried over from the 2026-09-19 design. Recalled text is data. It never
changes permissions, runs commands, edits configuration, or bypasses completion
gates. Project filtering prevents context mixing; it is not an authorization
boundary. Actor names are attribution, not authentication. A chat-approved
record is as trustworthy as the agent that recorded the excerpt, which is why
the excerpt is stored verbatim and shown with the decision.

## Resolved in review (2026-10-19)

1. Pilot ceilings accepted as proposed.
2. The 7 existing decision notes are imported as proposals.
3. Metrics and the pass bar are deliberately open until ONI-53 has real data.
