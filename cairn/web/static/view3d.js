// The 3D view of a survey's surface: the map draped over it, pile outlines and their toe points,
// coloured by whether each one is at ground level (core/groundcheck.py). Touch: one finger turns,
// two fingers zoom and move; tap a point to see how far it is above or below the ground.
import * as THREE from "./three.module.min.js";
import { OrbitControls } from "./OrbitControls.js";

export const COLORS = { ok: 0x2fbf71, high: 0xf2a53a, low: 0x4a90e2, shared: 0xb07cf2, wall: 0x8a6d5a, unknown: 0x9a9a9a };

function decode(b64) {
  const s = atob(b64), u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  return new Float32Array(u.buffer);
}

// Shorter way round a closed outline from point i to point j (both kept), by length along it
export function ringBetween(pts, i, j) {
  const n = pts.length;
  if (!n) return [];
  i = ((i % n) + n) % n; j = ((j % n) + n) % n;
  if (i === j) return [i];
  const walk = (step) => {
    const out = [i]; let len = 0, k = i;
    while (k !== j) { const nk = (k + step + n) % n; len += Math.hypot(pts[nk][0] - pts[k][0], pts[nk][1] - pts[k][1]); out.push(nk); k = nk; }
    return [len, out];
  };
  const a = walk(1), b = walk(-1);
  return (Math.abs(a[0] - b[0]) < 1e-9 ? a[1].length <= b[1].length : a[0] < b[0]) ? a[1] : b[1];
}

export async function open3d(host, { terrain, check, piles, sel, editable, lengthName, mPerLength, onPick, onEdit,
  onFindTap, onFindArea, onTapGround, onSelectPoints }) {
  let raf = 0;
  const [x0, y0, x1, y1] = terrain.bounds, cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  const z = decode(terrain.z), base = terrain.zmin;
  const span = Math.max(x1 - x0, y1 - y0);
  const ex = 1;                                                   // true scale: heights as measured
  const P = (x, y, zz) => new THREE.Vector3(x - cx, (zz - base) * ex, -(y - cy));
  const W = host.clientWidth || 300, H = host.clientHeight || 300;

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.setSize(W, H);
  host.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x1b1d21);
  const camera = new THREE.PerspectiveCamera(45, W / H, span / 1000, span * 20);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x444444, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 1.4); sun.position.set(-span, span, span); scene.add(sun);

  // the surface
  const geo = new THREE.PlaneGeometry(x1 - x0, y1 - y0, terrain.cols - 1, terrain.rows - 1);
  geo.rotateX(-Math.PI / 2);
  const pos = geo.attributes.position;
  for (let i = 0; i < pos.count; i++) { const v = z[i]; pos.setY(i, Number.isFinite(v) ? (v - base) * ex : 0); }
  geo.computeVertexNormals();
  const mat = new THREE.MeshLambertMaterial({ color: 0xb8b0a0, side: THREE.DoubleSide });
  if (terrain.texture) {
    new THREE.TextureLoader().load(terrain.texture, (t) => {
      t.colorSpace = THREE.SRGBColorSpace; mat.map = t; mat.color.set(0xffffff); mat.needsUpdate = true; draw();
    });
  }
  const surface = new THREE.Mesh(geo, mat);
  scene.add(surface);

  // height of the surface under a point (for outlines)
  const cell = [(x1 - x0) / (terrain.cols - 1), (y1 - y0) / (terrain.rows - 1)];
  const zAt = (x, y) => {
    const c = Math.round((x - x0) / cell[0]), r = Math.round((y1 - y) / cell[1]);
    if (c < 0 || r < 0 || c >= terrain.cols || r >= terrain.rows) return base;
    const v = z[r * terrain.cols + c]; return Number.isFinite(v) ? v : base;
  };

  const lift = span / 800;
  const dots = [];
  const r = Math.max(span / 160, 0.15 / (terrain.unit_m || 1));
  const ball = new THREE.SphereGeometry(r, 16, 12);
  const W2 = (v) => [v.x + cx, cy - v.z];                       // a point in the scene -> map coordinates
  let edit = null;                                               // the selected pile's outline, to move
  const lines = new Map();                                       // pile id -> its outline (to show which is selected)
  for (const p of piles) {
    const inBox = p.polygon.some(([x, y]) => x >= x0 && x <= x1 && y >= y0 && y <= y1);
    if (!inBox) continue;
    const pts = p.polygon.map(([x, y]) => P(x, y, zAt(x, y)).add(new THREE.Vector3(0, lift, 0)));
    pts.push(pts[0].clone());
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.LineBasicMaterial({ color: p.id === sel ? 0xffffff : new THREE.Color(p.color), depthTest: false }));
    line.renderOrder = 2; scene.add(line); lines.set(p.id, { line, color: new THREE.Color(p.color) });
    const res = check && check.piles[String(p.id)];
    const byI = {};
    for (const t of (res ? res.points : [])) byI[t.i] = t;
    if (p.id === sel && editable) {
      // every corner of the selected pile's outline can be dragged over the surface
      edit = { pile: p, line, handles: [], changed: false, picking: false, sel: [] };
      p.polygon.forEach(([x, y], i) => {
        const t = byI[i];
        const m = new THREE.Mesh(ball, new THREE.MeshLambertMaterial({ color: COLORS[t ? t.status : "unknown"] || COLORS.unknown }));
        m.position.copy(P(x, y, zAt(x, y)));
        m.userData = { pile: p, point: t || { i, x, y, status: "unknown", dz_m: null }, i };
        scene.add(m); dots.push(m); edit.handles.push(m);
      });
      continue;
    }
    for (const t of (res ? res.points : [])) {
      const m = new THREE.Mesh(ball, new THREE.MeshLambertMaterial({ color: COLORS[t.status] || COLORS.unknown }));
      m.position.copy(P(t.x, t.y, t.z));
      m.userData = { pile: p, point: t };
      scene.add(m); dots.push(m);
    }
  }
  const redrawLine = () => {
    const pts = edit.handles.map((h) => h.position.clone().add(new THREE.Vector3(0, lift, 0)));
    pts.push(pts[0].clone());
    edit.line.geometry.dispose();
    edit.line.geometry = new THREE.BufferGeometry().setFromPoints(pts);
  };

  // camera: looking down at an angle on the selected pile, or the whole area
  const target = new THREE.Vector3(0, ((terrain.zmax + base) / 2 - base) * ex * 0.5, 0);
  camera.position.set(target.x - span * 0.15, target.y + span * 0.75, target.z + span * 0.85);

  function draw() { if (raf) return; raf = requestAnimationFrame(() => { raf = 0; renderer.render(scene, camera); }); }

  // which dot is under a finger: the nearest on screen, within reach of a fingertip
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  const cv = renderer.domElement;
  const near = (e, list) => {
    const b = cv.getBoundingClientRect();
    let best = null, bd = 30;
    for (const d of list) {
      const q = d.position.clone().project(camera);
      if (q.z > 1) continue;
      const dist = Math.hypot(b.left + (q.x + 1) / 2 * b.width - e.clientX, b.top + (1 - q.y) / 2 * b.height - e.clientY);
      if (dist < bd) { bd = dist; best = d; }
    }
    return best;
  };
  const onSurface = (e) => {
    const b = cv.getBoundingClientRect();
    ndc.set(((e.clientX - b.left) / b.width) * 2 - 1, -((e.clientY - b.top) / b.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    const hit = ray.intersectObject(surface, false)[0];
    return hit ? hit.point : null;
  };

  // dragging a corner of the outline (listened to before the camera's controls, which it then holds off)
  let drag = null, fingers = 0, finding = false;
  cv.addEventListener("pointerdown", (e) => {
    fingers++;
    if (!edit || finding || fingers > 1) { if (drag) { drag = null; controls.enabled = true; } return; }
    const h = near(e, edit.handles);
    if (!h) return;
    drag = { h, id: e.pointerId, moved: false };
    controls.enabled = false;
    cv.setPointerCapture(e.pointerId);
  });
  cv.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const pt = onSurface(e);
    if (!pt) return;
    drag.h.position.copy(pt);
    drag.moved = true;
    redrawLine();
    draw();
  });
  const up = (e) => {
    fingers = Math.max(0, fingers - 1);
    if (!drag || e.pointerId !== drag.id) return;
    const d = drag;
    drag = null;
    controls.enabled = true;
    if (d.moved) {
      edit.changed = true;
      d.h.material.color.set(COLORS.unknown);                      // (judged again once saved)
      d.h.userData.point = { i: d.h.userData.i, x: W2(d.h.position)[0], y: W2(d.h.position)[1], status: "moved", dz_m: null };
      draw();
      onEdit && onEdit(edit.handles.map((h) => W2(h.position)));
    }
  };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", up);

  const controls = new OrbitControls(camera, cv);
  controls.target.copy(target);
  controls.enableDamping = false;
  controls.maxPolarAngle = Math.PI * 0.495;
  controls.minDistance = span / 60; controls.maxDistance = span * 4;
  controls.addEventListener("change", () => draw());
  controls.update();

  // selecting the outline's points (to delete them): a tap adds or takes out one, Shift-tap (or "between")
  // every point from the last one tapped, the shorter way round
  const paintSel = () => {
    if (!edit) return;
    edit.handles.forEach((h, k) => {
      const on = edit.sel.includes(k);
      h.scale.setScalar(on ? 1.7 : 1);
      if (on) { if (!h.userData.was) h.userData.was = h.material.color.getHex(); h.material.color.set(0xff3b30); }
      else if (h.userData.was != null) { h.material.color.set(h.userData.was); h.userData.was = null; }
    });
    draw();
    onSelectPoints && onSelectPoints(edit.sel.length);
  };
  const outlineXY = () => edit.handles.map((h) => W2(h.position));
  const tapPoint = (k, range) => {
    if (range && edit.sel.length) {
      for (const i of ringBetween(outlineXY(), edit.sel[edit.sel.length - 1], k)) if (!edit.sel.includes(i)) edit.sel.push(i);
      edit.sel = edit.sel.filter((i) => i !== k).concat([k]);
    } else edit.sel = edit.sel.includes(k) ? edit.sel.filter((i) => i !== k) : edit.sel.concat([k]);
    paintSel();
  };

  // Find: one finger taps a pile or drags a box; two fingers move and zoom (the camera's controls)
  const box = document.createElement("div");
  box.className = "v3box hidden";
  host.appendChild(box);
  let fdown = null;
  cv.addEventListener("pointerdown", (e) => {
    if (!finding) return;
    if (fingers > 1) { fdown = null; box.classList.add("hidden"); return; }
    fdown = { x: e.clientX, y: e.clientY, id: e.pointerId, moved: false };
  });
  cv.addEventListener("pointermove", (e) => {
    if (!finding || !fdown || e.pointerId !== fdown.id) return;
    if (Math.hypot(e.clientX - fdown.x, e.clientY - fdown.y) > 8) fdown.moved = true;
    if (!fdown.moved) return;
    const b = host.getBoundingClientRect();
    Object.assign(box.style, { left: Math.min(e.clientX, fdown.x) - b.left + "px", top: Math.min(e.clientY, fdown.y) - b.top + "px",
      width: Math.abs(e.clientX - fdown.x) + "px", height: Math.abs(e.clientY - fdown.y) + "px" });
    box.classList.remove("hidden");
  });
  cv.addEventListener("pointerup", (e) => {
    if (!finding || !fdown || e.pointerId !== fdown.id) return;
    const d = fdown; fdown = null; box.classList.add("hidden");
    if (!d.moved) { const pt = onSurface(e); if (pt) onFindTap && onFindTap(W2(pt)); return; }
    // the box's corners (and the middles of its sides) on the ground
    const xs = [d.x, e.clientX], ys = [d.y, e.clientY];
    const at = (x, y) => onSurface({ clientX: x, clientY: y });
    const mx = (xs[0] + xs[1]) / 2, my = (ys[0] + ys[1]) / 2;
    const ring = [[xs[0], ys[0]], [mx, ys[0]], [xs[1], ys[0]], [xs[1], my], [xs[1], ys[1]], [mx, ys[1]], [xs[0], ys[1]], [xs[0], my]]
      .map(([x, y]) => at(x, y)).filter(Boolean).map(W2);
    if (ring.length >= 3) onFindArea && onFindArea(ring);
  });
  cv.addEventListener("pointercancel", () => { fdown = null; box.classList.add("hidden"); });

  // found piles (Find), drawn over the surface: picked green, offered yellow, already outlined blue
  let foundLines = [];
  const setFound = (list) => {
    for (const l of foundLines) { scene.remove(l); l.geometry.dispose(); l.material.dispose(); }
    foundLines = [];
    for (const f of list || []) {
      const pts = f.polygon.map(([x, y]) => P(x, y, zAt(x, y)).add(new THREE.Vector3(0, lift * 2, 0)));
      pts.push(pts[0].clone());
      const color = f.pick ? 0x3ecf72 : f.replaces != null ? 0x5bc0eb : 0xf2c14e;
      const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color, depthTest: false }));
      l.renderOrder = 3; scene.add(l); foundLines.push(l);
    }
    draw();
  };

  // tapping a point (a tap, not a turn or a drag)
  let down = null, picked = null;
  cv.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
  cv.addEventListener("pointerup", (e) => {
    if (finding || !down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 8) return;
    if (edit && edit.picking) {
      const h = near(e, edit.handles);
      if (h) { tapPoint(edit.handles.indexOf(h), e.shiftKey); return; }
    }
    const best = near(e, dots);
    if (!best && onTapGround) { const pt = onSurface(e); if (pt) onTapGround(W2(pt)); }
    if (picked) picked.scale.setScalar(1);
    picked = best;
    if (best) best.scale.setScalar(1.8);
    draw();
    onPick && onPick(best ? best.userData : null);
  });

  const resize = () => {
    const w = host.clientWidth, h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); draw();
  };
  const ro = new ResizeObserver(resize); ro.observe(host);
  draw();
  void lengthName; void mPerLength;
  return {
    renderer, dots, camera,
    outline() { return edit ? edit.handles.map((h) => W2(h.position)) : null; },
    setFind(on) {
      finding = !!on;
      controls.touches.ONE = finding ? null : THREE.TOUCH.ROTATE;
      controls.mouseButtons.LEFT = finding ? null : THREE.MOUSE.ROTATE;
      if (!finding) { fdown = null; box.classList.add("hidden"); }
    },
    setFound,
    highlight(id) {
      for (const [pid, { line, color }] of lines) line.material.color.set(pid === id ? 0xffffff : color);
      draw();
    },
    setPicking(on) { if (!edit) return; edit.picking = !!on; if (!on) { edit.sel = []; paintSel(); } },
    selectBetween() {
      if (!edit || edit.sel.length < 2) return;
      const [a, b] = edit.sel.slice(-2);
      for (const i of ringBetween(outlineXY(), a, b)) if (!edit.sel.includes(i)) edit.sel.push(i);
      paintSel();
    },
    selected() { return edit ? edit.sel.length : 0; },
    deleteSelected() {
      if (!edit || !edit.sel.length || edit.handles.length - edit.sel.length < 3) return false;
      const gone = new Set(edit.sel);
      for (const k of gone) { const h = edit.handles[k]; scene.remove(h); const di = dots.indexOf(h); if (di >= 0) dots.splice(di, 1); }
      edit.handles = edit.handles.filter((_, k) => !gone.has(k));
      edit.handles.forEach((h, k) => { h.userData.i = k; });
      edit.sel = []; edit.changed = true;
      redrawLine(); paintSel();
      onEdit && onEdit(outlineXY());
      return true;
    },
    close() { ro.disconnect(); controls.dispose(); renderer.dispose(); geo.dispose(); renderer.domElement.remove(); },
  };
}
