# Item Hierarchy Colors Design

**Status:** Approved in conversation on 2026-09-02.

## Purpose

Onigiri will make the four project-work levels easy to distinguish wherever an
item appears in the web UI. The treatment must improve scanning without
replacing the written kind, changing information architecture, or introducing
a frontend build step.

The hierarchy remains:

```text
project -> epic -> story -> task
```

## Visual system

Each item kind receives one semantic accent color:

| Kind | Light theme | Dark theme | Family |
| --- | --- | --- | --- |
| Project | `#2563eb` | `#60a5fa` | blue |
| Epic | `#7c3aed` | `#a78bfa` | violet |
| Story | `#b45309` | `#fbbf24` | amber |
| Task | `#0f766e` | `#2dd4bf` | teal |

These values become custom properties in `app.css`, alongside the existing
light and dark theme tokens. Templates never contain color literals.

The primary cue is a four-pixel accent on the leading edge of an item surface.
The secondary cue is an outlined kind badge whose text remains the normal
foreground color. Backgrounds remain neutral. This keeps dense screens calm,
avoids contrast problems caused by tinted cards, and leaves red and green test
status cues semantically distinct.

## Shared kind contract

Rendered item surfaces receive two classes: a shared `kind` class and one
validated modifier named `kind-project`, `kind-epic`, `kind-story`, or
`kind-task`. The modifier sets a local `--kind-color` property; the shared
styles consume it for borders and badge outlines.

The base `kind` class defaults `--kind-color` to the existing neutral border
token. Although the database and service layer already enforce the four-kind
vocabulary, this fallback prevents a missing or unexpected class from making a
surface unreadable.

No JavaScript, API, database, or item-model changes are required. Jinja receives
`item.kind` already and uses it only to select a class from the trusted item-kind
vocabulary.

## Surface behavior

### Board

Every card gets the kind classes and a visible kind badge. The card's existing
one-pixel neutral border remains, with the leading edge replaced by the
four-pixel hierarchy accent. Drag behavior, status columns, test indicators,
labels, and card order do not change.

### Table

Every item row gets the kind classes. The first cell carries the four-pixel
leading accent. The existing Kind column remains the textual cue; no duplicate
badge is added to the table.

### Item detail

The title-and-metadata header becomes an item surface with the leading accent.
The existing kind label becomes an outlined kind badge. Each child row also
gets its own accent and adds the child's written kind beside its existing status
label.

### Summary

Project list rows use the project accent. Due, red-test, and in-progress item
rows receive their own kind accents and written kind badges so mixed hierarchy
levels remain distinguishable. Existing status and test-state language remains
unchanged.

### Other views

Notes, goals, charts, navigation, filters, and non-item labels do not receive
hierarchy colors. The four colors describe project-work kinds only.

## Accessibility and themes

Color is supplementary: every mixed-kind surface retains or gains the literal
kind name. Users who cannot distinguish the colors can still identify the
hierarchy from text and structure.

Light and dark variants are defined independently rather than mechanically
inverted. Borders must remain visible against `--card-bg`, `--bg`, and
`--bg-alt` in both themes. Foreground text continues using `--fg`; hierarchy
colors are not used as small text colors, so the existing text contrast is not
weakened. Focus outlines continue using `--accent` and must not be replaced by
kind styling.

The treatment does not animate, resize on interaction, or alter touch targets.

## Testing

View tests will build the existing project-to-task fixture and assert that:

- board cards expose the correct kind class and written kind;
- table rows expose the correct kind class while retaining the Kind column;
- item detail headers and child rows expose their respective kinds;
- summary item rows and project rows expose the correct kind classes; and
- user-controlled titles remain escaped after the new classes and wrappers are
  added.

The web asset test will assert that all eight light/dark custom properties and
the neutral fallback are present in `app.css`. Existing board movement, status,
red-test, sorting, filtering, and escaping tests remain unchanged and must pass.

Manual verification will render representative project, epic, story, and task
items on Board, Table, item detail, and Summary in both light and dark modes.
The check confirms visible accents, readable labels, preserved focus rings, and
no layout shift at narrow and desktop widths.

## Non-goals

- User-configurable hierarchy palettes.
- Per-project colors or label-driven colors.
- Filled or tinted card backgrounds.
- Icons, shapes, or new typography for hierarchy levels.
- Changes to statuses, labels, drag-and-drop, or database records.
- A general design-system directory or new CSS abstraction layer.
