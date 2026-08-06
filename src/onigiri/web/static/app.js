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
