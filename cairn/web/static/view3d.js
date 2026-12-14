// The 3D view of a survey's surface: the map draped over it, pile outlines and their toe points,
// coloured by whether each one is at ground level (core/groundcheck.py). Touch: one finger turns,
// two fingers zoom and move; tap a point to see how far it is above or below the ground.
import * as THREE from "./three.module.min.js";
import { OrbitControls } from "./OrbitControls.js";

export const COLORS = { ok: 0x2fbf71, high: 0xf2a53a, low: 0x4a90e2, shared: 0xb07cf2, unknown: 0x9a9a9a };

function decode(b64) {
  const s = atob(b64), u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  return new Float32Array(u.buffer);
}

export async function open3d(host, { terrain, check, piles, sel, lengthName, mPerLength, onPick }) {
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
  scene.add(new THREE.Mesh(geo, mat));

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
  for (const p of piles) {
    const inBox = p.polygon.some(([x, y]) => x >= x0 && x <= x1 && y >= y0 && y <= y1);
    if (!inBox) continue;
    const pts = p.polygon.map(([x, y]) => P(x, y, zAt(x, y)).add(new THREE.Vector3(0, lift, 0)));
    pts.push(pts[0].clone());
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.LineBasicMaterial({ color: p.id === sel ? 0xffffff : new THREE.Color(p.color), depthTest: false }));
    line.renderOrder = 2; scene.add(line);
    const res = check && check.piles[String(p.id)];
    if (!res) continue;
    for (const t of res.points) {
      const m = new THREE.Mesh(ball, new THREE.MeshLambertMaterial({ color: COLORS[t.status] || COLORS.unknown }));
      m.position.copy(P(t.x, t.y, t.z));
      m.userData = { pile: p, point: t };
      scene.add(m); dots.push(m);
    }
  }

  // camera: looking down at an angle on the selected pile, or the whole area
  const target = new THREE.Vector3(0, ((terrain.zmax + base) / 2 - base) * ex * 0.5, 0);
  camera.position.set(target.x - span * 0.15, target.y + span * 0.75, target.z + span * 0.85);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.copy(target);
  controls.enableDamping = false;
  controls.maxPolarAngle = Math.PI * 0.495;
  controls.minDistance = span / 60; controls.maxDistance = span * 4;
  controls.addEventListener("change", () => draw());
  controls.update();

  function draw() { if (raf) return; raf = requestAnimationFrame(() => { raf = 0; renderer.render(scene, camera); }); }

  // tapping a point (a tap, not a turn)
  const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
  let down = null, picked = null;
  renderer.domElement.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
  renderer.domElement.addEventListener("pointerup", (e) => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 8) return;
    const b = renderer.domElement.getBoundingClientRect();
    ndc.set(((e.clientX - b.left) / b.width) * 2 - 1, -((e.clientY - b.top) / b.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    // easy to hit with a finger: take the dot nearest the ray within a few dot sizes
    let best = null, bd = Infinity;
    for (const d of dots) {
      const dist = ray.ray.distanceToPoint(d.position);
      if (dist < r * 4 && dist < bd) { bd = dist; best = d; }
    }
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
    close() { ro.disconnect(); controls.dispose(); renderer.dispose(); geo.dispose(); renderer.domElement.remove(); },
  };
}
