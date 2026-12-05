// The things in the sky. Each builder returns { object, pickR, update? }.
// update(t, ctx) gets ctx = { away, tangent }: world-space unit vectors pointing
// away from the body's star and along its orbit.
import * as THREE from 'three';

export const uTime = { value: 0 };
// World-size points: gl_PointSize = size * uScale / depth.
export const uScale = { value: 800 };

const NOISE = /* glsl */ `
float hash(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float noise(vec3 x){
  vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z);
}
float fbm(vec3 p){ float a = 0.5, s = 0.0; for (int i = 0; i < 4; i++) { s += a * noise(p); p *= 2.02; a *= 0.5; } return s; }
mat2 rot(float a){ float c = cos(a), s = sin(a); return mat2(c, -s, s, c); }
`;

export function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const additive = { transparent: true, depthWrite: false, blending: THREE.AdditiveBlending };

let glowTex;
export function glowTexture() {
  if (glowTex) return glowTex;
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d');
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, 'rgba(255,255,255,1)');
  grad.addColorStop(0.18, 'rgba(255,255,255,0.55)');
  grad.addColorStop(0.45, 'rgba(255,255,255,0.14)');
  grad.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  glowTex = new THREE.CanvasTexture(c);
  glowTex.colorSpace = THREE.SRGBColorSpace;
  return glowTex;
}

export function glow(color, size, opacity = 1) {
  const m = new THREE.SpriteMaterial({ map: glowTexture(), color, opacity, ...additive });
  const sp = new THREE.Sprite(m);
  sp.scale.setScalar(size);
  return sp;
}

const softPointsMaterial = (opacity) =>
  new THREE.ShaderMaterial({
    ...additive,
    uniforms: { uScale, uOpacity: { value: opacity } },
    vertexShader: /* glsl */ `
      attribute vec3 aColor; attribute float aSize; uniform float uScale; varying vec3 vC;
      void main(){ vC = aColor; vec4 mv = modelViewMatrix * vec4(position, 1.0);
        gl_PointSize = aSize * uScale / -mv.z; gl_Position = projectionMatrix * mv; }`,
    fragmentShader: /* glsl */ `
      uniform float uOpacity; varying vec3 vC;
      void main(){ float d = length(gl_PointCoord - 0.5) * 2.0; float a = smoothstep(1.0, 0.0, d);
        gl_FragColor = vec4(vC, a * a * uOpacity); }`,
  });

// ---------- sky ----------

export function makeStarfield(count = 7000) {
  const r = rng(7);
  const pos = new Float32Array(count * 3);
  const col = new Float32Array(count * 3);
  const size = new Float32Array(count);
  const tints = [
    [1, 1, 1],
    [0.75, 0.84, 1],
    [1, 0.9, 0.78],
    [1, 0.76, 0.66],
  ];
  for (let i = 0; i < count; i++) {
    const u = r() * 2 - 1;
    const th = r() * Math.PI * 2;
    // Thicker toward one plane, so the sky has a band to it.
    const y = u * (0.35 + 0.65 * r());
    const s = Math.sqrt(1 - y * y);
    const d = 900 + r() * 900;
    pos.set([Math.cos(th) * s * d, y * d, Math.sin(th) * s * d], i * 3);
    const tint = tints[Math.floor(r() * tints.length)];
    const b = 0.35 + r() * r() * 1.4;
    col.set([tint[0] * b, tint[1] * b, tint[2] * b], i * 3);
    size[i] = 1 + r() * r() * 2.6;
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('aColor', new THREE.BufferAttribute(col, 3));
  g.setAttribute('aSize', new THREE.BufferAttribute(size, 1));
  const m = new THREE.ShaderMaterial({
    ...additive,
    uniforms: { time: uTime, uPx: { value: Math.min(window.devicePixelRatio, 2) } },
    vertexShader: /* glsl */ `
      attribute vec3 aColor; attribute float aSize; uniform float time; uniform float uPx; varying vec3 vC;
      void main(){ vC = aColor * (0.9 + 0.1 * sin(time * 0.7 + aSize * 50.0));
        gl_PointSize = aSize * uPx; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: /* glsl */ `
      varying vec3 vC;
      void main(){ float d = length(gl_PointCoord - 0.5) * 2.0; gl_FragColor = vec4(vC, smoothstep(1.0, 0.2, d)); }`,
  });
  const p = new THREE.Points(g, m);
  p.rotation.z = 0.5;
  p.frustumCulled = false;
  return p;
}

export function makeBackdrop() {
  const group = new THREE.Group();
  const r = rng(21);
  const clouds = [
    ['#5a2a8c', [-700, 160, -900], 1300],
    ['#1f5c8a', [900, -200, -500], 1200],
    ['#8a2a55', [300, 320, 1000], 1100],
    ['#1d7a70', [-900, -260, 500], 1000],
  ];
  for (const [color, at, size] of clouds) {
    for (let i = 0; i < 4; i++) {
      const sp = glow(color, size * (0.5 + r() * 0.7), 0.1 + r() * 0.08);
      sp.position.set(at[0] + (r() - 0.5) * size * 0.6, at[1] + (r() - 0.5) * size * 0.3, at[2] + (r() - 0.5) * size * 0.6);
      group.add(sp);
    }
  }
  return group;
}

// ---------- the singularity ----------

export function makeBlackHole() {
  const group = new THREE.Group();
  const tilt = new THREE.Group();
  tilt.rotation.set(0.14, 0, 0.08);
  group.add(tilt);

  const hole = new THREE.Mesh(new THREE.SphereGeometry(6, 48, 32), new THREE.MeshBasicMaterial({ color: 0x000000 }));
  group.add(hole);

  const IN = 7.4;
  const OUT = 25;
  const disk = new THREE.Mesh(
    new THREE.RingGeometry(IN, OUT, 160, 1),
    new THREE.ShaderMaterial({
      ...additive,
      side: THREE.DoubleSide,
      uniforms: { time: uTime },
      vertexShader: /* glsl */ `
        varying vec2 vP;
        void main(){ vP = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: /* glsl */ `
        ${NOISE}
        uniform float time; varying vec2 vP;
        void main(){
          float r = length(vP); float a = atan(vP.y, vP.x);
          float u = (r - ${IN.toFixed(1)}) / ${(OUT - IN).toFixed(1)};
          vec2 q1 = rot(time * 0.30 + 2.6 * log(r)) * vP;
          vec2 q2 = rot(time * 0.17 + 4.2 * log(r)) * vP;
          float n = fbm(vec3(q1 * 0.5, time * 0.04)) * 0.7 + fbm(vec3(q2 * 1.2, 3.0 + time * 0.06)) * 0.55;
          float lanes = 0.6 + 0.4 * sin(r * 2.4 + n * 5.0);
          float heat = pow(1.0 - u, 1.6);
          vec3 col = mix(vec3(0.95, 0.22, 0.05), vec3(1.0, 0.72, 0.36), heat);
          col = mix(col, vec3(1.0, 0.97, 0.92), pow(heat, 5.0));
          float alpha = smoothstep(0.0, 0.05, u) * smoothstep(1.0, 0.45, u) * (0.08 + n * n * 1.15) * lanes;
          float doppler = 1.0 + 0.6 * cos(a - 0.6);
          gl_FragColor = vec4(col * doppler * (0.3 + heat * 0.95), alpha);
        }`,
    })
  );
  disk.rotation.x = -Math.PI / 2;
  tilt.add(disk);

  // The far side of the disk, bent over the top of the hole by its gravity.
  const lens = new THREE.Mesh(
    new THREE.RingGeometry(6.05, 7.5, 128, 1),
    new THREE.ShaderMaterial({
      ...additive,
      side: THREE.DoubleSide,
      vertexShader: /* glsl */ `
        varying vec2 vP;
        void main(){ vP = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: /* glsl */ `
        varying vec2 vP;
        void main(){ float r = length(vP); float u = (r - 6.05) / 1.45;
          float a = pow(1.0 - u, 3.0) * smoothstep(0.0, 0.06, u);
          gl_FragColor = vec4(vec3(1.0, 0.82, 0.58) * 1.15, a); }`,
    })
  );
  group.add(lens);

  group.add(glow('#ff8a3c', 64, 0.09));

  // Matter spiralling in from the systems.
  const N = 1300;
  const r = rng(3);
  const seed = new Float32Array(N * 3);
  for (let i = 0; i < N * 3; i++) seed[i] = r();
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(N * 3), 3));
  g.setAttribute('aSeed', new THREE.BufferAttribute(seed, 3));
  const infall = new THREE.Points(
    g,
    new THREE.ShaderMaterial({
      ...additive,
      uniforms: { time: uTime, uScale },
      vertexShader: /* glsl */ `
        attribute vec3 aSeed; uniform float time; uniform float uScale; varying float vL; varying float vA;
        void main(){
          float life = fract(aSeed.x + time * 0.012 * (0.5 + aSeed.z));
          float r = mix(66.0, 8.0, pow(life, 0.8));
          float ang = aSeed.y * 6.2832 + life * life * 14.0 + time * 0.02;
          vec3 p = vec3(cos(ang) * r, (aSeed.z - 0.5) * r * 0.07, sin(ang) * r);
          vL = life; vA = smoothstep(0.0, 0.12, life) * (1.0 - smoothstep(0.93, 1.0, life));
          vec4 mv = modelViewMatrix * vec4(p, 1.0);
          gl_PointSize = (0.16 + life * 0.3) * uScale / -mv.z; gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: /* glsl */ `
        varying float vL; varying float vA;
        void main(){ float d = length(gl_PointCoord - 0.5) * 2.0;
          vec3 c = mix(vec3(0.45, 0.6, 1.0), vec3(1.0, 0.6, 0.25), smoothstep(0.3, 0.95, vL));
          gl_FragColor = vec4(c, smoothstep(1.0, 0.0, d) * vA * 0.4); }`,
    })
  );
  infall.frustumCulled = false;
  tilt.add(infall);

  const light = new THREE.PointLight('#ff9a55', 40, 0, 1.2);
  group.add(light);

  return {
    object: group,
    pickR: 9,
    update(t, ctx, camera) {
      lens.quaternion.copy(camera.quaternion);
    },
  };
}

// ---------- stars (the nodes) ----------

export function makeStar(color, hot, radius) {
  const group = new THREE.Group();
  const mesh = new THREE.Mesh(
    new THREE.SphereGeometry(radius, 48, 32),
    new THREE.ShaderMaterial({
      uniforms: { time: uTime, c1: { value: new THREE.Color(color) }, c2: { value: new THREE.Color(hot) } },
      vertexShader: /* glsl */ `
        varying vec3 vP; varying vec3 vN;
        void main(){ vP = position; vN = normalize(normalMatrix * normal);
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: /* glsl */ `
        ${NOISE}
        uniform float time; uniform vec3 c1; uniform vec3 c2; varying vec3 vP; varying vec3 vN;
        void main(){
          float n = fbm(vP * 0.9 + vec3(0.0, time * 0.06, time * 0.04));
          float cells = fbm(vP * 2.6 - vec3(time * 0.09));
          float h = smoothstep(0.25, 0.8, n * 0.6 + cells * 0.5);
          float rim = pow(1.0 - max(dot(vN, vec3(0.0, 0.0, 1.0)), 0.0), 2.0);
          vec3 col = mix(c1 * 0.5, mix(c1, c2, 0.6) * 1.05, h) + c1 * rim * 0.6;
          gl_FragColor = vec4(col, 1.0);
        }`,
    })
  );
  group.add(mesh);
  group.add(glow(color, radius * 6, 0.15));
  group.add(new THREE.PointLight(hot, 110, 0, 1.25));
  return { object: group, pickR: radius * 1.3 };
}

// ---------- planets ----------

function planetTexture(palette, seed, { bands = 14, blotches = 60 } = {}) {
  const r = rng(seed);
  const c = document.createElement('canvas');
  c.width = 512;
  c.height = 256;
  const g = c.getContext('2d');
  let y = 0;
  while (y < 256) {
    const h = 256 / bands * (0.4 + r() * 1.4);
    g.fillStyle = palette[Math.floor(r() * palette.length)];
    g.fillRect(0, y, 512, h + 1);
    y += h;
  }
  for (let i = 0; i < blotches; i++) {
    g.globalAlpha = 0.1 + r() * 0.25;
    g.fillStyle = palette[Math.floor(r() * palette.length)];
    g.beginPath();
    g.ellipse(r() * 512, r() * 256, 10 + r() * 50, 3 + r() * 14, 0, 0, Math.PI * 2);
    g.fill();
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = THREE.RepeatWrapping;
  return t;
}

function planet(radius, palette, seed, opts) {
  return new THREE.Mesh(
    new THREE.SphereGeometry(radius, 48, 32),
    new THREE.MeshStandardMaterial({ map: planetTexture(palette, seed, opts), roughness: 0.9, metalness: 0 })
  );
}

const std = (color, emissive, emissiveIntensity = 0.4, extra = {}) =>
  new THREE.MeshStandardMaterial({ color, emissive, emissiveIntensity, roughness: 0.5, metalness: 0.4, ...extra });

const _m = new THREE.Matrix4();
const _o = new THREE.Vector3();
// Point the object's +z along `fwd` with `up` as its up.
function aim(object, fwd, up) {
  _m.lookAt(fwd, _o, up); // builds a basis whose +z is `fwd`
  object.quaternion.setFromRotationMatrix(_m);
  if (object.parent) {
    const q = object.parent.getWorldQuaternion(new THREE.Quaternion()).invert();
    object.quaternion.premultiply(q);
  }
}

export const MODELS = {
  // jwst: eighteen gold hexagons on a five-layer sunshield, shield to the star.
  telescope() {
    const model = new THREE.Group();
    const gold = std('#ffcc55', '#a86a00', 0.75, { metalness: 0.55, roughness: 0.28 });
    const s = 0.36;
    const hex = new THREE.CylinderGeometry(s * 0.95, s * 0.95, 0.05, 6);
    hex.rotateX(Math.PI / 2);
    const mirror = new THREE.Group();
    for (let q = -2; q <= 2; q++) {
      for (let r = -2; r <= 2; r++) {
        const d = Math.max(Math.abs(q), Math.abs(r), Math.abs(q + r));
        if (d === 0 || d > 2) continue;
        const m = new THREE.Mesh(hex, gold);
        m.position.set(s * Math.sqrt(3) * (q + r / 2), s * 1.5 * r, 0);
        mirror.add(m);
      }
    }
    mirror.position.y = 0.55;
    mirror.rotation.x = -0.12;
    model.add(mirror);

    const strut = std('#2a2c36', '#000000', 0);
    const secondary = new THREE.Mesh(new THREE.CylinderGeometry(0.2, 0.2, 0.04, 16).rotateX(Math.PI / 2), gold);
    secondary.position.set(0, 0.55, 2.0);
    model.add(secondary);
    for (const [x, y] of [
      [-1.1, 1.3],
      [1.1, 1.3],
      [0, -0.75],
    ]) {
      const from = new THREE.Vector3(x, y + 0.2, 0);
      const to = secondary.position;
      const len = from.distanceTo(to);
      const bar = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.02, len, 5), strut);
      bar.position.copy(from).lerp(to, 0.5);
      bar.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), to.clone().sub(from).normalize());
      model.add(bar);
    }

    const kite = new THREE.Shape();
    kite.moveTo(0, 2.9);
    kite.lineTo(1.55, 0);
    kite.lineTo(0, -2.9);
    kite.lineTo(-1.55, 0);
    kite.closePath();
    const kiteGeo = new THREE.ShapeGeometry(kite);
    kiteGeo.rotateX(-Math.PI / 2);
    kiteGeo.rotateY(Math.PI / 2);
    for (let i = 0; i < 5; i++) {
      const layer = new THREE.Mesh(
        kiteGeo,
        std(i === 0 ? '#e7d3f2' : '#b79ad0', '#6b3f8a', 0.5 - i * 0.06, { side: THREE.DoubleSide, roughness: 0.35 })
      );
      layer.position.y = -0.95 - i * 0.1;
      layer.scale.setScalar(1 + i * 0.035);
      model.add(layer);
    }
    return {
      object: model,
      pickR: 2.9,
      update(t, { away, tangent }) {
        // Shield (the model's -y) to the star, mirror looking along the orbit.
        aim(model, tangent, away);
      },
    };
  },

  // ark: a long hull with a turning habitat ring.
  ark() {
    const model = new THREE.Group();
    const hull = new THREE.Mesh(new THREE.CapsuleGeometry(0.55, 3.2, 8, 20).rotateX(Math.PI / 2), std('#ece6d8', '#4a3c22', 0.5));
    model.add(hull);
    const amber = std('#ffb84d', '#ff9a1f', 1.6);
    for (const z of [1.15, -0.9]) {
      const band = new THREE.Mesh(new THREE.CylinderGeometry(0.57, 0.57, 0.12, 24).rotateX(Math.PI / 2), amber);
      band.position.z = z;
      model.add(band);
    }
    const ring = new THREE.Group();
    ring.add(new THREE.Mesh(new THREE.TorusGeometry(1.35, 0.11, 10, 48), std('#cfd4e2', '#2c3550', 0.6)));
    for (let i = 0; i < 4; i++) {
      const spoke = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 2.7, 6), std('#9aa2b8', '#000000', 0));
      spoke.rotation.z = (i * Math.PI) / 4;
      ring.add(spoke);
    }
    ring.position.z = 0.15;
    model.add(ring);
    const nozzle = new THREE.Mesh(new THREE.ConeGeometry(0.45, 0.7, 20, 1, true).rotateX(Math.PI / 2), std('#3a3f50', '#ff8a2a', 0.8, { side: THREE.DoubleSide }));
    nozzle.position.z = -2.35;
    model.add(nozzle);
    const flame = glow('#ffb060', 2.4, 0.9);
    flame.position.z = -2.8;
    model.add(flame);
    return {
      object: model,
      pickR: 2.5,
      update(t, { away, tangent }) {
        aim(model, tangent, away);
        ring.rotation.z = t * 0.5;
      },
    };
  },

  // horizon: a gate. What comes in from outside comes through it.
  gate() {
    const model = new THREE.Group();
    model.add(new THREE.Mesh(new THREE.TorusGeometry(1.75, 0.15, 14, 72), std('#3b3550', '#ff5fd0', 0.35, { metalness: 0.7, roughness: 0.3 })));
    const lamp = std('#ffd0f4', '#ff7ad9', 2.2);
    const lamps = new THREE.Group();
    for (let i = 0; i < 12; i++) {
      const b = new THREE.Mesh(new THREE.BoxGeometry(0.16, 0.34, 0.34), lamp);
      const a = (i / 12) * Math.PI * 2;
      b.position.set(Math.cos(a) * 1.75, Math.sin(a) * 1.75, 0);
      b.rotation.z = a;
      lamps.add(b);
    }
    model.add(lamps);
    const portal = new THREE.Mesh(
      new THREE.CircleGeometry(1.62, 64),
      new THREE.ShaderMaterial({
        ...additive,
        side: THREE.DoubleSide,
        uniforms: { time: uTime },
        vertexShader: /* glsl */ `varying vec2 vUv; void main(){ vUv = uv * 2.0 - 1.0; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
        fragmentShader: /* glsl */ `
          ${NOISE}
          uniform float time; varying vec2 vUv;
          void main(){ float r = length(vUv);
            vec2 q = rot(time * 0.25 + r * 2.5) * vUv;
            float n = fbm(vec3(q * 3.0, time * 0.15));
            vec3 col = mix(vec3(0.25, 0.3, 1.0), vec3(1.0, 0.35, 0.85), n + r * 0.3);
            float a = (0.18 + n * 0.8) * smoothstep(1.0, 0.75, r) * (0.35 + 0.65 * r);
            gl_FragColor = vec4(col * 1.5, a); }`,
      })
    );
    model.add(portal);
    return {
      object: model,
      pickR: 2.3,
      update(t, { away, tangent }) {
        aim(model, away, tangent);
        lamps.rotation.z = t * 0.15;
      },
    };
  },

  // magnetosphere: a blue world inside its field lines.
  magnetosphere() {
    const model = new THREE.Group();
    const R = 1.25;
    const body = planet(R, ['#1c4f9c', '#2f74c0', '#1a3d7a', '#3d8fd1', '#dfeaf5', '#2a6a4a'], 11, { bands: 9, blotches: 90 });
    model.add(body);
    model.add(glow('#5fb4ff', R * 3.4, 0.35));
    const lines = new THREE.Group();
    for (const [L, n, op] of [
      [2.3, 8, 0.5],
      [3.5, 8, 0.28],
    ]) {
      const t0 = Math.asin(Math.sqrt(R / L)) + 0.02;
      const pts = [];
      for (let i = 0; i <= 40; i++) {
        const th = t0 + (i / 40) * (Math.PI - 2 * t0);
        const rr = L * Math.sin(th) ** 2;
        pts.push(new THREE.Vector3(rr * Math.sin(th), rr * Math.cos(th), 0));
      }
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      for (let k = 0; k < n; k++) {
        const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: '#7fd8ff', opacity: op, ...additive }));
        line.rotation.y = (k / n) * Math.PI * 2 + (L > 3 ? Math.PI / n : 0);
        lines.add(line);
      }
    }
    model.add(lines);
    model.rotation.z = 0.3;
    return {
      object: model,
      pickR: 2.6,
      update(t) {
        body.rotation.y = t * 0.12;
        lines.rotation.y = t * 0.03;
      },
    };
  },

  // nebula: a cloud where stars form. The apps are the stars in it.
  nebula() {
    const model = new THREE.Group();
    const r = rng(42);
    const N = 1100;
    const pos = new Float32Array(N * 3);
    const col = new Float32Array(N * 3);
    const size = new Float32Array(N);
    const tints = [new THREE.Color('#ff5fb0'), new THREE.Color('#8a5cff'), new THREE.Color('#3fd0d8'), new THREE.Color('#ff9a6a')];
    const gauss = () => Math.sqrt(-2 * Math.log(1 - r())) * Math.cos(Math.PI * 2 * r());
    for (let i = 0; i < N; i++) {
      // Three lobes, so it reads as a cloud and not a ball.
      const lobe = i % 3;
      const c = [
        [0, 0, 0],
        [1.1, 0.4, -0.3],
        [-0.9, -0.3, 0.5],
      ][lobe];
      pos.set([c[0] + gauss() * 0.85, c[1] + gauss() * 0.55, c[2] + gauss() * 0.75], i * 3);
      const tint = tints[(lobe + (r() < 0.25 ? 3 : 0)) % 4].clone().lerp(tints[Math.floor(r() * 4)], r() * 0.4);
      col.set([tint.r, tint.g, tint.b], i * 3);
      size[i] = 0.5 + r() * 1.3;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('aColor', new THREE.BufferAttribute(col, 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(size, 1));
    const cloud = new THREE.Points(g, softPointsMaterial(0.038));
    model.add(cloud);
    model.add(glow('#ffd9ee', 0.9, 0.45));
    return {
      object: model,
      pickR: 2.6,
      update(t) {
        cloud.rotation.y = t * 0.05;
        cloud.rotation.x = Math.sin(t * 0.03) * 0.2;
      },
    };
  },

  // aurora: a dark world with curtains of light at both poles.
  aurora() {
    const model = new THREE.Group();
    const R = 1.3;
    const body = planet(R, ['#1b2f4a', '#24405f', '#172a44', '#2f5273', '#1d3a52'], 5, { bands: 7, blotches: 40 });
    model.add(body);
    const curtain = () =>
      new THREE.Mesh(
        new THREE.CylinderGeometry(0.5, 0.82, 0.75, 96, 1, true),
        new THREE.ShaderMaterial({
          ...additive,
          side: THREE.DoubleSide,
          uniforms: { time: uTime },
          vertexShader: /* glsl */ `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
          fragmentShader: /* glsl */ `
            ${NOISE}
            uniform float time; varying vec2 vUv;
            void main(){ float a = vUv.x * 6.2832;
              float n = fbm(vec3(cos(a) * 2.5, sin(a) * 2.5, time * 0.25));
              float rays = noise(vec3(cos(a) * 14.0, sin(a) * 14.0, time * 0.5));
              vec3 col = mix(vec3(0.2, 1.0, 0.55), vec3(0.85, 0.3, 1.0), smoothstep(0.25, 1.0, vUv.y));
              float alpha = smoothstep(0.0, 0.12, vUv.y) * pow(1.0 - vUv.y, 1.3) * (0.15 + n * 1.3) * (0.5 + rays);
              gl_FragColor = vec4(col * 1.05, alpha * 0.8); }`,
        })
      );
    const north = curtain();
    north.position.y = 1.32;
    const south = curtain();
    south.position.y = -1.32;
    south.rotation.x = Math.PI;
    model.add(north, south);
    model.add(glow('#49ffa0', R * 3.2, 0.2));
    model.rotation.z = 0.42;
    return {
      object: model,
      pickR: 2.3,
      update(t) {
        body.rotation.y = t * 0.1;
      },
    };
  },

  // qnta-*: cut the same, as interchangeable machines are.
  crystal() {
    const model = new THREE.Group();
    const gem = new THREE.Mesh(
      new THREE.IcosahedronGeometry(1.05, 0),
      new THREE.MeshStandardMaterial({ color: '#d9d4ff', emissive: '#6a4cff', emissiveIntensity: 0.45, roughness: 0.25, metalness: 0.3, flatShading: true })
    );
    gem.scale.y = 1.3;
    model.add(gem);
    model.add(glow('#a98bff', 4.2, 0.3));
    return {
      object: model,
      pickR: 1.7,
      update(t) {
        gem.rotation.y = t * 0.3;
      },
    };
  },

  // quasar: a bright core and two jets, far off.
  quasar() {
    const model = new THREE.Group();
    model.add(glow('#ffffff', 9, 1));
    model.add(glow('#8fc4ff', 34, 0.5));
    const jetMat = new THREE.ShaderMaterial({
      ...additive,
      side: THREE.DoubleSide,
      uniforms: { time: uTime },
      vertexShader: /* glsl */ `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: /* glsl */ `
        ${NOISE}
        uniform float time; varying vec2 vUv;
        void main(){ float n = noise(vec3(vUv.x * 12.0, vUv.y * 8.0 + time * 0.8, 0.0));
          gl_FragColor = vec4(vec3(0.55, 0.75, 1.0) * 1.8, pow(vUv.y, 2.2) * (0.2 + n * 0.3)); }`,
    });
    const up = new THREE.Mesh(new THREE.ConeGeometry(2.2, 26, 32, 1, true), jetMat);
    up.rotation.x = Math.PI;
    up.position.y = 13;
    const down = new THREE.Mesh(new THREE.ConeGeometry(2.2, 26, 32, 1, true), jetMat);
    down.position.y = -13;
    model.add(up, down);
    const disc = new THREE.Mesh(new THREE.RingGeometry(1.2, 5, 64), new THREE.MeshBasicMaterial({ color: '#9fc8ff', opacity: 0.1, side: THREE.DoubleSide, ...additive }));
    disc.rotation.x = Math.PI / 2;
    model.add(disc);
    model.rotation.set(0.5, 0, 0.7);
    return { object: model, pickR: 6 };
  },

  // cloudflare: the public edge, three rings turning on a bright core.
  edge() {
    const model = new THREE.Group();
    const rings = [3.6, 2.8, 2.0].map((R, i) => {
      const m = new THREE.Mesh(new THREE.TorusGeometry(R, 0.09, 10, 80), std('#ffb070', '#ff7a1a', 1.3));
      model.add(m);
      return m;
    });
    model.add(glow('#ffd2a0', 5, 0.9));
    model.add(glow('#ff8a3c', 16, 0.3));
    return {
      object: model,
      pickR: 4.2,
      update(t) {
        rings[0].rotation.set(t * 0.2, t * 0.1, 0);
        rings[1].rotation.set(0, t * 0.27, t * 0.16);
        rings[2].rotation.set(t * 0.33, 0, t * 0.2);
      },
    };
  },

  // github actions: a station. Commands go out from here.
  station() {
    const model = new THREE.Group();
    const hullMat = std('#dfe4ee', '#39425a', 0.7);
    model.add(new THREE.Mesh(new THREE.CylinderGeometry(0.7, 0.7, 4.4, 20), hullMat));
    const ring = new THREE.Mesh(new THREE.TorusGeometry(2.3, 0.2, 10, 56), hullMat);
    ring.rotation.x = Math.PI / 2;
    model.add(ring);
    for (let i = 0; i < 3; i++) {
      const spoke = new THREE.Mesh(new THREE.CylinderGeometry(0.06, 0.06, 4.6, 6).rotateZ(Math.PI / 2), hullMat);
      spoke.rotation.y = (i * Math.PI) / 3;
      model.add(spoke);
    }
    const panelMat = std('#16234a', '#2f55c8', 0.4, { side: THREE.DoubleSide });
    for (const y of [2.9, -2.9]) {
      const panel = new THREE.Mesh(new THREE.BoxGeometry(5.6, 0.05, 1.5), panelMat);
      panel.position.y = y;
      model.add(panel);
    }
    const beacon = glow('#7dffa8', 2.6, 0.9);
    beacon.position.y = 2.3;
    model.add(beacon);
    model.rotation.set(0.5, 0, 0.35);
    return {
      object: model,
      pickR: 4.2,
      update(t) {
        model.rotation.y = t * 0.08;
      },
    };
  },
};

// A faint cage around a tenant: its machines are on another tailnet.
export function makeTenantShell(radius, color) {
  const geo = new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(radius, 1));
  return new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color, opacity: 0.09, ...additive }));
}

export function makeOrbit(radius, color, opacity = 0.16) {
  const pts = [];
  for (let i = 0; i <= 160; i++) {
    const a = (i / 160) * Math.PI * 2;
    pts.push(new THREE.Vector3(Math.cos(a) * radius, 0, Math.sin(a) * radius));
  }
  return new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color, opacity, ...additive }));
}

export function makeMoon(color) {
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(0.13, 12, 10), new THREE.MeshBasicMaterial({ color }));
  mesh.add(glow(color, 0.8, 0.4));
  return mesh;
}
