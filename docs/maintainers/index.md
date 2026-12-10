# Contributing documentation

This is the production workspace for the documentation. Start readers at
[the documentation home](../index.md). These maintainer pages are excluded from
the reader site; work status stays in Onigiri.

## Preview and build

From the repository root, with uv installed:

```sh
uv run --with-requirements requirements-docs.txt mkdocs serve --dev-addr 127.0.0.1:8000
```

Open <http://127.0.0.1:8000/>. This previews documentation; the practice application
uses port **8876**. Both can run together. Before submitting:

```sh
uv run --with-requirements requirements-docs.txt mkdocs build --strict
git diff --check
```

MkDocs builds `site/`, which is ignored by Git. Its strict build checks navigation,
local page targets, and anchors. It does not check external URLs, prove the UI
instructions work, or validate pages excluded from the site. CI runs the build.
The docs tool is pinned separately from application dependencies; transitive docs
dependencies are resolved by uv, not locked in `uv.lock`.

## Where content belongs

| Content | Location | Purpose |
| --- | --- | --- |
| First success | `docs/quickstart.md` | Short browser introduction after helper setup |
| Guided learning | `docs/tutorials/` | A repeatable outcome in the shared example |
| Task help | `docs/how-to/` | Setup and recovery without a long lesson |
| Explanations | `docs/explanation/` | Plain meanings and reasons |
| Technical reference | Existing root `docs/*.md` and `README.md` | Detailed current behavior; linked from the site |
| Benefit videos | `docs/videos/` | Briefs, scripts, and eventually media companion pages |
| Contribution templates | [Templates](templates/tutorial.md) | Repeatable authoring starting points |
| Research and implementation history | Existing `reports/`, `superpowers/`, `plans/`, `specs/`, `eval/` | Repository records; excluded from the site |

New reader pages need a relative link from another page and an entry in
`mkdocs.yml`. Do not put private notes into reader pages. The site includes files
unless an exclusion matches; review exclusions before publishing.

This separation follows [Diátaxis](https://diataxis.fr/): tutorials teach through
practice; how-to pages solve a task; explanation gives context; reference supplies
precise facts. Use the form the reader needs.

## Write and review a page

1. Choose one observable result. Copy the [tutorial template](templates/tutorial.md)
   or [QuickStart template](templates/quickstart.md).
2. Run [practice setup](../how-to/prepare-demo.md). Use the same names and keys in
   prose, screenshots, and recordings. Repeat from a fresh store for final checks.
3. Use exact visible labels. Explain “agent” once; keep CLI details on helper pages.
   Each numbered action needs an expected result and a way to recover.
4. Compare each step with the running app. Record the checkout commit, platform,
   date, and result. A source inspection alone does not qualify as learner testing.
5. Have someone unfamiliar with Onigiri try it without coaching. Record where they
   hesitate or need help, revise, and retry the affected steps.
6. Build the site, check links and keyboard navigation, then request editorial review.

Suggested editorial states: **draft → behavior checked → learner checked → ready**.
Use these descriptions in the page's review note or tracked task; they are not new
Onigiri status values. A video also needs **scripted → recorded → captioned → reviewed**.
Never label a script as a recording or publish an empty media player.

## Quality bar

- One H1, descriptive headings and links, short sentences, no unexplained jargon.
- Text steps work without screenshots. Images have useful alt text; don't use color
  alone to communicate status. Screenshots show real current UI with fictional data.
- Every command was run in an isolated store; every browser action was checked.
- Record limitations plainly. No invented installer, automatic agent execution,
  benchmark, testimonial, or unsupported time-saving claim.
- Videos include corrected captions and a transcript. Narrate meaningful visual
  changes; keep music optional and speech clear. See
  [W3C media planning](https://www.w3.org/WAI/media/av/planning/).
- Update the related pages and videos when labels, setup, status, claims, or evidence
  behavior change. Run this review before each release, not only on a calendar.

## Production sequence and effort

These are planning estimates, not delivery commitments. Work is tracked under
ONI-137: ONI-172 (foundation), ONI-173 (drafts), ONI-174 (reader trials/first recording),
and ONI-175 (Tanner's review). The existing distribution task ONI-138 remains separate.

| Next outcome | Suggested role | Initial effort estimate | Evidence to retain |
| --- | --- | --- | --- |
| Confirm the learning path with two nontechnical readers | Writer/facilitator | 2–4 hours including revisions | Uncoached completion, observed confusion, fixes |
| Capture the checked UI | Writer or product helper | 1–2 hours | Commit, demo setup, image descriptions |
| Record the first 90-second benefit video | Writer + narrator/editor; one person can do both | Half to one working day | Video, corrected captions, transcript, reviewed result |
| Prepare the other two clips | Same producer | Half to one day each | Each benefit visibly demonstrated |
| Publish a reviewed documentation snapshot | Maintainer | 1–2 hours after host choice | Strict build, deployed link/keyboard/search check |

Measure whether readers can find DOCS-3, explain the story outcome, and locate the
unconfirmed venue in the handoff without help. Record completion and help requests;
do not convert a small trial into a marketing percentage.

## Assets and hosting

Use [video production instructions](../videos/index.md) and the
[video template](templates/video.md). Store small final screenshots under
`docs/assets/images/` when real captures exist. Name assets by topic and revision;
use the video guide's transcript and caption paths and link them from the companion page. Keep raw recording
projects and large video masters outside Git. A future release should record the
approved playback URL, version, duration, and caption/transcript links together.

No domain, video host, or public deployment is configured. The built `site/` can
be served by a static host. For a first release, choose a host already available to
the project; verify repository visibility, set `site_url` to the actual URL, and
review exactly which pages will be published. Keep the loopback Onigiri application
separate from the documentation host. See [MkDocs deployment options](https://www.mkdocs.org/user-guide/deploying-your-docs/).

The [verification record](verification.md) distinguishes checks already performed
from reader trials and media production still ahead.
