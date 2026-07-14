// thumb3d.js — 3D thumbnail preview (Stage 5 batch 5, MakerWorld-style bottom-right
// thumbnail that expands on click). Vendored three.js r170 (static/three.module.min.js,
// MIT) via the importmap in base.html -- r170+ dropped the UMD/global build, so this file
// is a real ES module (`type="module"` in base.html) rather than a classic script like
// canvas.js.
//
// Data flow: fetch #thumb3d's data-mesh-url (GET /chip/<id>/mesh.json) on first sight of
// the div, and again after any htmx swap that can change geometry or color: the canvas
// OOB swap (#canvas-wrap, covers content/position/color edits) AND the height-inputs swap
// (#height-inputs, bake-only -- heights never touch the canvas but DO reshape the 3D
// z-bands). Both debounced 500ms so a burst of edits doesn't spam the mesh endpoint.
//
// Stage 5 batch 10: #thumb3d now lives OUTSIDE canvas.html (a stable sibling of
// #canvas-wrap in index.html, anchored to <main> -- see app.css) so an OOB canvas swap no
// longer destroys/recreates it. That killed the old "re-init on node replacement" trick
// that used to drive mesh refetch + face tracking, so this module now listens directly for
// svg#canvas appearing in a swap instead.

import * as THREE from "three";

// corner-thumbnail size in px (both CSS #thumb3d and the two attach() call sites below
// must agree — this is the one place that says "168").
const THUMB_SIZE = 168;

const state = {
  renderer: null,
  scene: null,
  camera: null,
  faceGroup: null, // static per-face flip (rotation.x = 0 for A, PI for B)
  spinGroup: null, // child of faceGroup; auto-spins on z, manual-orbits on x/y in overlay
  meshes: [], // current part Mesh objects, disposed+rebuilt per fetch
  raf: null,
  expanded: false,
  overlayDragged: false, // once true, auto-spin pauses until overlay closes (simpler than
  // resume-after-release: the user is looking right at it, no reason to yank control back)
  fetchTimer: null,
  lastUrl: null,
  face: "a",
};

function ensureScene() {
  if (state.scene) return;
  state.scene = new THREE.Scene();
  state.camera = new THREE.PerspectiveCamera(35, 1, 1, 1000);
  // angled to show the top face + a sliver of the edge, MakerWorld-thumbnail style
  state.camera.position.set(0, -55, 45);
  state.camera.lookAt(0, 0, 0);

  state.scene.add(new THREE.AmbientLight(0xffffff, 0.6));
  const dir = new THREE.DirectionalLight(0xffffff, 0.8);
  dir.position.set(30, -20, 60);
  state.scene.add(dir);

  // faceGroup > spinGroup > meshes. faceGroup holds the static face-b flip (rotation
  // about X, chosen so it inverts which side points at the camera without also mirroring
  // left/right -- see setFace). spinGroup is a CHILD so its own auto-spin/orbit rotation
  // is always expressed in the same local axes regardless of which face is flipped in;
  // only the on-screen result looks mirrored, the code doesn't need face-conditional math.
  state.faceGroup = new THREE.Group();
  state.spinGroup = new THREE.Group();
  state.faceGroup.add(state.spinGroup);
  state.scene.add(state.faceGroup);

  state.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  state.renderer.setClearColor(0x000000, 0);
  state.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  bindOrbit(state.renderer.domElement);
}

// Camera looks from above (+z-ish) by default, so face A (top, z near 3) is what's
// visible. Rotating the group PI about X swaps which side faces the camera -- X (not Y)
// keeps the flip reading as "tip it away from me" rather than a left/right mirror, which
// matches how you'd actually turn a coin over to see its other face.
function setFace(face) {
  if (face !== "a" && face !== "b") return;
  state.face = face;
  if (state.faceGroup) state.faceGroup.rotation.x = face === "b" ? Math.PI : 0;
}

function clearMeshes() {
  for (const m of state.meshes) {
    state.spinGroup.remove(m);
    m.geometry.dispose();
    m.material.dispose();
  }
  state.meshes = [];
}

function buildMeshes(parts) {
  clearMeshes();
  for (const part of parts) {
    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.Float32BufferAttribute(part.vertices, 3));
    geom.setIndex(part.faces);
    geom.computeVertexNormals();
    const mat = new THREE.MeshStandardMaterial({ color: part.color });
    const mesh = new THREE.Mesh(geom, mat);
    state.spinGroup.add(mesh);
    state.meshes.push(mesh);
  }
}

async function loadMesh(url) {
  try {
    const res = await fetch(url);
    if (!res.ok) return; // 404/422 -- leave last-good mesh in place, console.warn only
    const data = await res.json();
    ensureScene();
    buildMeshes(data.parts || []);
  } catch (e) {
    console.warn("thumb3d: mesh fetch failed", e);
  }
}

function scheduleLoad(url) {
  state.lastUrl = url;
  clearTimeout(state.fetchTimer);
  state.fetchTimer = setTimeout(() => loadMesh(url), 500);
}

function animate() {
  state.raf = requestAnimationFrame(animate);
  // thumbnail always auto-spins; the overlay auto-spins too until the user grabs it, per
  // the "stays manual once touched" choice (reset in closeOverlay so the small thumbnail
  // is never left stuck at a dragged angle).
  if (!state.overlayDragged) state.spinGroup.rotation.z += 0.006;
  state.renderer.render(state.scene, state.camera);
}

function sizeRenderer(canvasEl, px) {
  state.renderer.setSize(px, px, false);
  state.camera.aspect = 1;
  state.camera.updateProjectionMatrix();
  canvasEl.style.width = px + "px";
  canvasEl.style.height = px + "px";
}

// Attach the (singleton) renderer's <canvas> into whichever container is currently live --
// the thumb div (idle) or the overlay (expanded). Reusing one renderer/scene is simpler
// than running two and keeping them in sync (rotation phase, mesh rebuilds, etc).
function attach(container, px) {
  if (!state.renderer) return;
  const el = state.renderer.domElement;
  if (el.parentElement !== container) container.appendChild(el);
  sizeRenderer(el, px);
}

// Pointer-drag orbit, bound once on the renderer's canvas (same DOM node moves between
// the thumb div and the overlay stage -- see attach()). Gated on state.expanded so drags
// only affect the overlay view; the small thumbnail ignores pointer moves entirely (its
// own click-to-open listener is separate, on the #thumb3d div).
function bindOrbit(el) {
  let dragging = false;
  let last = null;
  el.addEventListener("pointerdown", (evt) => {
    if (!state.expanded) return;
    dragging = true;
    state.overlayDragged = true;
    last = { x: evt.clientX, y: evt.clientY };
    el.setPointerCapture(evt.pointerId);
    el.style.cursor = "grabbing";
  });
  el.addEventListener("pointermove", (evt) => {
    if (!dragging) return;
    const dx = evt.clientX - last.x;
    const dy = evt.clientY - last.y;
    last = { x: evt.clientX, y: evt.clientY };
    state.spinGroup.rotation.y += dx * 0.01;
    state.spinGroup.rotation.x = Math.max(
      -Math.PI / 2,
      Math.min(Math.PI / 2, state.spinGroup.rotation.x + dy * 0.01)
    );
  });
  function stop(evt) {
    if (!dragging) return;
    dragging = false;
    el.style.cursor = "grab";
    if (el.hasPointerCapture && el.hasPointerCapture(evt.pointerId)) el.releasePointerCapture(evt.pointerId);
  }
  el.addEventListener("pointerup", stop);
  el.addEventListener("pointercancel", stop);
}

function buildOverlay() {
  const overlay = document.createElement("div");
  overlay.id = "thumb3d-overlay";
  overlay.className = "thumb3d-overlay";
  const stage = document.createElement("div");
  stage.className = "thumb3d-stage";
  overlay.appendChild(stage);
  overlay.addEventListener("click", (evt) => {
    if (evt.target === overlay) closeOverlay();
  });
  document.body.appendChild(overlay);
  return { overlay, stage };
}

function closeOverlay() {
  const overlay = document.getElementById("thumb3d-overlay");
  if (!overlay) return;
  const thumb = document.getElementById("thumb3d");
  if (thumb) attach(thumb, THUMB_SIZE);
  // clear bindOrbit's inline grab cursor so the thumbnail's CSS `pointer` wins again
  if (state.renderer) state.renderer.domElement.style.cursor = "";
  overlay.remove();
  state.expanded = false;
  // reset manual orbit so the thumbnail resumes its normal spin from a clean pose, not
  // wherever the user last dragged it to.
  state.overlayDragged = false;
  state.spinGroup.rotation.x = 0;
  state.spinGroup.rotation.y = 0;
  document.removeEventListener("keydown", onEscape);
}

function onEscape(evt) {
  if (evt.key === "Escape") closeOverlay();
}

function openOverlay() {
  if (state.expanded) return;
  state.expanded = true;
  const { stage } = buildOverlay();
  const px = Math.round(Math.min(window.innerWidth, window.innerHeight) * 0.7);
  attach(stage, px);
  document.addEventListener("keydown", onEscape);
}

// Idempotent init: called on first sight of #thumb3d. Batch 10: #thumb3d is now a stable
// sibling of #canvas-wrap (never recreated by an OOB swap), so this really only ever runs
// once per page load -- kept idempotent anyway in case a future refactor reintroduces
// node replacement. WebGL context-loss/absence (headless test envs, ancient GPUs) -> hide
// the div silently rather than throwing into htmx's event pipeline.
function initThumb(div) {
  if (div.dataset.thumb3dBound) return;
  try {
    ensureScene();
  } catch (e) {
    console.warn("thumb3d: WebGL unavailable, hiding thumbnail", e);
    div.style.display = "none";
    return;
  }
  div.dataset.thumb3dBound = "1";
  div.addEventListener("click", openOverlay);
  attach(div, THUMB_SIZE);
  if (!state.raf) animate();
  const canvas = document.getElementById("canvas");
  setFace(canvas ? canvas.dataset.face : "a");
  scheduleLoad(div.dataset.meshUrl);
}

// svg#canvas carries data-face; find it inside (or as) whatever node htmx just swapped in.
function canvasIn(target) {
  if (!target || !target.querySelector) return null;
  if (target.id === "canvas") return target;
  return target.matches && target.matches("svg#canvas") ? target : target.querySelector("#canvas");
}

function onPossibleSwap(target) {
  if (!target) return;
  const canvas = canvasIn(target);
  if (canvas) {
    // covers content/position/color edits AND face-tab switches (both OOB the canvas) --
    // geometry or z-bands may have changed either way, and the visible face may have too.
    setFace(canvas.dataset.face);
    if (state.lastUrl) scheduleLoad(state.lastUrl);
    return;
  }
  // heights swap replaces #height-inputs, not the canvas -- bake-only proportions still
  // change the 3D mesh, so refetch using whatever URL we last saw even though this swap
  // target isn't the canvas or thumb div.
  if ((target.id === "height-inputs" || target.matches?.("#height-inputs")) && state.lastUrl) {
    scheduleLoad(state.lastUrl);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const initial = document.getElementById("thumb3d");
  if (initial) initThumb(initial);
});

document.addEventListener("htmx:afterSwap", (evt) => onPossibleSwap(evt.target));
