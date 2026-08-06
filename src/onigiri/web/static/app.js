// Shared page behaviour. Loaded by base.html on every view.
//
// The board's drag handling lives here too, added in the board task; for now
// this is the toast, which is how the server's refusals reach the user. A
// refused move has to be visible: a card left sitting in Done while the
// database says backlog is the two-sources-of-truth failure this whole
// project exists to avoid.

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

// The board: one Sortable per column, sharing a group so cards cross
// columns. On drop, POST the move; on anything but 200 (network failure or
// the Done gate's 409), put the card back where it came from. A card sitting
// in a column the database disagrees with is the two-sources-of-truth
// failure this whole project exists to avoid — so the snap-back on refusal
// is not a nicety, it is the point.
document.addEventListener("DOMContentLoaded", () => {
  const board = document.querySelector(".board");
  if (!board || typeof Sortable === "undefined") return;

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
    const status = evt.to.dataset.status;
    const after = cardKey(evt.item.previousElementSibling);
    const before = cardKey(evt.item.nextElementSibling);

    let response;
    try {
      response = await fetch(`/api/items/${encodeURIComponent(key)}/move`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, after, before }),
      });
    } catch (err) {
      revert(evt);
      toast("Could not reach the server; the move was not saved.");
      return;
    }

    if (response.ok) return;

    revert(evt);
    let message = `Move failed (${response.status}).`;
    try {
      const body = await response.json();
      if (body && body.error) message = body.error;
    } catch (err) {
      // No JSON body — keep the generic message.
    }
    toast(message);
  }

  board.querySelectorAll(".column").forEach((column) => {
    Sortable.create(column, { group: "board", animation: 150, draggable: ".card", onEnd: onDrop });
  });
});
