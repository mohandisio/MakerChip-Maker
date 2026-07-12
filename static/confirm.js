// confirm.js — shared in-app confirm dialog (Stage 5 ui-fixes), styled to match the dark
// theme instead of the browser's native, unstylable confirm() (browsers have ignored
// custom confirm() text since ~2016 anyway). Two call sites:
//   1. Type-switch guard: hooks htmx's htmx:confirm event, which fires before EVERY
//      htmx-driven request. preventDefault() + later evt.detail.issueRequest(true) lets us
//      gate just the risky requests behind our own dialog without an hx-confirm attribute
//      on every element — most requests should proceed immediately, untouched by this file.
//   2. New-chip link: a plain <a href> (full navigation, not htmx), so it's gated with an
//      ordinary click listener instead.
(function () {
  function showConfirm(message, onConfirm) {
    const overlay = document.createElement("div");
    overlay.className = "confirm-overlay";
    overlay.innerHTML =
      '<div class="confirm-panel">' +
      '<p class="confirm-message"></p>' +
      '<div class="confirm-actions">' +
      '<button type="button" class="confirm-cancel">Cancel</button>' +
      '<button type="button" class="confirm-ok">Continue</button>' +
      "</div></div>";
    overlay.querySelector(".confirm-message").textContent = message;

    function close() {
      overlay.remove();
      document.removeEventListener("keydown", onKey);
    }
    function onKey(evt) {
      if (evt.key === "Escape") close();
    }
    overlay.addEventListener("click", function (evt) {
      if (evt.target === overlay) close();
    });
    overlay.querySelector(".confirm-cancel").addEventListener("click", close);
    overlay.querySelector(".confirm-ok").addEventListener("click", function () {
      close();
      onConfirm();
    });
    document.addEventListener("keydown", onKey);
    document.body.appendChild(overlay);
  }

  // Risky iff: clicked button is inside a .type-selector, isn't already the active type,
  // and that face already has applied content (data-has-content — server-rendered from
  // face.content, so it always reflects the real doc, never client guesswork).
  function isRiskyTypeSwitch(elt) {
    const wrapper = elt.closest && elt.closest(".type-selector");
    if (!wrapper) return false;
    if (elt.classList.contains("active")) return false;
    return wrapper.dataset.hasContent === "true";
  }

  document.body.addEventListener("htmx:confirm", function (evt) {
    const elt = evt.detail.elt;
    const typeWrapper = elt.closest && elt.closest(".type-selector");
    if (typeWrapper && elt.classList.contains("active")) {
      // already this type: nothing to switch, nothing to lose -- true no-op, not just a
      // skipped confirm. Without this, clicking the active type button still re-POSTs
      // /type, which unconditionally wipes content/colors even for a same-type switch.
      evt.preventDefault();
      return;
    }
    if (!isRiskyTypeSwitch(elt)) return;
    evt.preventDefault();
    const header = elt.closest(".tab-side") && elt.closest(".tab-side").querySelector("header");
    const faceLabel = header ? header.textContent.trim() : "This side";
    showConfirm(
      faceLabel + " already has content applied. Switching input type will discard it. Continue?",
      function () {
        evt.detail.issueRequest(true);
      }
    );
  });

  document.addEventListener("click", function (evt) {
    const link = evt.target.closest && evt.target.closest("[data-confirm-new-chip]");
    if (!link) return;
    evt.preventDefault();
    showConfirm(
      "Start a new chip? This chip stays in the database but won't be reachable from " +
        "the UI unless you Save it to the gallery first.",
      function () {
        window.location.href = link.getAttribute("href");
      }
    );
  });
})();
