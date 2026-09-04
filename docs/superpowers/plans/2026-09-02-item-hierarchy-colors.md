# Item Hierarchy Colors Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give project, epic, story, and task items distinct, accessible hierarchy accents on every web UI surface where project work appears.

**Architecture:** Add four semantic light/dark color tokens and one reusable kind-class contract to the existing plain CSS. Jinja templates attach trusted `kind-*` modifiers to existing item records; no JavaScript, API, service, model, or database changes are needed. Written kind labels remain present on mixed-kind surfaces so color supplements rather than replaces meaning.

**Tech Stack:** Python 3.12+, FastAPI, Jinja2, plain CSS custom properties, pytest, FastAPI TestClient.

## Global Constraints

- Preserve the fixed `project -> epic -> story -> task` hierarchy and use only `kind-project`, `kind-epic`, `kind-story`, and `kind-task` modifiers.
- Use the exact light colors Project `#2563eb`, Epic `#7c3aed`, Story `#b45309`, Task `#0f766e`.
- Use the exact dark colors Project `#60a5fa`, Epic `#a78bfa`, Story `#fbbf24`, Task `#2dd4bf`.
- Keep all color literals inside the `:root` blocks in `src/onigiri/web/static/app.css`.
- Keep backgrounds neutral and use a four-pixel leading border plus an outlined kind badge.
- Keep the literal kind name on every mixed-kind surface; color must not be the only hierarchy cue.
- Preserve the existing `--accent` focus outline and the existing red/green test-state semantics.
- Add no frontend build step, dependency, JavaScript, API, service, model, or database change.
- Leave notes, goals, charts, navigation, filters, and non-item labels unchanged.

---

### Task 1: Define the semantic kind-color CSS contract

**Files:**
- Modify: `src/onigiri/web/static/app.css:8-36,135-147`
- Test: `tests/test_web_assets.py:54-65`

**Interfaces:**
- Consumes: Existing light/dark `:root` token blocks and `.label` styling in `app.css`.
- Produces: `--kind-project`, `--kind-epic`, `--kind-story`, and `--kind-task` theme tokens; `.kind` and `.kind-badge` neutral fallback; `kind-*` modifiers that set `--kind-color`; `.kind-badge` outline styling.

- [ ] **Step 1: Write the failing CSS-contract test**

Append this test to `tests/test_web_assets.py`:

```python
def test_item_hierarchy_styles_define_theme_tokens_and_fallback() -> None:
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    light, dark = css.split("@media (prefers-color-scheme: dark)", maxsplit=1)

    for name, value in {
        "project": "#2563eb",
        "epic": "#7c3aed",
        "story": "#b45309",
        "task": "#0f766e",
    }.items():
        assert f"--kind-{name}: {value};" in light

    for name, value in {
        "project": "#60a5fa",
        "epic": "#a78bfa",
        "story": "#fbbf24",
        "task": "#2dd4bf",
    }.items():
        assert f"--kind-{name}: {value};" in dark

    assert ".kind,\n.kind-badge {\n  --kind-color: var(--border);\n}" in css
    for name in ("project", "epic", "story", "task"):
        assert f".kind-{name} {{\n  --kind-color: var(--kind-{name});\n}}" in css
    assert ".kind-badge {\n  border: 1px solid var(--kind-color);\n}" in css
```

- [ ] **Step 2: Run the focused test and verify RED**

Run:

```bash
uv run pytest --no-cov -q tests/test_web_assets.py::test_item_hierarchy_styles_define_theme_tokens_and_fallback
```

Expected: FAIL on the first missing `--kind-project` assertion.

- [ ] **Step 3: Add the light and dark semantic tokens**

Add these declarations to the existing light `:root` block, after `--label-bg`:

```css
  --kind-project: #2563eb;
  --kind-epic: #7c3aed;
  --kind-story: #b45309;
  --kind-task: #0f766e;
```

Add the corresponding overrides to the dark `:root` block, after its `--label-bg`:

```css
    --kind-project: #60a5fa;
    --kind-epic: #a78bfa;
    --kind-story: #fbbf24;
    --kind-task: #2dd4bf;
```

- [ ] **Step 4: Add the reusable fallback, modifiers, and badge outline**

Add this block immediately after the existing `.label` rule:

```css
.kind,
.kind-badge {
  --kind-color: var(--border);
}

.kind-project {
  --kind-color: var(--kind-project);
}

.kind-epic {
  --kind-color: var(--kind-epic);
}

.kind-story {
  --kind-color: var(--kind-story);
}

.kind-task {
  --kind-color: var(--kind-task);
}

.kind-badge {
  border: 1px solid var(--kind-color);
}
```

- [ ] **Step 5: Run the focused asset test and the complete asset module**

Run:

```bash
uv run pytest --no-cov -q tests/test_web_assets.py::test_item_hierarchy_styles_define_theme_tokens_and_fallback
uv run pytest --no-cov -q tests/test_web_assets.py
```

Expected: both commands PASS.

- [ ] **Step 6: Commit the CSS contract**

```bash
git add src/onigiri/web/static/app.css tests/test_web_assets.py
git commit -m "feat(web): define item hierarchy colors"
```

---

### Task 2: Apply hierarchy accents to Board and Table

**Files:**
- Modify: `src/onigiri/web/templates/board.html:15-32`
- Modify: `src/onigiri/web/templates/table.html:25-48`
- Modify: `src/onigiri/web/static/app.css:122-129,174-188`
- Test: `tests/test_web_views.py:66-79,311-351`

**Interfaces:**
- Consumes: Task 1's `.kind`, `.kind-badge`, `kind-*` modifiers, and `--kind-color` property.
- Produces: Board cards with a leading accent and written kind badge; Table rows with a leading accent while retaining the existing Kind column.

- [ ] **Step 1: Write the failing Board and Table rendering tests**

Add this test after `test_the_table_renders_everything_unfiltered`:

```python
def test_table_rows_expose_kind_classes_and_keep_written_kinds(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    body = client.get("/table").text

    for slot, kind in (("p", "project"), ("e", "epic"), ("s", "story"), ("t1", "task")):
        link = f'href="/item/{keys[slot]}"'
        opening_row = body.split(link, maxsplit=1)[0].rsplit("<tr", maxsplit=1)[1].split(">", maxsplit=1)[0]
        assert f'class="kind kind-{kind}"' in opening_row
        assert f"<td>{kind}</td>" in body
```

Add this test after `test_the_board_renders_a_column_per_status`:

```python
def test_board_cards_expose_kind_classes_and_written_kind(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    body = client.get("/board").text

    for slot, kind in (("p", "project"), ("e", "epic"), ("s", "story"), ("t1", "task")):
        key = keys[slot]
        assert f'class="card kind kind-{kind}" data-key="{key}"' in body
        card = body.split(f'data-key="{key}"', maxsplit=1)[1].split("</div>", maxsplit=1)[0]
        assert f'class="label kind-badge kind-{kind}">{kind}</span>' in card
```

- [ ] **Step 2: Run both new tests and verify RED**

Run:

```bash
uv run pytest --no-cov -q \
  tests/test_web_views.py::test_table_rows_expose_kind_classes_and_keep_written_kinds \
  tests/test_web_views.py::test_board_cards_expose_kind_classes_and_written_kind
```

Expected: both tests FAIL because neither template emits kind classes yet.

- [ ] **Step 3: Add kind classes and the written kind to Board cards**

Change the card opening tag and insert the kind badge in `board.html`:

```html
          <div class="card kind kind-{{ item.kind }}" data-key="{{ item.key }}">
            <a href="/item/{{ item.key }}">{{ item.key }}</a>
            <span class="label kind-badge kind-{{ item.kind }}">{{ item.kind }}</span>
            {% if item.test_status == "red" %}
              <span class="red" title="test is red">&#9679;</span>
            {% endif %}
```

Leave the title, user labels, status columns, and Sortable script unchanged.

- [ ] **Step 4: Add kind classes to Table rows**

Change the row opening tag inside the `rows` loop in `table.html`:

```html
        <tr class="kind kind-{{ item.kind }}">
```

Keep the existing `<td>{{ item.kind }}</td>` Kind column unchanged.

- [ ] **Step 5: Add Board and Table accent selectors**

Add the Board rule immediately after `.card` and the Table rule after the shared table-cell rule in `app.css`:

```css
.card.kind {
  border-left: 4px solid var(--kind-color);
}

.table tr.kind td:first-child {
  border-left: 4px solid var(--kind-color);
}
```

- [ ] **Step 6: Run the new tests and existing Board/Table regression tests**

Run:

```bash
uv run pytest --no-cov -q \
  tests/test_web_views.py::test_table_rows_expose_kind_classes_and_keep_written_kinds \
  tests/test_web_views.py::test_board_cards_expose_kind_classes_and_written_kind
uv run pytest --no-cov -q tests/test_web_views.py -k "table or board"
```

Expected: both commands PASS, including filtering, ordering, red-test, escaping, and unknown-filter coverage.

- [ ] **Step 7: Commit Board and Table hierarchy cues**

```bash
git add src/onigiri/web/templates/board.html src/onigiri/web/templates/table.html src/onigiri/web/static/app.css tests/test_web_views.py
git commit -m "feat(web): color board and table hierarchy"
```

---

### Task 3: Apply hierarchy accents to Item and Summary, then verify visually

**Files:**
- Modify: `src/onigiri/web/templates/item.html:3-49`
- Modify: `src/onigiri/web/templates/summary.html:6-74`
- Modify: `src/onigiri/web/static/app.css:205-255`
- Test: `tests/test_web_views.py:235-308,460-524`

**Interfaces:**
- Consumes: Task 1's kind-color contract and Task 2's established template class pattern.
- Produces: Kind-accented item headers, child rows, project rows, and mixed summary rows; explicit kind badges on every mixed-kind list.

- [ ] **Step 1: Write the failing Item detail test**

Add this test after `test_the_item_view_shows_children`:

```python
def test_item_view_exposes_header_and_child_kinds(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    body = client.get(f"/item/{keys['s']}").text

    assert '<header class="item-header kind kind-story">' in body
    assert '<span class="label kind-badge kind-story">story</span>' in body
    for slot in ("t1", "t2"):
        link = f'href="/item/{keys[slot]}"'
        opening_row = body.split(link, maxsplit=1)[0].rsplit("<li", maxsplit=1)[1].split(">", maxsplit=1)[0]
        assert 'class="kind kind-task"' in opening_row
        child = body.split(link, maxsplit=1)[1].split("</li>", maxsplit=1)[0]
        assert '<span class="label kind-badge kind-task">task</span>' in child
```

- [ ] **Step 2: Write the failing Summary test**

Add this test after `test_the_summary_shows_every_project`:

```python
def test_summary_exposes_project_and_mixed_item_kinds(
    client: TestClient, store: sqlite3.Connection
) -> None:
    keys = _tree(store)
    items.update_item(store, keys["e"], test_target="tests/t.py::x", test_status="red", at=NOW)
    items.update_item(store, keys["s"], due="2026-08-03", at=NOW)
    items.update_item(store, keys["t1"], status="working", at=NOW)
    body = client.get("/").text

    projects = body.split('class="projects-section"', maxsplit=1)[1].split("</section>", maxsplit=1)[0]
    assert '<li class="kind kind-project">' in projects

    for section_class, key, kind in (
        ("red-section", keys["e"], "epic"),
        ("due-section", keys["s"], "story"),
        ("working-section", keys["t1"], "task"),
    ):
        section = body.split(f'class="{section_class}"', maxsplit=1)[1].split("</section>", maxsplit=1)[0]
        assert f'<li class="kind kind-{kind}">' in section
        assert f'href="/item/{key}"' in section
        assert f'class="label kind-badge kind-{kind}">{kind}</span>' in section
```

- [ ] **Step 3: Run both new tests and verify RED**

Run:

```bash
uv run pytest --no-cov -q \
  tests/test_web_views.py::test_item_view_exposes_header_and_child_kinds \
  tests/test_web_views.py::test_summary_exposes_project_and_mixed_item_kinds
```

Expected: both tests FAIL because Item and Summary emit neither kind surfaces nor kind badges.

- [ ] **Step 4: Add the Item header and child hierarchy markup**

In `item.html`, wrap the existing title and metadata paragraph in this header, changing only the kind label's classes:

```html
  <header class="item-header kind kind-{{ item.kind }}">
    <h1>{{ item.title }}</h1>
    <p>
      <span class="label kind-badge kind-{{ item.kind }}">{{ item.kind }}</span>
      <span class="label">{{ item.status }}</span>
      {% if item.test_target %}
        <span class="label">test: {{ item.test_status }}</span>
      {% endif %}
    </p>
  </header>
```

Change each child list row to include the trusted kind modifier and written kind before the existing status:

```html
        <li class="kind kind-{{ child.kind }}">
          <a href="/item/{{ child.key }}">{{ child.key }}</a>
          {{ child.title }}
          <span class="label kind-badge kind-{{ child.kind }}">{{ child.kind }}</span>
          <span class="label">{{ child.status }}</span>
        </li>
```

- [ ] **Step 5: Add Summary project and mixed-item hierarchy markup**

Change the project row opening tag in `summary.html`:

```html
          <li class="kind kind-project">
```

For each of the `red_items`, `due_items`, and `working_items` loops, use this row and link pattern, preserving the due-date block in the due loop:

```html
          <li class="kind kind-{{ item.kind }}">
            <a href="/item/{{ item.key }}">
              <span class="label">{{ item.key }}</span>
              <span class="label kind-badge kind-{{ item.kind }}">{{ item.kind }}</span>
              {{ item.title }}
            </a>
          </li>
```

The due loop keeps this existing block between the title and closing link:

```html
              {% if item.due %}
                <span class="due-date">{{ item.due }}</span>
              {% endif %}
```

- [ ] **Step 6: Add Item and Summary accent layout styles**

Add these rules after the existing `.project-list li` rule in `app.css`:

```css
.item-list {
  list-style: none;
  padding: 0;
}

.item-header.kind,
.item-children li.kind,
.item-list li.kind,
.project-list li.kind {
  border-left: 4px solid var(--kind-color);
}

.item-header {
  padding-left: 0.75rem;
}

.item-children li.kind,
.item-list li.kind,
.project-list li.kind {
  padding-left: 0.5rem;
}
```

- [ ] **Step 7: Run the new tests and the complete web-view module**

Run:

```bash
uv run pytest --no-cov -q \
  tests/test_web_views.py::test_item_view_exposes_header_and_child_kinds \
  tests/test_web_views.py::test_summary_exposes_project_and_mixed_item_kinds
uv run pytest --no-cov -q tests/test_web_views.py
```

Expected: both commands PASS, including existing HTML-escaping tests.

- [ ] **Step 8: Run full automated verification**

Run:

```bash
uv run pytest -q
git diff --check
```

Expected: the full suite reaches the configured 80% coverage gate with zero failures, and `git diff --check` emits no output.

- [ ] **Step 9: Verify the UI in light, dark, narrow, and desktop modes**

Start the local app from the worktree:

```bash
uv run oni serve --port 8766
```

Open these routes using the existing store:

```text
http://127.0.0.1:8766/
http://127.0.0.1:8766/board
http://127.0.0.1:8766/table
http://127.0.0.1:8766/item/ONI
```

At 375px and 1024px widths, emulate both `prefers-color-scheme: light` and
`prefers-color-scheme: dark`. Confirm all four colors are visually distinct,
kind text is present wherever kinds are mixed, focus rings remain visible,
red-test indicators retain their meaning, and no content shifts or clips.

- [ ] **Step 10: Commit Item and Summary hierarchy cues**

```bash
git add src/onigiri/web/templates/item.html src/onigiri/web/templates/summary.html src/onigiri/web/static/app.css tests/test_web_views.py
git commit -m "feat(web): color item and summary hierarchy"
```
