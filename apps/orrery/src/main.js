import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';

import { CATS, SYSTEMS, SINGULARITY, OUTSIDE, FLOW_TYPES, FLOWS } from './data.js';
import {
  MODELS,
  makeBackdrop,
  makeBlackHole,
  makeMoon,
  makeOrbit,
  makeStar,
  makeStarfield,
  makeTenantShell,
  glowTexture,
  rng,
  uScale,
  uTime,
} from './models.js';

const SYSTEM_RADIUS = 84;
const HOME = new THREE.Vector3(0, 128, 252);
const FOV = 42;

// ---------- stage ----------

const canvas = document.getElementById('scene');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;

const scene = new THREE.Scene();
scene.background = new THREE.Color('#02030a');
const camera = new THREE.PerspectiveCamera(FOV, 1, 0.5, 5000);
camera.position.copy(HOME);

const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.07;
controls.minDistance = 6;
controls.maxDistance = 520;
controls.autoRotate = true;
controls.autoRotateSpeed = 0.22;
controls.addEventListener('start', () => (controls.autoRotate = false));

const labels = new CSS2DRenderer({ element: document.getElementById('labels') });

const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
const bloom = new UnrealBloomPass(new THREE.Vector2(1, 1), 0.5, 0.35, 0.5);
composer.addPass(bloom);
composer.addPass(new OutputPass());

scene.add(new THREE.AmbientLight('#8fa0d0', 0.22));
scene.add(makeStarfield());
scene.add(makeBackdrop());

// ---------- bodies ----------

// id -> { id, data, anchor, kind, color, pickR, tag, moons, parentId, update }
const bodies = new Map();
const pickables = [];
const pickMaterial = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false });

function tag(text, sub, cls = '') {
  const el = document.createElement('div');
  el.className = `tag ${cls}`;
  el.textContent = text;
  if (sub) {
    const s = document.createElement('small');
    s.textContent = sub;
    el.append(s);
  }
  return el;
}

function register({ id, data, anchor, built, color, kind, parentId, sub, star = false, far = Infinity }) {
  const pick = new THREE.Mesh(new THREE.SphereGeometry(built.pickR, 12, 8), pickMaterial);
  pick.userData.id = id;
  anchor.add(pick);
  pickables.push(pick);

  const el = tag(id, sub, star ? 'star' : '');
  const tagObj = new CSS2DObject(el);
  tagObj.position.set(0, -(built.pickR + (star ? 1.6 : 0.5)), 0);
  tagObj.center.set(0.5, 0);
  anchor.add(tagObj);

  const body = { id, data, anchor, color, kind, parentId, pickR: built.pickR, update: built.update, el, tagObj, far, moons: [], moonR: 0 };
  bodies.set(id, body);
  return body;
}

// Services circle their machine. Their names show only when it is in focus.
function addMoons(body, services, seed, base) {
  const r = rng(seed);
  services.forEach((svc, i) => {
    const color = CATS[svc.cat].color;
    const plane = new THREE.Group();
    plane.rotation.set((r() - 0.5) * 1.5, r() * Math.PI, (r() - 0.5) * 1.5);
    const mesh = makeMoon(color);
    plane.add(mesh);
    body.anchor.add(plane);

    const el = tag(svc.name, null, 'svc');
    el.style.setProperty('--c', color);
    const tagObj = new CSS2DObject(el);
    tagObj.visible = false;
    tagObj.center.set(0, 0.5);
    mesh.add(tagObj);

    const radius = base + (i % 3) * 0.75 + Math.floor(i / 3) * 0.28;
    body.moons.push({ mesh, tagObj, radius, phase: r() * Math.PI * 2, speed: (0.5 + r() * 0.35) / Math.sqrt(radius) });
    body.moonR = Math.max(body.moonR, radius);
  });
}

const blackHole = makeBlackHole();
scene.add(blackHole.object);
const singularity = register({
  id: 'singularity',
  data: SINGULARITY,
  anchor: blackHole.object,
  built: blackHole,
  color: '#ffb066',
  kind: 'hole',
  sub: 'NAS',
  star: true,
});
addMoons(singularity, SINGULARITY.services, 99, 28);
scene.add(makeOrbit(SYSTEM_RADIUS, '#8fa0d0', 0.08));

const systems = SYSTEMS.map((sys, si) => {
  const group = new THREE.Group();
  group.rotation.set([0.16, -0.2, 0.1][si], 0, [0.1, 0.14, -0.18][si]);
  scene.add(group);

  const star = makeStar(sys.color, sys.hot, sys.radius);
  group.add(star.object);
  register({ id: sys.id, data: sys, anchor: star.object, built: star, color: sys.color, kind: 'node', sub: sys.tenant ? `node · ${sys.tenant}` : 'node', star: true });

  const seen = new Set();
  let reach = 0;
  const vms = sys.vms.map((vm, vi) => {
    if (!seen.has(vm.orbit)) {
      seen.add(vm.orbit);
      group.add(makeOrbit(vm.orbit, sys.color));
    }
    reach = Math.max(reach, vm.orbit);
    const anchor = new THREE.Group();
    group.add(anchor);
    const built = MODELS[vm.model]();
    anchor.add(built.object);
    const body = register({ id: vm.id, data: vm, anchor, built, color: sys.color, kind: 'vm', parentId: sys.id, far: 330 });
    addMoons(body, vm.services, 100 + si * 10 + vi, built.pickR + 1.1);
    const shared = sys.vms.filter((v) => v.orbit === vm.orbit);
    return {
      body,
      radius: vm.orbit,
      speed: 3.2 / Math.pow(vm.orbit, 1.5),
      phase: shared.length > 1 ? (shared.indexOf(vm) / shared.length) * Math.PI * 2 : vi * 2.1 + si,
    };
  });

  if (sys.tenant) group.add(makeTenantShell(reach + 7, sys.color));
  return { sys, group, vms, angle: THREE.MathUtils.degToRad(sys.angle), height: [6, -9, 4][si], reach };
});

for (const o of OUTSIDE) {
  const built = MODELS[o.model]();
  const anchor = new THREE.Group();
  anchor.position.set(...o.pos);
  anchor.add(built.object);
  scene.add(anchor);
  register({ id: o.id, data: o, anchor, built, color: { quasar: '#8fc4ff', cloudflare: '#ff9a4d', github: '#7dffa8' }[o.id], kind: 'outside', sub: o.kind });
}

// ---------- flows ----------

const SEG = 40;
const typeKeys = Object.keys(FLOW_TYPES);
const flowOn = Object.fromEntries(typeKeys.map((k) => [k, true]));

const flows = FLOWS.map(([from, to, type], i) => {
  const color = FLOW_TYPES[type].color;
  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute('position', new THREE.BufferAttribute(new Float32Array((SEG + 1) * 3), 3));
  const line = new THREE.Line(lineGeo, new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.2, depthWrite: false, blending: THREE.AdditiveBlending }));
  line.frustumCulled = false;

  const n = 8;
  const dotGeo = new THREE.BufferGeometry();
  dotGeo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(n * 3), 3));
  const dots = new THREE.Points(
    dotGeo,
    new THREE.PointsMaterial({ color, map: glowTexture(), size: 1.3, sizeAttenuation: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending })
  );
  dots.frustumCulled = false;
  scene.add(line, dots);
  return { from: bodies.get(from), to: bodies.get(to), type, line, dots, n, lift: 0.14 + typeKeys.indexOf(type) * 0.045, offset: (i * 0.37) % 1 };
});

const _a = new THREE.Vector3();
const _b = new THREE.Vector3();
const _c = new THREE.Vector3();
const _p = new THREE.Vector3();
const bezier = (t, out) => {
  const k = 1 - t;
  return out.set(0, 0, 0).addScaledVector(_a, k * k).addScaledVector(_c, 2 * k * t).addScaledVector(_b, t * t);
};

function updateFlows(t) {
  for (const f of flows) {
    const on = flowOn[f.type];
    f.line.visible = f.dots.visible = on;
    if (!on) continue;
    f.from.anchor.getWorldPosition(_a);
    f.to.anchor.getWorldPosition(_b);
    const dist = _a.distanceTo(_b);
    _c.addVectors(_a, _b).multiplyScalar(0.5);
    _c.y += dist * f.lift;
    const lp = f.line.geometry.attributes.position;
    for (let i = 0; i <= SEG; i++) {
      bezier(i / SEG, _p);
      lp.setXYZ(i, _p.x, _p.y, _p.z);
    }
    lp.needsUpdate = true;

    // Even spacing in world units, so a long route carries more packets, not faster ones.
    const live = Math.min(f.n, Math.max(2, Math.round(dist / 16)));
    const dp = f.dots.geometry.attributes.position;
    const rate = 9 / dist;
    for (let i = 0; i < f.n; i++) {
      bezier((t * rate + f.offset + i / live) % 1, _p);
      dp.setXYZ(i, _p.x, _p.y, _p.z);
    }
    dp.needsUpdate = true;
    f.dots.geometry.setDrawRange(0, live);

    const touches = focus && (f.from === focus || f.to === focus || f.from.parentId === focus.id || f.to.parentId === focus.id);
    f.line.material.opacity = focus ? (touches ? 0.62 : 0.05) : 0.2;
    f.dots.material.opacity = focus ? (touches ? 1 : 0.18) : 0.9;
  }
}

// ---------- motion ----------

const _away = new THREE.Vector3();
const _tan = new THREE.Vector3();
const _star = new THREE.Vector3();
const _pos = new THREE.Vector3();
const _q = new THREE.Quaternion();
const ctx = { away: _away, tangent: _tan };

function updateWorld(t) {
  for (const s of systems) {
    const a = s.angle + t * 0.005;
    s.group.position.set(Math.cos(a) * SYSTEM_RADIUS, s.height, Math.sin(a) * SYSTEM_RADIUS);
    for (const v of s.vms) {
      const va = v.phase + t * v.speed;
      v.body.anchor.position.set(Math.cos(va) * v.radius, 0, Math.sin(va) * v.radius);
      v.va = va;
    }
  }
  scene.updateMatrixWorld();

  for (const s of systems) {
    s.group.getWorldPosition(_star);
    s.group.getWorldQuaternion(_q);
    for (const v of s.vms) {
      v.body.anchor.getWorldPosition(_pos);
      _away.subVectors(_pos, _star).normalize();
      _tan.set(-Math.sin(v.va), 0, Math.cos(v.va)).applyQuaternion(_q);
      v.body.update?.(t, ctx, camera);
    }
  }
  for (const b of bodies.values()) {
    if (b.kind !== 'vm') b.update?.(t, ctx, camera);
    for (const m of b.moons) {
      const ma = m.phase + t * m.speed;
      m.mesh.position.set(Math.cos(ma) * m.radius, 0, Math.sin(ma) * m.radius);
    }
  }
}

// ---------- focus ----------

let focus = null;
let fly = null;
const _last = new THREE.Vector3();
const _now = new THREE.Vector3();
const _off = new THREE.Vector3();
const ease = (x) => 1 - Math.pow(1 - x, 3);

function focusDistance(b) {
  if (b.kind === 'node') return systems.find((s) => s.sys.id === b.id).reach * 2.9;
  if (b.id === 'singularity') return 92;
  if (b.data.view) return b.data.view;
  return Math.max(b.pickR, b.moonR) * 4.4 + 6;
}

function select(id, { instant = false } = {}) {
  const next = id ? bodies.get(id) : null;
  if (focus) for (const m of focus.moons) m.tagObj.visible = false;
  focus = next;
  if (focus) for (const m of focus.moons) m.tagObj.visible = true;
  controls.autoRotate = false;

  const fromOffset = camera.position.clone().sub(controls.target);
  let toOffset;
  if (focus) {
    const dir = fromOffset.clone().normalize();
    dir.y = THREE.MathUtils.clamp(dir.y, 0.22, 0.6);
    if (focus.kind === 'vm') {
      // Stand on the star's side and a step round, so the machine is lit and its star is out of shot.
      scene.updateMatrixWorld();
      bodies.get(focus.parentId).anchor.getWorldPosition(dir).sub(focus.anchor.getWorldPosition(_p));
      dir.setY(0).normalize().applyAxisAngle(THREE.Object3D.DEFAULT_UP, 0.95).setY(0.4);
    }
    toOffset = dir.normalize().multiplyScalar(focusDistance(focus));
  } else {
    toOffset = HOME.clone();
  }
  fly = { t: instant ? 1 : 0, fromTarget: controls.target.clone(), fromOffset, toOffset };
  if (focus) focus.anchor.getWorldPosition(_last);

  renderPanel();
  for (const b of bodies.values()) b.el.classList.toggle('on', b === focus);
  document.querySelectorAll('.row').forEach((r) => r.setAttribute('aria-current', String(r.dataset.id === (id || '') && !!id)));
  history.replaceState(null, '', id ? `#${id}` : location.pathname + location.search);
}

function updateCamera(dt) {
  if (focus) focus.anchor.getWorldPosition(_now);
  else _now.set(0, 0, 0);

  if (fly) {
    fly.t = Math.min(1, fly.t + dt / 1.4);
    const e = ease(fly.t);
    controls.target.lerpVectors(fly.fromTarget, _now, e);
    _off.lerpVectors(fly.fromOffset, fly.toOffset, e);
    // Keep the arc's length honest, so the camera swings round rather than cutting through.
    _off.setLength(THREE.MathUtils.lerp(fly.fromOffset.length(), fly.toOffset.length(), e));
    camera.position.copy(controls.target).add(_off);
    if (fly.t === 1) fly = null;
  } else if (focus) {
    // Ride along with a body in orbit; the pointer still orbits and zooms around it.
    camera.position.add(_off.subVectors(_now, _last));
    controls.target.copy(_now);
  }
  _last.copy(_now);
  controls.update();
}

// ---------- picking ----------

const ray = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let hovered = null;
let down = null;

function pickAt(ev) {
  const r = canvas.getBoundingClientRect();
  pointer.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(pointer, camera);
  const hit = ray.intersectObjects(pickables, false)[0];
  return hit ? bodies.get(hit.object.userData.id) : null;
}

canvas.addEventListener('pointermove', (ev) => {
  if (ev.buttons) return;
  const b = pickAt(ev);
  if (b === hovered) return;
  if (hovered && hovered !== focus) hovered.el.classList.remove('on');
  hovered = b;
  if (b) b.el.classList.add('on');
  canvas.style.cursor = b ? 'pointer' : 'grab';
});
canvas.addEventListener('pointerdown', (ev) => (down = [ev.clientX, ev.clientY]));
canvas.addEventListener('pointerup', (ev) => {
  if (!down || Math.hypot(ev.clientX - down[0], ev.clientY - down[1]) > 5) return;
  const b = pickAt(ev);
  // A click on empty sky lets go of the selection.
  if (b) select(b.id);
  else if (focus) select(null);
});
window.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') select(null);
  if (ev.key === ' ' && ev.target === document.body) {
    ev.preventDefault();
    togglePause();
  }
});

// ---------- chrome ----------

const h = (tagName, props = {}, ...kids) => {
  const el = Object.assign(document.createElement(tagName), props);
  el.append(...kids.filter((k) => k != null));
  return el;
};
const swatch = (color) => {
  const i = document.createElement('i');
  i.style.setProperty('--c', color);
  return i;
};

function row(id, color, vm) {
  const b = h('button', { className: `row${vm ? ' vm' : ''}`, type: 'button' }, vm ? null : swatch(color), id);
  b.dataset.id = id;
  return b;
}

const list = document.getElementById('chart-list');
list.append(h('h2', { textContent: 'Storage' }), row('singularity', '#ffb066'));
for (const s of SYSTEMS) {
  list.append(h('h2', { textContent: s.tenant ? `Node · tenant ${s.tenant}` : 'Node' }), row(s.id, s.color), ...s.vms.map((v) => row(v.id, s.color, true)));
}
list.append(h('h2', { textContent: 'Beyond the lab' }), ...OUTSIDE.map((o) => row(o.id, bodies.get(o.id).color)));
document.querySelector('.chart').addEventListener('click', (ev) => {
  const b = ev.target.closest('.row');
  if (b) select(b.dataset.id || null);
});

const panel = document.getElementById('panel');
function renderPanel() {
  panel.hidden = !focus;
  if (!focus) return;
  const d = focus.data;
  panel.style.setProperty('--c', focus.color);
  const kind = focus.kind === 'vm' ? `machine on ${focus.parentId}` : d.kind;
  const kids = [
    h('div', { className: 'kind', textContent: kind }),
    h('h2', { textContent: focus.id }),
    h('p', { className: 'role', textContent: d.role || d.blurb }),
  ];
  if (d.why) kids.push(h('p', { className: 'why', textContent: d.why }));
  if (d.facts) kids.push(h('ul', { className: 'facts' }, ...d.facts.map((f) => h('li', { textContent: f }))));

  if (d.vms) {
    kids.push(h('h3', { textContent: 'Machines' }));
    kids.push(h('table', {}, ...d.vms.map((v) => h('tr', {}, h('td', {}, swatch(focus.color)), h('td', {}, v.id, h('span', { className: 'note', textContent: v.role }))))));
  }
  if (d.services?.length) {
    kids.push(h('h3', { textContent: `Services · ${d.services.length}` }));
    kids.push(
      h(
        'table',
        {},
        ...d.services.map((s) =>
          h(
            'tr',
            {},
            h('td', {}, swatch(CATS[s.cat].color)),
            h('td', {}, s.name, s.note ? h('span', { className: 'note', textContent: s.note }) : null),
            h('td', { className: 'port', textContent: s.port ? `:${s.port}` : '' })
          )
        )
      )
    );
  }
  const links = FLOWS.filter(([a, b]) => a === focus.id || b === focus.id);
  if (links.length) {
    kids.push(h('h3', { textContent: 'Flows' }));
    kids.push(
      h(
        'ul',
        { className: 'links' },
        ...links.map(([a, b, type]) => h('li', {}, swatch(FLOW_TYPES[type].color), a === focus.id ? `to ${b}` : `from ${a}`, ` · ${FLOW_TYPES[type].label}`))
      )
    );
  }
  const close = h('button', { className: 'btn close', type: 'button', textContent: 'Close' });
  close.addEventListener('click', () => select(null));
  panel.replaceChildren(close, ...kids);
  panel.scrollTop = 0;
}

const flowBar = document.getElementById('flows');
for (const k of typeKeys) {
  const b = h('button', { className: 'flow', type: 'button', title: FLOW_TYPES[k].hint }, swatch(FLOW_TYPES[k].color), FLOW_TYPES[k].label);
  b.setAttribute('aria-pressed', 'true');
  b.addEventListener('click', () => {
    flowOn[k] = !flowOn[k];
    b.setAttribute('aria-pressed', String(flowOn[k]));
  });
  flowBar.append(b);
}

let paused = false;
const pauseBtn = document.getElementById('pause');
function togglePause() {
  paused = !paused;
  pauseBtn.textContent = paused ? 'Play' : 'Pause';
  pauseBtn.setAttribute('aria-pressed', String(paused));
}
pauseBtn.addEventListener('click', togglePause);
document.getElementById('home').addEventListener('click', () => select(null));

// ---------- loop ----------

function resize() {
  const w = window.innerWidth;
  const hgt = window.innerHeight;
  renderer.setSize(w, hgt, false);
  composer.setSize(w, hgt);
  labels.setSize(w, hgt);
  camera.aspect = w / hgt;
  camera.updateProjectionMatrix();
  uScale.value = (hgt * renderer.getPixelRatio()) / (2 * Math.tan(THREE.MathUtils.degToRad(FOV / 2)));
}
window.addEventListener('resize', resize);
resize();

const clock = new THREE.Clock();
// Start a little way in, so the orbits are not all lined up at their phases.
let t = 40;
const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0.25 : 1;

function frame() {
  const dt = Math.min(clock.getDelta(), 0.1);
  if (!paused) t += dt * calm;
  uTime.value = t;

  updateWorld(t);
  updateCamera(dt);
  updateFlows(t);

  for (const b of bodies.values()) {
    if (b.far !== Infinity) b.tagObj.visible = b === focus || b.anchor.getWorldPosition(_p).distanceTo(camera.position) < b.far;
  }

  composer.render();
  labels.render(scene, camera);
  requestAnimationFrame(frame);
}

const start = decodeURIComponent(location.hash.slice(1));
if (bodies.has(start)) {
  updateWorld(t);
  select(start, { instant: true });
}
frame();

window.orrery = { select, bodies };
