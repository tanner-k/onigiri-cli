// Shared page behaviour. Loaded by base.html on every view: the toast, the
// board's drag handling, the note and goal editors, and the chart theme/render
// pass.
//
// The toast is how the server's refusals reach the user. A refused move has
// to be visible: a card left sitting in Done while the database says backlog
// is the two-sources-of-truth failure this whole project exists to avoid.

/**
 * Show a message to the user.
 *
 * @param {string} message  Text to show. Set as textContent, never innerHTML —
 *                          it carries server error text that quotes task titles.
 * @param {number} ms       How long to leave it up.
 */
function toast(message, ms = 6000) {
  const element = document.getElementById("toast");
  if (!element) return;
  element.textContent = message;
  element.hidden = false;
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => {
    element.hidden = true;
  }, ms);
}

// Conflicts refresh the board's revisions. Keep the explanation visible after
// that refresh; if storage is unavailable, leave the reverted board in place.
document.addEventListener("DOMContentLoaded", () => {
  try {
    const message = sessionStorage.getItem("onigiri-board-notice");
    sessionStorage.removeItem("onigiri-board-notice");
    if (message) toast(message, 12000);
  } catch (_) {
    // A notification must not prevent the rest of the app from loading.
  }
});

/** Submit an editor payload and report its saved or refused state. */
async function save(url, payload, networkMessage) {
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (error) {
    toast(networkMessage);
    return;
  }

  if (response.ok) {
    toast("Saved.");
    return;
  }

  let message = `Save failed (${response.status}).`;
  try {
    const body = await response.json();
    if (body && body.error) message = body.error;
  } catch (error) {
    // Keep the status-based message for non-JSON responses.
  }
  toast(message);
}

// The board: one Sortable per column, sharing a group so cards cross
// columns. On drop, POST the move; on anything but 200 (network failure or
// the Done gate's 409), put the card back where it came from. A card sitting
// in a column the database disagrees with is the two-sources-of-truth
// failure this whole project exists to avoid — so the snap-back on refusal
// is not a nicety, it is the point.
const initializedPageElements = new WeakSet();
function initBoards(root) {
  const boards = root.querySelectorAll(".board");
  if (!boards.length || typeof Sortable === "undefined") return;

  /**
   * The `data-key` of a card element, or null for anything else (a column
   * header, or "no sibling" at the top/bottom of the list).
   *
   * @param {Element|null} el
   * @returns {string|null}
   */
  function cardKey(el) {
    return el && el.classList.contains("card") ? el.dataset.key : null;
  }

  /**
   * Put a dragged card back where Sortable found it. Sortable already moved
   * the element in the DOM by the time onEnd fires, so undoing a refused
   * move means re-inserting it at its original index in its original list.
   *
   * For a same-column drag the item is still among `evt.from.children` at
   * this point, which would throw off `oldIndex` by one. Removing it first
   * makes `oldIndex` refer to the list without it, matching a cross-column
   * drag where the item is already gone from `evt.from`.
   *
   * @param {object} evt  Sortable's onEnd event.
   */
  function revert(evt) {
    evt.item.remove();
    const ref = evt.from.children[evt.oldIndex];
    if (ref) {
      evt.from.insertBefore(evt.item, ref);
    } else {
      evt.from.appendChild(evt.item);
    }
  }

  /**
   * @param {object} evt  Sortable's onEnd event.
   */
  async function onDrop(evt) {
    const key = evt.item.dataset.key;
    const expected_revision = Number(evt.item.dataset.revision);
    const status = evt.to.dataset.status;
    const after = cardKey(evt.item.previousElementSibling);
    const before = cardKey(evt.item.nextElementSibling);

    let response;
    try {
      response = await fetch(`/api/items/${encodeURIComponent(key)}/move`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, after, before, expected_revision }),
      });
    } catch (err) {
      revert(evt);
      toast("Could not reach the server; the move was not saved.");
      return;
    }

    if (response.ok) {
      const item = await response.json();
      evt.item.dataset.revision = String(item.revision);
      return;
    }

    revert(evt);
    let message = `Move failed (${response.status}).`;
    try {
      const body = await response.json();
      if (body && body.error) message = body.error;
    } catch (err) {
      // No JSON body — keep the generic message.
    }
    toast(message);
    if (response.status === 409) {
      try {
        sessionStorage.setItem("onigiri-board-notice", message);
        window.location.reload();
      } catch (_) {
        // Keep the reverted board and its explanation when storage is blocked.
      }
    }
  }

  boards.forEach((board) => {
    board.querySelectorAll(".column").forEach((column) => {
      if (initializedPageElements.has(column)) return;
      initializedPageElements.add(column);
      // A status drag cannot change a task's epic or story.
      Sortable.create(column, {
        group: board.dataset.dragGroup, animation: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 150, draggable: ".card", onEnd: onDrop,
      });
    });
  });
}

function initEpicLanes(root) {
  root.querySelectorAll(".epic-lane").forEach((lane) => {
    if (initializedPageElements.has(lane)) return;
    initializedPageElements.add(lane);
    const key = `onigiri-epic-collapsed:${lane.dataset.epic}`;
    try {
      lane.open = localStorage.getItem(key) !== "true";
    } catch (_) {
      // Native disclosure works even when storage is unavailable.
    }
    lane.addEventListener("toggle", () => {
      try {
        localStorage.setItem(key, String(!lane.open));
      } catch (_) {
        // Remembering collapsed lanes is optional.
      }
    });
  });
}

// The note editor: a textarea, a live markdown preview, and a save button.
//
// The preview pane is a sandboxed iframe with no `allow-scripts` token. Its
// document is set via `.srcdoc`, a JS property, never through `| safe` in
// the template. That is the security decision for this whole view: a note
// body is untrusted (it may originate from external transcription), and
// `marked.parse` does not sanitize its output. Rather than walk the parsed
// DOM stripping `<script>`, `on*` attributes, and `javascript:` URLs — a
// list of vectors that has to be complete — the sandbox makes script
// execution impossible full stop, whatever markup ends up inside it.
document.addEventListener("DOMContentLoaded", () => {
  const editor = document.querySelector(".note-editor");
  if (!editor || typeof marked === "undefined") return;

  const slug = editor.dataset.slug;
  const textarea = document.getElementById("note-body");
  const preview = document.getElementById("note-preview");
  const saveButton = document.getElementById("note-save");

  /** Re-render the preview from the textarea's current value. */
  function renderPreview() {
    const html = marked.parse(textarea.value);
    // A minimal stylesheet, inlined because the sandboxed document cannot
    // reach app.css — this is the "styling awkwardness" the sandbox costs.
    preview.srcdoc =
      "<style>body{font:15px/1.5 system-ui,-apple-system,sans-serif;" +
      "margin:0.75rem 1rem;color:#1a1a1a;} img{max-width:100%;}" +
      "pre{white-space:pre-wrap;word-wrap:break-word;}</style>" + html;
  }

  textarea.addEventListener("input", renderPreview);
  renderPreview();

  saveButton.addEventListener("click", async () => {
    await save(
      `/api/notes/${encodeURIComponent(slug)}`,
      { body: textarea.value },
      "Could not reach the server; the note was not saved."
    );
  });
});

// The goal editor saves every GoalEdit field through the same response handling
// used by notes, so both editors give the user identical success and error cues.
document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector(".goal-editor");
  if (!form) return;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const fields = new FormData(form);
    await save(
      `/api/goals/${encodeURIComponent(form.dataset.slug)}`,
      {
        title: fields.get("title"),
        body: fields.get("body"),
        status: fields.get("status"),
        measure: fields.get("measure"),
        target: fields.get("target"),
        accountability: fields.get("accountability"),
        checkin_cadence: fields.get("checkin_cadence"),
      },
      "Could not reach the server; the goal was not saved."
    );
  });
});

// Item drafts share one write and one unsaved boundary in panes and full pages.
const itemEditors = new WeakMap();
window.OnigiriItemEditor = {
  init(form, callbacks = {}) {
    const existing = itemEditors.get(form);
    if (existing) {
      Object.assign(existing.callbacks, callbacks);
      return existing.controller;
    }
    const button = form.querySelector('button[type="submit"]');
    const status = form.querySelector(".item-editor-status");
    const creating = form.dataset.mode === "create";
    let pending = null;

    function values() {
      const fields = new FormData(form);
      const payload = {
        title: fields.get("title"), body: fields.get("body"),
        priority: Number(fields.get("priority")), due: fields.get("due") || null,
      };
      if (creating) {
        payload.kind = form.dataset.kind;
        if (payload.kind === "project") payload.project_slug = fields.get("project_slug") || null;
        else payload.parent_key = fields.get("parent_key");
      } else payload.status = fields.get("status");
      return payload;
    }
    let savedValues = JSON.stringify(values());
    let wasDirty = false;
    function isDirty() { return JSON.stringify(values()) !== savedValues; }
    function notifyDirty() {
      const dirty = isDirty();
      if (dirty !== wasDirty) {
        wasDirty = dirty;
        if (callbacks.onDirty) callbacks.onDirty(dirty);
      }
    }
    function report(message) {
      status.textContent = message;
      status.hidden = false;
    }
    function unknown() {
      report(creating
        ? "The create result is unknown. Check View items before choosing Retry creation. Your draft is still here."
        : "The save result is unknown. Check the item before trying again. Your draft is still here.");
      if (creating) button.textContent = "Retry creation";
      return false;
    }
    async function write() {
      button.disabled = true;
      report("Saving…");
      const payload = values();
      const submitted = JSON.stringify(payload);
      if (!creating) payload.expected_revision = Number(form.dataset.revision);
      let response;
      try {
        response = await fetch(
          creating ? "/api/items" : `/api/items/${encodeURIComponent(form.dataset.key)}`,
          { method: "POST", credentials: "same-origin",
            headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }
        );
      } catch (_) { return unknown(); }
      let result;
      try { result = await response.json(); } catch (_) { result = null; }
      const confirmed = result && typeof result.key === "string" && result.key &&
        (creating || (result.key === form.dataset.key && Number.isInteger(result.revision) && result.revision > 0));
      if (response.ok && confirmed) {
        savedValues = submitted;
        if (result.revision) form.dataset.revision = String(result.revision);
        notifyDirty();
        if (isDirty()) {
          report("Saved earlier changes. Your newer draft is still here.");
          return false;
        }
        report("Saved.");
        if (callbacks.onSaved) {
          try { await callbacks.onSaved(result); }
          catch (_) { report("Saved. The view could not refresh; reopen the item to see the latest details."); }
        } else window.location.assign(`/item/${encodeURIComponent(result.key)}`);
        if (isDirty()) report("Saved earlier changes. Your newer draft is still here.");
        return !isDirty();
      }
      if (response.status >= 500 || !result || response.ok) return unknown();
      if (result.error) report(`${result.error} Your draft is still here.`);
      else if (Array.isArray(result.detail)) {
        report(`${result.detail.map((error) => error.msg).join("; ")} Your draft is still here.`);
      } else report(`Save refused (${response.status}). Your draft is still here.`);
      return false;
    }
    const controller = {
      isDirty,
      isPending() { return pending !== null; },
      save() {
        if (pending) return pending;
        if (form.reportValidity && !form.reportValidity()) return Promise.resolve(false);
        pending = write().finally(() => { pending = null; button.disabled = false; });
        return pending;
      },
    };
    itemEditors.set(form, {controller, callbacks});
    form.addEventListener("input", notifyDirty);
    form.addEventListener("change", notifyDirty);
    form.addEventListener("submit", event => {
      event.preventDefault();
      if (pending) return;
      return controller.save();
    });
    return controller;
  },
};
document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector(".item-editor");
  if (form) window.OnigiriItemEditor.init(form);
});

// Charts: each is a <script type="application/json"> block beside an empty
// container div. Read with JSON.parse — never eval, never interpolated into
// a runnable script — because the spec's data.values can carry an actor
// name or a task title, both user text.
//
// The theme is vega-embed's third argument, never part of the spec: colour
// is read from app.css's custom properties at render time, so that
// stylesheet stays the one place colour is defined. Re-read on a
// prefers-color-scheme flip and re-embed, finalizing the old view first —
// vega-embed does not pick up a config change on an already-rendered view.
const chartContainers = new Set();
let chartThemeSubscribed = false;
function initCharts(root, refresh = false) {
  if (typeof vegaEmbed === "undefined") return;
  for (const container of chartContainers) {
    if (!container.isConnected) {
      if (container._view) container._view.finalize();
      container._view = null;
      chartContainers.delete(container);
    }
  }

  /** @returns {object} A Vega config built from app.css's custom properties. */
  function chartTheme() {
    const style = getComputedStyle(document.documentElement);
    const colour = (name) => style.getPropertyValue(name).trim();
    return {
      background: "transparent",
      axis: {
        labelColor: colour("--fg-muted"),
        titleColor: colour("--fg"),
        gridColor: colour("--border"),
        domainColor: colour("--border"),
      },
      legend: { labelColor: colour("--fg"), titleColor: colour("--fg") },
      title: { color: colour("--fg") },
      range: {
        category: [colour("--accent"), colour("--green"), colour("--amber"), colour("--red")],
      },
    };
  }

  const containers = root.querySelectorAll(".chart[data-chart]");
  if (containers.length > 0) {
    const config = chartTheme();
    containers.forEach((container) => {
      if (!refresh && chartContainers.has(container)) return;
      const specEl = document.getElementById(`chart-spec-${container.dataset.chart}`);
      if (!specEl) return;
      let spec;
      try {
        spec = JSON.parse(specEl.textContent);
      } catch (err) {
        return; // Malformed JSON should not have reached the page; skip it.
      }
      chartContainers.add(container);
      if (container._view) container._view.finalize();
      container._view = null;
      const version = container._chartVersion = (container._chartVersion || 0) + 1;
      vegaEmbed(container, spec, { config, actions: false }).then((result) => {
        if (!container.isConnected || version !== container._chartVersion) result.view.finalize();
        else container._view = result.view;
      }).catch(() => {
        if (container.isConnected && version === container._chartVersion) {
          container.textContent = "Could not render this chart.";
        }
      });
    });
    if (!chartThemeSubscribed) {
      chartThemeSubscribed = true;
      matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => initCharts(document, true));
    }
  }
}

// Individual hierarchy branches remain usable without JavaScript.
function initHierarchy(root) {
  const actions = root.querySelector(".hierarchy-actions");
  if (!actions || initializedPageElements.has(actions)) return;
  initializedPageElements.add(actions);
  actions.hidden = false;
  actions.querySelectorAll("button[data-expand]").forEach((button) => {
    button.addEventListener("click", () => {
      root.querySelectorAll(".hierarchy-branch").forEach((branch) => {
        branch.open = button.dataset.expand === "true";
      });
    });
  });
}

window.OnigiriPage = {
  init(root = document) {
    initBoards(root);
    initEpicLanes(root);
    initHierarchy(root);
    initCharts(root);
  },
};
document.addEventListener("DOMContentLoaded", () => window.OnigiriPage.init());

// Native checkbox toggles also work without JavaScript via the Apply buttons.
document.addEventListener("DOMContentLoaded", () => {
  // The open panel floats over the page, so it starts closed and reopens only
  // to keep a just-changed filter in view after its GET navigation.
  const panel = document.querySelector(".project-filters");
  if (panel) {
    const summary = panel.querySelector("summary");
    const closePanel = () => {
      const hadFocus = panel.contains(document.activeElement);
      panel.open = false;
      if (hadFocus) summary.focus();
    };
    const close = panel.querySelector(".filter-close");
    close.hidden = false;
    close.addEventListener("click", closePanel);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && panel.open) closePanel();
    });
    document.addEventListener("click", (event) => {
      if (panel.open && !panel.contains(event.target)) panel.open = false;
    });
  }
  const focusKey = "onigiri-filter-focus";
  const controls = document.querySelectorAll(".auto-filter input[type=checkbox]");
  const hint = document.getElementById("filter-behavior");
  if (hint) hint.hidden = false;
  // Keep keyboard users on the control they toggled after the GET navigation.
  try {
    const saved = JSON.parse(sessionStorage.getItem(focusKey));
    sessionStorage.removeItem(focusKey);
    if (saved && saved.path === location.pathname) {
      const control = Array.from(controls).find(
        (input) => input.name === saved.name && input.value === saved.value
      );
      if (control) {
        if (panel && panel.contains(control)) panel.open = true;
        control.focus({ preventScroll: true });
      }
    }
  } catch (_) {
    // Filters still work when browser storage is unavailable.
  }
  document.querySelectorAll(".auto-filter").forEach((form) => {
    form.querySelector(".filter-apply").hidden = true;
    form.addEventListener("change", (event) => {
      try {
        sessionStorage.setItem(focusKey, JSON.stringify({
          path: new URL(form.action).pathname,
          name: event.target.name,
          value: event.target.value,
        }));
      } catch (_) {
        // Saving focus must never prevent filtering.
      }
      form.requestSubmit();
    });
  });
});
