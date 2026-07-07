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
// z-bands, so staleness there would be wrong even though it's cheap to ignore). Both are
// debounced 500ms so a burst of edits doesn't spam the mesh endpoint.
//
// #thumb3d itself is re-rendered by the server on every canvas swap (it lives inside
// canvas.html's #canvas-wrap), so this module keeps the live THREE objects (renderer,
// scene, camera) in module-level singleton state and re-attaches the canvas element into
// whatever #thumb3d div currently exists in the DOM, rather than tearing everything down
// and rebuilding on every swap.

import * as THREE from "three";

const state = {
  renderer: null,
  scene: null,
  camera: null,
  group: null, // rotated for auto-spin; holds all part meshes
  meshes: [], // current part Mesh objects, disposed+rebuilt per fetch
  raf: null,
  expanded: false,
  fetchTimer: null,
  lastUrl: null,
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

  state.group = new THREE.Group();
  state.scene.add(state.group);

  state.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  state.renderer.setClearColor(0x000000, 0);
  state.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
}

function clearMeshes() {
  for (const m of state.meshes) {
    state.group.remove(m);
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
    state.group.add(mesh);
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
  if (state.group) state.group.rotation.z += 0.006; // rotate the group, not the camera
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
  if (thumb) attach(thumb, 120);
  overlay.remove();
  state.expanded = false;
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

// Idempotent init: called on first sight of #thumb3d and again after every htmx swap that
// replaces it. WebGL context-loss/absence (headless test envs, ancient GPUs) -> hide the
// div silently rather than throwing into htmx's event pipeline.
function initThumb(div) {
  if (div.dataset.thumb3dBound) {
    // Same div instance already wired (e.g. a swap that didn't replace this node) --
    // still re-attach in case the canvas got detached, and refresh geometry.
    if (!state.expanded) attach(div, 120);
    scheduleLoad(div.dataset.meshUrl);
    return;
  }
  try {
    ensureScene();
  } catch (e) {
    console.warn("thumb3d: WebGL unavailable, hiding thumbnail", e);
    div.style.display = "none";
    return;
  }
  div.dataset.thumb3dBound = "1";
  div.addEventListener("click", openOverlay);
  attach(div, 120);
  if (!state.raf) animate();
  scheduleLoad(div.dataset.meshUrl);
}

function onPossibleSwap(target) {
  if (!target || !target.querySelector) return;
  const thumb =
    target.id === "thumb3d" ? target : target.querySelector("#thumb3d");
  if (thumb) {
    initThumb(thumb);
    return;
  }
  // heights swap replaces #height-inputs, not #thumb3d -- bake-only proportions still
  // change the 3D mesh, so refetch using whatever URL we last saw even though this swap
  // target isn't the thumb div itself.
  if ((target.id === "height-inputs" || target.matches?.("#height-inputs")) && state.lastUrl) {
    scheduleLoad(state.lastUrl);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const initial = document.getElementById("thumb3d");
  if (initial) initThumb(initial);
});

document.addEventListener("htmx:afterSwap", (evt) => onPossibleSwap(evt.target));
