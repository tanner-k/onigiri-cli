# Documentation foundation

Date: 2026-11-28. Scope: scaffolding authorized in chat; editorial choices below
are implementation assumptions, not claims of Tanner's approval.

## Outcome

A newcomer can find a short QuickStart and two browser walkthrough drafts.
A contributor can extend those drafts and produce a benefit video using a
shared fictional example. The documentation builds locally and in CI. Recording,
learner testing, and public hosting remain later production work.

## Evidence and choices

The checkout has a Python CLI and local browser UI. It has no desktop installer
or browser project-creation flow. README and docs/web.md contain technical
reference material; research and implementation records share the docs directory.

Considered approaches:

1. Linked Markdown only: lowest setup cost, but no integrated preview or search.
2. Markdown with MkDocs: one docs-only dependency, navigation/search, local preview,
   and a strict build. Selected for this scaffold.
3. Custom documentation application or hosted authoring platform: more design and
   account maintenance than this stage needs. Reconsider if publishing needs change.

Keep existing technical references. Exclude internal plans, reports, evaluations,
and contributor production materials from the reader-facing site. Put contributor
materials in docs/maintainers, linked from the repository README.

## Content contract

- Reader home → QuickStart → find your next step → review agent work.
- Helpers prepare a new temporary store with the CLI; learners use browser controls.
- Use one fictional Community workshop project, key DOCS, on port 8876.
- Explain project, epic, story, task, status, evidence, and agent in plain language.
- Drafts say they need learner validation; no fabricated screenshots or video links.
- Video hub contains three benefits, recording prerequisites, and a first storyboard.
- Every learning page states outcome, prerequisites, actions, expected results,
  recovery, and a next step. Templates preserve those requirements.
- Captions and transcripts are planned with recordings; visual meaning is narrated.

## Verification and boundaries

Run setup instructions in a disposable ONIGIRI_HOME; inspect its tree and note;
check browser routes and a refused Done move. Build MkDocs in strict mode, including
broken local targets and anchors. Check all new repository-only links separately.
Run the existing maintained-docs regression check. Review output navigation.

No changes to product behavior, real project fixtures, automatic deployment,
desktop packaging, or claims of measured productivity gains are needed.

## Sources consulted

- [MkDocs getting started](https://www.mkdocs.org/getting-started/): preview/build workflow.
- [MkDocs configuration](https://www.mkdocs.org/user-guide/configuration/): navigation, exclusions, validation.
- [Diátaxis](https://diataxis.fr/): distinguish learning, task help, explanation, and reference.
- [W3C media planning](https://www.w3.org/WAI/media/av/planning/): plan captions and transcripts before recording.
