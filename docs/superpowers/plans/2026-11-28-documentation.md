# Documentation Foundation Implementation Plan

> For agentic workers: execute inline with one content subagent, as requested.
> Onigiri owns task status; this file describes the work and its checks.

**Goal:** Set up maintainable QuickStart, nontechnical tutorials, and benefit-video scaffolding.

**Architecture:** Markdown remains the source. MkDocs builds a selected reader site;
repository-only contributor pages hold the production workflow and templates.

**Tech stack:** Existing Python/uv/Onigiri CLI; MkDocs 1.6.1 with its bundled theme.

## Global constraints

- No product behavior changes or real-store sample data.
- Use one content subagent; root owns tracking, integration, and verification.
- Current CLI/browser behavior is the source of truth; no desktop installation promise.
- Draft content is explicitly pending learner validation and media recording.
- Leave unrelated working-tree files untouched; no automatic public deployment.

## 1. Foundation (ONI-172)

Create docs/index.md, docs/how-to/prepare-demo.md, docs/how-to/troubleshooting.md,
docs/explanation/concepts.md, docs/maintainers/index.md, and reusable templates in
docs/maintainers/templates. Add mkdocs.yml and requirements-docs.txt; link the
entry points from README.md and add a strict docs build to CI.

The demo instructions create DOCS and DOCS-1 through DOCS-5 in a newly allocated
temporary directory, plus invitation-handoff linked to DOCS-4. Setup assigns
agent:demo only to fictional activity. No existing store is copied.

Verification: run the documented shell block, inspect the resulting CLI tree,
serve it on loopback port 8876, and check the page labels and refusal of an
unverified Done transition. Stop the server after checking.

## 2. Learning and video drafts (ONI-173)

Delegate docs/quickstart.md, docs/tutorials/index.md, two tutorial pages,
docs/videos/index.md, and docs/videos/find-your-next-step.md to the content agent.
Each page consumes the shared demo contract above. Root reviews for factual
accuracy, relative links, plain language, and visible outcomes.

Verification: compare every action to current templates/routes and the running
fixture; check video labels distinguish planned, scripted, and recorded work.

## 3. Integrate and verify

Run from repository root:

```sh
uv run --with-requirements requirements-docs.txt mkdocs build --strict
uv run pytest tests/test_docs.py::test_maintained_docs_show_goal_addresses_and_typed_cli_refs --no-cov
git diff --check
```

Expected: strict build exits 0 with no missing local targets or anchor warnings;
the maintained-docs test passes; diff check is clean. Inspect generated navigation,
search index and exclusion of internal records. Validate contributor Markdown
links separately because those pages are intentionally excluded from the site.

Record exact results in docs/maintainers/verification.md and Onigiri, then release
claims. ONI-174 (reader testing and recording) and ONI-175 (Tanner review) remain
open; completing this scaffold does not imply a finished public documentation release.
