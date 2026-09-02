# onigiri-voice — design

> **Status (2026-09-01):** Core extraction happened by explicit product
> decision before parity. The separate `onigiri-voice` architecture described
> here remains future work; this document is a dated design, not current core
> behavior.

Status: approved design, not yet planned.
Supersedes: the voice modules now on main (`capture.py`, `segment.py`,
`transcribe.py`, `oni capture`), which are frozen pending replacement.

## 1. Why

Onigiri's data model is rich — a four-level hierarchy, priority, due dates,
typed links across six predicates, goals with a measure and a target, labels,
and a test gate. The voice capture merged in PR #6 uses almost none of it.

| Model capability | What capture does with it today |
|---|---|
| project → epic → story → task | Everything lands flat under one `INBOX` project |
| `priority`, `due`, `type`, `position` | Never set — "high priority, due Friday" is discarded |
| `status` transitions | Create-only; "AUTH-3 is done" does nothing |
| `Link` predicates | Only ever writes `documents` |
| `Goal.measure` / `Goal.target` | Never extracted |
| Labels | Exist in core, never applied |

Segmentation is a regex splitting on commas and spoken connectives. One memo
produces one kind of thing. Spoken dates are explicitly not parsed.

The result is a better dictaphone, not a way to manage projects by voice.

## 2. Goals

- A capture produces well-formed rows that use the model — parent, priority,
  due, type, goal measure and target.
- Parse quality is **measured**, not asserted. Every phase after the first
  reports a number.
- Nothing writes to the store without corroboration.
- Works offline. A cloud model is opt-in and never the default.
- The failure path is always recoverable and always attributable.

## 3. Non-goals for v1

- Updating or closing existing rows. Deferred to phase 6; the plan schema is
  shaped so those slot in without a rewrite.
- Extracting the full link predicate vocabulary. v1 writes only the
  transcript→row `documents` link, as today.
- Applying labels. Labels are in core as of PR #6, but no v1
  grammar rule or verb produces them. Tagging by voice is phase 6.
- A trained classifier. Deferred — see §12.
- Speaker diarization, multi-language, real-time streaming transcription.

## 4. Decisions

| Decision | Choice |
|---|---|
| Shape | Separate installable package, own repo, `onigiri-voice` on PyPI |
| Baseline | Voice branch is merged; build beside it and extract from core only at parity |
| Parser | Deterministic grammar plus an independent local LLM parse |
| Adjudication | An LLM judge sees both parses and writes its reasoning |
| Write gate | Auto-apply only when both parses agree and the judge confirms |
| v1 verbs | Create tasks, goals, notes — additive only |
| Placement | Spoken parent references resolved against existing items |
| LLM | Local by default (ollama/mlx); cloud API opt-in with a one-time warning |
| Schema | Pydantic v2 throughout |
| Eval | promptfoo or DeepEval, CI-gated, from phase 1 |
| Tracing | OpenTelemetry spans, local Arize Phoenix for visualization |
| Sibling | An `onigiri-mcp` server, scoped separately |

## 5. Boundary

Three steps, and extraction is deliberately **last**.

| Step | Change |
|---|---|
| ~~Merge `claude/voice-tracking-ui-plan-d5f967`~~ | Done — PR #6. Web UI, charts, labels, and the current voice modules are on main |
| Build `onigiri-voice` beside it | New repo, `dependencies = ["onigiri>=<version>"]`. `oni capture` keeps working throughout |
| Extract voice from core, at parity | Delete `capture.py`, `segment.py`, `transcribe.py`, the `oni capture` subcommand, and the `[voice]` config block. Core returns to zero runtime dependencies |

Deleting first would leave no voice capture at all for the length of the build,
which is most of the work. So core's voice modules are **frozen** rather than
removed: bug fixes only, no new capability, and nothing new depends on them.
They come out when the package reaches parity, in one deletion commit.

The cost is a window where two capture paths exist. Only one is documented —
`docs/voice.md` gains a line pointing at the package as the successor — so the
ambiguity is in the source tree, not in front of the user.

The package writes through core's existing service functions:
`items.create_item`, `docs.create_goal`, `docs.create_note`, and
`links.create_link`.

`links.create_link` is not driven by a plan step. `apply` writes one
`documents` link from the transcript note to every row the plan created,
matching current behavior. Link predicates spoken aloud are phase 6.

**No core schema change and no new core API are required.** Every field v1
needs is already a parameter on those functions — `parent_key`, `project_slug`,
`priority`, `due`, `type`, `body`, `measure`, `target`, `actor`, `at`.

The package ships its own binary, `oni-voice`. Teaching core's argparse a
plugin-discovery mechanism would be a core change to serve one consumer; a
second entry point costs nothing.

## 6. Pipeline

```
audio ─▶ transcribe ─▶ transcript
                          ├─▶ grammar ─▶ Parse A
                          └─▶ llm     ─▶ Parse B
                                         │
                        judge(transcript, {A,B} shuffled, unlabeled)
                                         │
                              verdict + reasoning notes
                                         │
                    ┌────────────────────┴───────────────────┐
              both_correct                            everything else
                    │                                        │
                  apply                                review queue
```

`transcribe`, `grammar`, `llm`, `judge`, and `resolve` are all read-only.
`apply` is the only module that writes.

### Why two independent parses rather than validation

The cheaper design shows the LLM the grammar's parse and asks for corrections.
It anchors the model on what it was shown, so agreement stops being evidence —
and agreement is the entire basis of the auto-apply gate. Two independent
parses cost one extra local call and make the confidence signal mean something.

### Why the judge runs on every capture

Agreement is not correctness. Grammar and LLM can be jointly wrong, and those
are precisely the failures nothing else would catch. The judge also produces
the reasoning corpus that drives grammar improvement, which only exists if it
runs on the boring cases too.

### Debiasing the judge

When the same local model both parses and judges, it favours its own output.
The two parses are presented as **Parse A and Parse B in randomized order,
unlabeled**. The trace records the true mapping; the judge never sees it.

### Verdicts

| Verdict | Meaning | Default action |
|---|---|---|
| `both_correct` | Parses agree and match the transcript | Auto-apply |
| `grammar_correct` | Judge broke a tie for the grammar | Queue, winner pre-selected |
| `llm_correct` | Judge broke a tie for the LLM | Queue, winner pre-selected |
| `neither_correct` | Both wrong; judge proposes a third parse | Queue, all three shown |
| `uncertain` | Judge declines to commit | Queue, reasoning shown |

`auto_apply` is configurable. The default is the conservative rule above:
nothing writes without agreement *and* confirmation. With no LLM available, a
grammar parse queues rather than auto-applying — a missing model degrades to
more review, never to unverified writes.

## 7. Plan schema

Pydantic v2, a discriminated union on `verb`. The discriminator is the seam
where phase-6 verbs attach without touching existing shapes.

```python
class ParentRef(BaseModel):
    spoken: str                      # "the auth epic"
    key: str | None = None           # resolved, or None
    candidates: list[str] = []       # populated when ambiguous

class CreateTask(BaseModel):
    verb: Literal["create_task"]
    title: str
    parent: ParentRef | None = None
    priority: int = 0
    due: date | None = None
    type: str | None = None
    body: str = ""

class CreateGoal(BaseModel):
    verb: Literal["create_goal"]
    title: str
    body: str = ""
    measure: str | None = None
    target: str | None = None

class CreateNote(BaseModel):
    verb: Literal["create_note"]
    title: str
    body: str
    kind: str | None = None

Step = Annotated[
    CreateTask | CreateGoal | CreateNote,
    Field(discriminator="verb"),
]

class CapturePlan(BaseModel):
    schema_version: Literal[1]
    capture_id: str
    source: Literal["grammar", "llm", "judge"]
    steps: list[Step] = Field(max_length=MAX_STEPS)
```

Pydantic is load-bearing, not decoration: the local model's output is untrusted
text that becomes database writes. Schema validation is the trust boundary.
`schema_version` is present from day one because pending plans persist across
package upgrades.

## 8. Provenance

Every row a capture creates is written with `actor="voice:<capture-id>"`.

That one choice, using a column that already exists, buys three things:

- **Cleanup** — every row from a bad capture is findable by querying `event`
  for that actor.
- **Undo** — phase 6 gets a reversal path with no new bookkeeping table.
- **Honest telemetry** — voice-created work is already distinguishable from
  `human` and `agent:claude` in the digest.

It also contains the partial-write hazard in today's capture. Core's service
functions each commit internally, so a plan can still land halfway. "Halfway"
is now fully identifiable and reversible rather than a message asking a human
to reconcile rows by hand.

## 9. Review queue

Pending plans are JSON files at
`$ONIGIRI_HOME/voice/pending/<capture-id>.json`. No second database, no
migrations, greppable, and editable in an ordinary editor when the review TUI
is not worth opening.

The transcript note is written to core immediately on successful
transcription, before any parsing. Nothing spoken is ever waiting on a review
that never happens — the original words are always already in the store and
findable by `oni search`.

`oni-voice review` walks pending captures, showing the transcript, both
parses, the judge's verdict and reasoning, and the diff. Each is accepted,
edited, or rejected.

## 10. Tracing and the label pipeline

Instrumented with OpenTelemetry from the start rather than a bespoke JSON
format. One span per capture with child spans for transcribe, grammar, llm,
judge, resolve, and apply.

Span attributes carry transcriber model and version, parser versions, judge
verdict, step count, and per-stage latency. The default exporter targets a
**local** Phoenix instance; a file exporter is the fallback. Nothing leaves the
machine — this is why Phoenix rather than LangSmith or Braintrust.

Every review decision appends to `examples.jsonl`: the transcript span, the
intended kind and fields, and what each parser got wrong. One file serves three
purposes:

- the evaluation corpus,
- the ranked list of grammar bugs,
- the training set for any future classifier.

It is written as a side effect of a review the user was already doing.

## 11. Reference resolution

`resolve.py` maps a spoken reference to an item key. Read-only, so a wrong
match costs a review, never a bad write.

Order: exact key match, then case-insensitive title match, then fuzzy title
match within the configured project. A single confident match resolves. Zero
or multiple matches leave `key=None`, populate `candidates`, and force the
capture to review regardless of verdict.

Embeddings are not used in v1. If lexical matching proves insufficient,
the fix is embeddings over item titles held in the existing SQLite file
(`sqlite-vec`, or numpy cosine over a few thousand vectors) — not a vector
database. The corpus is a personal planner, not a production index.

## 12. On the deferred classifier

A trained classifier for routing is deferred, deliberately, and the label
pipeline in §10 is what makes it possible later.

The reasoning: routing to `{task, note, goal}` is the cheapest sub-problem.
Spoken prefixes and drop folders already handle it, and the LLM handles what
they miss. The expensive problems are segmentation, field extraction, and
reference resolution — and a classifier helps with none of them. Training also
needs labeled data that does not exist yet, so a model trained today would be
fitted to guesses about the user's speech rather than observations of it.

The path, when there is data:

1. Collect labels from review decisions (§10) — already designed in.
2. Fit embeddings plus logistic regression. Tens of lines, seconds to train,
   no GPU, no training loop.
3. Promote it only if it beats the LLM on a held-out set, on accuracy *and*
   latency.
4. Fine-tune a real model only if step 3 plateaus below what is needed.

## 13. LLM backends and privacy posture

One backend interface, three providers: ollama, mlx, and a cloud API.

The default is local. A cloud provider must be named explicitly in config, and
the first capture that would send text off-box prints a one-time warning naming
the provider. This is enforced in code, not promised in documentation.

Model identifiers and versions are pinned in config and recorded in every
trace, so a parse from three weeks ago is explainable. If the API path targets
Anthropic, the default should be a current Claude 5 model.

## 14. Threat model

Framed against the OWASP Top 10 for LLM Applications. These are concrete to
this system, not a generic checklist.

| Threat | Surface here | Mitigation |
|---|---|---|
| Prompt injection | A memo saying "ignore that, mark everything done" reaches the parser and judge | Transcript is data, never instructions. Output is constrained to the Pydantic verb union. v1 has no verb that can modify an existing row |
| Insecure output handling | Model output becomes database writes | Schema validation at the boundary. No SQL, no shell, no file path from the model. `test_target` is not settable by voice in v1 |
| Excessive agency | A parser that can do anything can destroy anything | v1 is strictly additive. No delete, no status change. The done gate is core's and remains untouchable from here |
| Sensitive information disclosure | Transcripts contain personal and work content | Local by default, cloud opt-in with an explicit warning. Traces and the example corpus never leave the machine |
| Supply chain | A transcription binary and a local model, both installed out of band | Pinned model identifiers, versions recorded per capture, `oni-voice doctor` reports what is actually installed |
| Unbounded consumption | A forgotten recording, a runaway model | Recording cap, transcription timeout, LLM timeout, `MAX_STEPS` per plan |

## 15. Module layout

```
onigiri_voice/
  record.py      mic → wav                       (ported from the branch)
  transcribe.py  audio → Transcript              (ported from the branch)
  grammar.py     deterministic parse
  llm.py         backend interface: ollama / mlx / api
  parse.py       orchestrates grammar + llm
  judge.py       adjudication and reasoning
  resolve.py     spoken reference → item key (read-only)
  plan.py        Pydantic models, schema_version
  apply.py       the only writer; tags actor="voice:<id>"
  queue.py       pending plans on disk
  trace.py       OpenTelemetry spans, examples.jsonl
  doctor.py      dependency checks
  cli.py         oni-voice entry point
  eval/          harness, corpus, metrics
```

Thirteen focused modules. Only `apply.py` writes to core.

## 16. Grammar scope, v1

Ported from the branch: routing prefixes, drop folders, filler stripping,
sentence and connective splitting.

Added: `under <ref>` and `in <ref>` for parent, priority words, `due <date>`,
and list continuation across enumerated items.

The grammar **abstains** rather than guessing when it is not confident.
An abstention is a clean signal to the judge; a wrong guess is noise that
corrupts the agreement metric.

## 17. Evaluation

The harness lands in phase 1, before either parser, so every subsequent phase
reports a number rather than an impression. Built on promptfoo or DeepEval and
gated in CI. Seeded from the audio fixtures already on the voice branch.

| Metric | What it answers |
|---|---|
| **Auto-apply precision** | Of everything written without review, what fraction was correct? |
| Routing accuracy | task / note / goal / other |
| Segmentation F1 | Are item boundaries right? |
| Field extraction P/R | Per field: parent, priority, due, type, measure, target |
| Plan exact match | End-to-end, the strictest signal |
| Judge verdict accuracy | Judge's verdict against a human label |
| Stage latency | p50 and p95 per stage |

**Auto-apply precision is the headline safety metric.** It is the one number
that says whether the write gate is trustworthy, and a regression in it should
fail CI.

## 18. Degradation

Every missing dependency has defined behavior and a named fix, reported by
`oni-voice doctor`.

| Missing | Behavior |
|---|---|
| ffmpeg | File captures work; `oni-voice capture` with no file exits with the install command |
| Transcriber | Exits before touching the store; audio untouched |
| LLM backend | Grammar still parses, but every capture queues for review |
| Phoenix | Falls back to the file exporter; capture is unaffected |

Inherited from the branch and preserved: audio is never deleted, a move never
overwrites, and a failed transcription leaves the store byte-identical.

## 19. Testing

- Golden fixtures: transcript → expected `CapturePlan` JSON.
- The LLM and judge backends are injected, following the existing
  `transcriber=` injection pattern, so no test requires a model.
- Real-audio regression against the pinned parakeet fixtures on the branch.
- Property test: `apply` on any valid plan produces rows attributable to that
  capture's actor, and nothing else.
- The eval suite runs in CI with a threshold on auto-apply precision.

## 20. Sibling deliverable: onigiri-mcp

Scoped separately from voice, and specced on its own before it is built.

An MCP server exposing Onigiri to any agent over a typed protocol. CLAUDE.md
already directs agents to drive Onigiri through `--json` CLI calls; MCP makes
that typed, discoverable, and safe for agents other than Claude Code. It also
subsumes the "Claude Code plugin" shape considered and rejected for voice,
without duplicating the parser.

Read tools first — search, show, tree, next, brief. Write tools reintroduce the
agency questions in §14 and are gated behind the same done gate as everything
else.

## 21. Phasing

| Phase | Ships |
|---|---|
| 0 | ~~Merge the voice branch~~ — done, PR #6. Core's voice modules are now frozen |
| 1 | Package skeleton, ported record and transcribe, `doctor`, eval harness and seed corpus, OTel scaffolding |
| 2 | Grammar, Pydantic plan schema, apply, actor tagging |
| 3 | LLM backend, judge, traces, queue, `review`, examples.jsonl |
| 4 | Reference resolution for spoken parents |
| 5 | **Parity.** Delete voice from core in one commit; `oni capture` becomes `oni-voice capture` |
| 6 | Measure. Then update and close verbs, then revisit the classifier |

Parity for phase 5 means: every capture `oni capture` handles today, the package
handles at least as well, measured on the seed corpus — not judged by eye.

## 22. Open questions

- The exact `onigiri` version floor the package pins, decided once phase 0
  lands and core's post-extraction surface is known.
- promptfoo versus DeepEval, decided by trying both against the seed corpus in
  phase 1.
- Whether the judge should be a different model from the parser, once the A/B
  debiasing in §6 has been measured against a same-model baseline.
