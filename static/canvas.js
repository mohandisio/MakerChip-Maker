// canvas.js — SVG canvas interaction: click-to-select + gizmo-drag to reposition (Stage 5
// ui-fixes replaced free-drag-anywhere-on-content with this), scroll to scale.
//
// Delegated from `document` because #content gets swapped by htmx (OOB canvas renders).
// Doc-space numbers live on #content's data-x/data-y/data-scale so this file never parses
// the transform string. pointermove mutates the transform attr locally (no round trip);
// pointerup / debounced wheel POST the final {x, y, scale} via htmx.ajax.
//
// #content's transform is `translate(x,y) scale(s)`: the group sits inside a y-flipped
// parent (<g transform="scale(1,-1)">) which alone provides the "doc-space y is up"
// flip — #content must NOT also negate y itself (an earlier version did, which canceled
// the parent's flip and inverted every drag/numeric-Y edit; see the design spec §4).

(function () {
  const state = { debounceTimer: null };
  const gizmo = { dragging: false, axis: null, handleEl: null, startPt: null, start: null };

  function contentGroup(target) {
    return target.closest ? target.closest("#content") : null;
  }

  function svgOf(el) {
    return el.ownerSVGElement || el.closest("svg");
  }

  // svg user-space point for a pointer event, accounting for the y-flip parent group.
  function userPoint(svg, evt) {
    const ctm = svg.getScreenCTM().inverse();
    const p = new DOMPoint(evt.clientX, evt.clientY).matrixTransform(ctm);
    return { x: p.x, y: -p.y }; // undo the scale(1,-1) wrapper -> doc space
  }

  function applyTransform(content, x, y, s) {
    content.dataset.x = x;
    content.dataset.y = y;
    content.dataset.scale = s;
    content.setAttribute("transform", `translate(${x},${y}) scale(${s})`);
    const g = document.querySelector(".gizmo");
    if (g) g.setAttribute("transform", `translate(${x},${y})`);
  }

  function commit(svg, content) {
    const url = svg.dataset.transformUrl;
    const face = svg.dataset.face;
    if (!url || !window.htmx) return;
    htmx.ajax("POST", url, {
      values: {
        x: content.dataset.x,
        y: content.dataset.y,
        scale: content.dataset.scale,
        source: "canvas",
      },
      target: "#transform-inputs-" + face,
      swap: "outerHTML",
    });
  }

  // --- Move gizmo (Stage 5 ui-fixes): the ONLY way to reposition content on the canvas
  // now. Clicking #content selects it and draws two axis handles (10mm doc-space, fixed
  // length regardless of zoom) -- X red, Y green, conventional 3D-modeling-tool move-gizmo
  // colors, chosen so the gizmo never reads as part of the printed chip. Dragging a handle
  // moves content locked to that handle's own axis only; clicking anything else (the disc,
  // empty canvas, another region) deselects. Ephemeral, client-only state -- never
  // persisted, and any OOB canvas swap naturally clears it since the gizmo <g> is built by
  // this file, not server-rendered.
  const GIZMO_LEN = 10;
  const NS = "http://www.w3.org/2000/svg";

  function removeGizmo() {
    const g = document.querySelector(".gizmo");
    if (g) g.remove();
  }

  function buildGizmo(content) {
    removeGizmo();
    // append to the flip group, NOT content.parentElement — the parent is now the static
    // clip wrapper (canvas.html #content-clip), which would clip the handles at the
    // content-area edge exactly when the user needs them (content near/past the border).
    const flipGroup = document.getElementById("canvas-flip") || content.parentElement;
    const x = parseFloat(content.dataset.x || "0");
    const y = parseFloat(content.dataset.y || "0");
    const g = document.createElementNS(NS, "g");
    g.setAttribute("class", "gizmo");
    g.setAttribute("transform", `translate(${x},${y})`);

    function handle(axis, x2, y2, color) {
      const line = document.createElementNS(NS, "line");
      line.setAttribute("x1", "0");
      line.setAttribute("y1", "0");
      line.setAttribute("x2", x2);
      line.setAttribute("y2", y2);
      line.setAttribute("stroke", color);
      line.setAttribute("stroke-width", "0.6");
      line.setAttribute("stroke-linecap", "round");
      line.setAttribute("data-gizmo-axis", axis);
      g.appendChild(line);
      const head = document.createElementNS(NS, "circle");
      head.setAttribute("cx", x2);
      head.setAttribute("cy", y2);
      head.setAttribute("r", "1.2");
      head.setAttribute("fill", color);
      head.setAttribute("data-gizmo-axis", axis);
      g.appendChild(head);
    }
    handle("x", GIZMO_LEN, 0, "#e04b4b");
    handle("y", 0, GIZMO_LEN, "#3fb950");
    flipGroup.appendChild(g);
  }

  document.addEventListener("click", function (evt) {
    if (evt.target.closest && evt.target.closest("[data-gizmo-axis]")) return; // handle click, not a selection toggle
    const content = contentGroup(evt.target);
    if (content) {
      buildGizmo(content);
      return;
    }
    if (evt.target.closest && evt.target.closest(".gizmo")) return; // clicking the gizmo's own hit area
    removeGizmo();
  });

  document.addEventListener("pointerdown", function (evt) {
    const handleEl = evt.target.closest && evt.target.closest("[data-gizmo-axis]");
    if (!handleEl) return;
    evt.stopPropagation();
    const content = document.getElementById("content");
    if (!content) return;
    const svg = svgOf(content);
    handleEl.setPointerCapture(evt.pointerId);
    gizmo.dragging = true;
    gizmo.axis = handleEl.dataset.gizmoAxis;
    gizmo.handleEl = handleEl;
    gizmo.startPt = userPoint(svg, evt);
    gizmo.start = {
      x: parseFloat(content.dataset.x || "0"),
      y: parseFloat(content.dataset.y || "0"),
      scale: parseFloat(content.dataset.scale || "1"),
    };
  });

  document.addEventListener("pointermove", function (evt) {
    if (!gizmo.dragging) return;
    const content = document.getElementById("content");
    if (!content) return;
    const svg = svgOf(content);
    const p = userPoint(svg, evt);
    const dx = p.x - gizmo.startPt.x;
    const dy = p.y - gizmo.startPt.y;
    const nextX = gizmo.axis === "x" ? gizmo.start.x + dx : gizmo.start.x;
    const nextY = gizmo.axis === "y" ? gizmo.start.y + dy : gizmo.start.y;
    applyTransform(content, nextX, nextY, gizmo.start.scale);
  });

  document.addEventListener("pointerup", function () {
    if (!gizmo.dragging) return;
    gizmo.dragging = false;
    const content = document.getElementById("content");
    if (content) commit(svgOf(content), content);
  });

  // gesture reinterpretation (touch scroll, window blur mid-drag): abandon, do NOT commit.
  document.addEventListener("pointercancel", function (evt) {
    if (!gizmo.dragging) return;
    gizmo.dragging = false;
    if (gizmo.handleEl && gizmo.handleEl.hasPointerCapture && gizmo.handleEl.hasPointerCapture(evt.pointerId)) {
      gizmo.handleEl.releasePointerCapture(evt.pointerId);
    }
  });

  document.addEventListener(
    "wheel",
    function (evt) {
      const svg = evt.target.closest && evt.target.closest("svg#canvas");
      if (!svg) return;
      const content = svg.querySelector("#content");
      if (!content) return;
      evt.preventDefault();
      const cur = parseFloat(content.dataset.scale || "1");
      const maxScale = parseFloat(svg.dataset.maxScale || "3.0");
      const factor = evt.deltaY < 0 ? 1.05 : 1 / 1.05;
      const next = Math.min(maxScale, Math.max(0.1, cur * factor));
      applyTransform(
        content,
        parseFloat(content.dataset.x || "0"),
        parseFloat(content.dataset.y || "0"),
        next
      );
      clearTimeout(state.debounceTimer);
      state.debounceTimer = setTimeout(function () {
        commit(svg, content);
      }, 300);
    },
    { passive: false }
  );

  // keep the palette form's hidden face field pointed at whatever canvas last landed, and
  // clear any stale gizmo from the swapped-out canvas (its <g> belongs to the old DOM).
  document.addEventListener("htmx:afterSwap", function (evt) {
    const svg = evt.target.querySelector
      ? evt.target.querySelector("svg#canvas") ||
        (evt.target.matches && evt.target.matches("svg#canvas") ? evt.target : null)
      : null;
    if (!svg) return;
    removeGizmo();
    // canvas replaced: a pending wheel commit closes over the PRE-swap nodes and dataset
    // values — firing it now would silently persist stale numbers. Drop it.
    clearTimeout(state.debounceTimer);
    const faceField = document.getElementById("palette-face");
    if (faceField) faceField.value = svg.dataset.face;
  });

  // Range/number slider pairs (Stage 5): inputs sharing a data-pair value mirror each
  // other on `input`, BEFORE the `change` event htmx posts on — so a form that carries
  // both (same name) always submits two equal values and werkzeug's .get is safe.
  document.addEventListener("input", function (evt) {
    const pair = evt.target.dataset && evt.target.dataset.pair;
    if (!pair) return;
    document.querySelectorAll('[data-pair="' + pair + '"]').forEach(function (el) {
      if (el !== evt.target) el.value = evt.target.value;
    });
  });

  // Viewport zoom (Stage 5, wireframe bottom-left control). Client-side only: scales
  // .canvas-stack's max-width (the stack persists across OOB canvas swaps, so no
  // reapply-on-swap needed). Drag/wheel math is unaffected — userPoint() derives doc
  // coords from the svg's live screen CTM, whatever its rendered size.
  const ZOOM = { value: 1, min: 0.5, max: 2, step: 0.1, baseWidth: 560 };
  document.addEventListener("click", function (evt) {
    const btn = evt.target.closest && evt.target.closest("[data-zoom]");
    if (!btn) return;
    const mode = btn.dataset.zoom;
    if (mode === "in") ZOOM.value = Math.min(ZOOM.max, +(ZOOM.value + ZOOM.step).toFixed(2));
    else if (mode === "out") ZOOM.value = Math.max(ZOOM.min, +(ZOOM.value - ZOOM.step).toFixed(2));
    else ZOOM.value = 1;
    const stack = document.querySelector(".canvas-stack");
    if (stack) stack.style.maxWidth = Math.round(ZOOM.baseWidth * ZOOM.value) + "px";
    const label = document.getElementById("zoom-label");
    if (label) label.textContent = Math.round(ZOOM.value * 100) + "%";
  });

  // Palette collapse toggle (Stage 5 ui-fixes): vertical rows <-> compact swatch strip.
  // Client-side only; persisted in localStorage (default COLLAPSED — expand is the
  // deliberate editing action) because #sidebar-content re-renders on every palette/
  // border/tab post. Reapplied on htmx:afterSETTLE, not afterSwap: htmx's id-based
  // attribute settling restores the swapped-in element's own attributes ~20ms after
  // afterSwap, silently stripping any class added earlier — the palette visibly popped
  // open on every color/sidebar change. Collapsing closes any open preset menu (the
  // compact strip hides menus entirely; expand to edit colors).
  function paletteCollapsed() {
    return localStorage.getItem("paletteCollapsed") !== "0"; // absent = collapsed
  }
  function applyPaletteCollapse() {
    const editor = document.getElementById("palette-editor");
    if (!editor) return;
    const collapsed = paletteCollapsed();
    editor.classList.toggle("collapsed", collapsed);
    if (collapsed) {
      editor.querySelectorAll(".palette-slot[open]").forEach(function (d) {
        d.removeAttribute("open");
      });
    }
    const btn = document.querySelector("[data-palette-collapse]");
    if (btn) btn.classList.toggle("collapsed", collapsed);
  }
  document.addEventListener("click", function (evt) {
    const btn = evt.target.closest && evt.target.closest("[data-palette-collapse]");
    if (!btn) return;
    localStorage.setItem("paletteCollapsed", paletteCollapsed() ? "0" : "1");
    applyPaletteCollapse();
  });
  document.addEventListener("htmx:afterSettle", applyPaletteCollapse);
  applyPaletteCollapse();

  // Custom custom dropdowns (ui-fixes): a .dd-option click writes the picked slot into
  // the hidden form field next to its <details> and fires a bubbling change, so the
  // enclosing form's hx-trigger="change" posts exactly as the old native select did.
  // Same-value clicks just close the menu (no redundant post).
  document.addEventListener("click", function (evt) {
    const opt = evt.target.closest && evt.target.closest(".dd-option");
    if (!opt) return;
    const dd = opt.closest(".dd");
    if (dd) dd.removeAttribute("open");
    const scope = opt.closest(".dd-field") || document;
    const input = scope.querySelector('input[type="hidden"][name="' + opt.dataset.ddField + '"]');
    if (!input || input.value === opt.dataset.ddValue) return;
    input.value = opt.dataset.ddValue;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });

  // The .dd-menu floats over the UI (position:absolute), so unlike the old in-flow
  // version it must dismiss like a real dropdown: any click outside the open dropdown,
  // or Escape, closes it.
  function closeColorDropdowns(except) {
    document.querySelectorAll(".dd[open]").forEach(function (dd) {
      if (dd !== except) dd.removeAttribute("open");
    });
  }
  document.addEventListener("click", function (evt) {
    const inside = evt.target.closest && evt.target.closest(".dd");
    closeColorDropdowns(inside);
  });
  document.addEventListener("keydown", function (evt) {
    if (evt.key === "Escape") closeColorDropdowns(null);
  });

  // Sync the two tab-button groups (sidebar General/Side A/Side B, canvas-top Side A/B
  // toggle) after every GET /chip/<id>/tab/<name> swap. Both groups live OUTSIDE the
  // swapped #sidebar-content (they're siblings in index.html), so a plain htmx swap never
  // touches their `.active` class on its own — it went stale/wrong on every tab switch
  // (Stage 5 batch 9, #2/#6). Keyed off the request path (not the clicked element) so it
  // fires correctly whichever button group the click came from, and is a no-op for
  // unrelated swaps (content/palette/border posts don't match `/tab/...`).
  document.addEventListener("htmx:afterSwap", function (evt) {
    const cfg = evt.detail && evt.detail.requestConfig;
    const m = cfg && cfg.path && cfg.path.match(/\/tab\/(general|a|b)$/);
    if (!m) return;
    const tab = m[1];
    document.querySelectorAll(".tabs [data-tab]").forEach(function (b) {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
    if (tab === "a" || tab === "b") {
      document.querySelectorAll(".side-toggle [data-tab]").forEach(function (b) {
        b.classList.toggle("active", b.dataset.tab === tab);
      });
    }
  });
})();
