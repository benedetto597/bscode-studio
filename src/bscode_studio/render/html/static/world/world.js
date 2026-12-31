/* Draws a planned world (see world/timeline.py) for any second: a pure function of t.
 *
 * Every frame averages several renders with the sun, the sky, the lens and the shutter moved a
 * little. That is where the soft shadows, the contact shade, the miniature blur and the clean
 * edges come from. Colours arrive as tones; nothing here invents one. */
(() => {
  "use strict";
  const T = window.THREE;
  const FOV = 30;
  const W = 540;
  const H = 960;
  const SAFE_X = [46, 494];
  const SAFE_Y = [205, 640];
  // Turn and rise of the camera, from the nearest to the farthest from what was asked for.
  const DETOURS = [[0, 0], [28, 4], [-28, 4], [0, 20], [55, 8], [-55, 8], [0, 38]];
  const FLY = [0.3, 0.8]; // seconds before and after a scene starts
  const ANGLES = {
    front: [0, 25], left: [-36, 23], right: [36, 23], high: [14, 47], top: [0, 70], low: [16, 9],
  };
  const FINISH = {
    plastic: { roughness: 0.4, metalness: 0, clearcoat: 0.4, clearcoatRoughness: 0.28 },
    matte: { roughness: 0.85, metalness: 0 },
    metal: { roughness: 0.27, metalness: 0.9 },
    glass: { roughness: 0.06, metalness: 0, transparent: true, opacity: 0.26, clearcoat: 1 },
    glow: { roughness: 0.5, metalness: 0 },
  };
  const V = (x, y, z) => new T.Vector3(x, y, z);
  const rad = (deg) => (deg * Math.PI) / 180;
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const mix = (a, b, k) => a + (b - a) * k;
  const smooth = (x) => { const p = clamp(x); return p * p * p * (p * (6 * p - 15) + 10); };
  const out = (x) => 1 - (1 - clamp(x)) ** 3;
  const back = (x) => { const p = clamp(x) - 1; return 1 + 2.4 * p * p * p + 1.4 * p * p; };
  const bounce = (x) => {
    const p = clamp(x);
    if (p < 0.55) return (p / 0.55) ** 2;
    if (p < 0.82) return 1 - 0.1 * (1 - ((p - 0.685) / 0.135) ** 2);
    return 1 - 0.02 * (1 - ((p - 0.91) / 0.09) ** 2);
  };
  const random = (seed) => {
    let s = (seed * 7919 + 13) % 2147483647;
    return () => (s = (s * 16807) % 2147483647) / 2147483647;
  };
  let family = "sans-serif";
  const number = new Intl.NumberFormat("es-ES", { useGrouping: "always" });

  /* ---- Shapes ------------------------------------------------------------ */

  const rounded = (w, h, d) => {
    const r = Math.min(0.07, 0.16 * Math.min(w, h, d));
    return new T.RoundedBoxGeometry(w, h, d, 3, r);
  };

  function extrude(points, depth, smoothEdge) {
    const shape = new T.Shape();
    if (smoothEdge) {
      const curve = new T.CatmullRomCurve3(points.map(([x, y]) => V(x, y, 0)), true, "centripetal");
      shape.setFromPoints(curve.getPoints(points.length * 10).map((p) => new T.Vector2(p.x, p.y)));
    } else {
      shape.setFromPoints(points.map(([x, y]) => new T.Vector2(x, y)));
    }
    const bevel = Math.min(0.05, depth * 0.25);
    const g = new T.ExtrudeGeometry(shape, {
      depth: Math.max(0.01, depth - 2 * bevel), bevelSize: bevel, bevelThickness: bevel,
      bevelSegments: 3, bevelOffset: -bevel, curveSegments: 12,
    });
    g.computeBoundingBox();
    const b = g.boundingBox;
    return g.translate(-(b.min.x + b.max.x) / 2, -(b.min.y + b.max.y) / 2, -(b.min.z + b.max.z) / 2);
  }

  /* One shape around its own centre, and how tall it is. */
  function solid(p) {
    const [a, b, c] = p.size;
    switch (p.shape) {
      case "box": return [rounded(a, b, c), b];
      case "ball": return [new T.SphereGeometry(0.5, 40, 28).scale(a, b, c), b];
      case "dome": {
        const cap = new T.SphereGeometry(0.5, 40, 18, 0, Math.PI * 2, 0, Math.PI / 2);
        const floor = new T.CylinderGeometry(0.5, 0.5, 0.001, 40);
        return [T.mergeGeometries([cap, floor]).scale(a, 2 * b, c).translate(0, -b / 2, 0), b];
      }
      case "prism": return [extrude([[-a / 2, 0], [a / 2, 0], [0, b]], c, false), b];
      case "cyl": {
        const top = (c === undefined ? a : c) / 2;
        const low = a / 2;
        const r = Math.min(0.05, 0.2 * b, 0.4 * Math.max(top, low));
        const line = [[0, -b / 2], [Math.max(0.001, low - r), -b / 2], [low, -b / 2 + r]];
        line.push([top, b / 2 - r], [Math.max(0.001, top - r), b / 2], [0, b / 2]);
        return [new T.LatheGeometry(line.map(([x, y]) => new T.Vector2(Math.max(0, x), y)), 48), b];
      }
      case "capsule": return [new T.CapsuleGeometry(a / 2, Math.max(0.001, b - a), 8, 20), Math.max(a, b)];
      case "ring": return [new T.TorusGeometry(a / 2, b / 2, 14, 56).rotateX(Math.PI / 2), b];
      case "outline": {
        const ys = p.outline.map((q) => q[1]);
        return [extrude(p.outline, a, p.smooth), Math.max(...ys) - Math.min(...ys)];
      }
      case "text": return [new T.PlaneGeometry(a, b), b];
      default: return [new T.BoxGeometry(a, a, a), a];
    }
  }

  /* All the copies of a part, placed in the thing; and the centre it turns around. */
  function shapeOf(p) {
    const at = p.at || [0, 0, 0];
    if (p.path) {
      const curve = new T.CatmullRomCurve3(p.path.map((q) => V(...q)), false, "centripetal");
      const g = new T.TubeGeometry(curve, p.path.length * 14, p.size[0] / 2, 14, false);
      return { geometry: g.translate(...at), centre: V(...at) };
    }
    const [base, height] = solid(p);
    const rot = p.rot || [0, 0, 0];
    base.applyMatrix4(new T.Matrix4().makeRotationFromEuler(new T.Euler(...rot.map(rad))));
    let ring = [base];
    if (p.around) {
      const [n, radius] = p.around;
      ring = Array.from({ length: n }, (_, i) =>
        base.clone().translate(0, 0, radius).rotateY((i * 2 * Math.PI) / n));
    }
    const axis = p.axis || "y";
    const turned = (g) => (axis === "z" ? g.rotateX(Math.PI / 2) : axis === "x" ? g.rotateZ(Math.PI / 2) : g);
    const centre = V(at[0], at[1] + (axis === "y" ? height / 2 : 0), at[2]);
    const all = [];
    const step = p.step || [0, 0, 0];
    for (let i = 0; i < (p.n || 1); i++) {
      for (const g of ring) {
        all.push(turned(g.clone()).translate(centre.x + i * step[0], centre.y + i * step[1], centre.z + i * step[2]));
      }
    }
    return { geometry: all.length > 1 ? join(all) : all[0], centre };
  }

  function join(list) {
    const flat = list.map((g) => {
      const plain = g.index ? g.toNonIndexed() : g;
      for (const name of Object.keys(plain.attributes)) {
        if (!["position", "normal", "uv"].includes(name)) plain.deleteAttribute(name);
      }
      return plain;
    });
    return T.mergeGeometries(flat);
  }

  /* ---- Texts painted on a canvas ------------------------------------------ */

  function paint(width, height, draw) {
    const c = document.createElement("canvas");
    c.width = width;
    c.height = height;
    draw(c.getContext("2d"), width, height);
    const t = new T.CanvasTexture(c);
    t.colorSpace = T.SRGBColorSpace;
    t.anisotropy = 8;
    return t;
  }

  class Plate {
    /* A sign that always faces the camera and keeps its size on screen. */
    constructor(tones, scene) {
      this.tones = tones;
      this.canvas = document.createElement("canvas");
      this.canvas.width = 640;
      this.canvas.height = 128;
      this.texture = new T.CanvasTexture(this.canvas);
      this.texture.colorSpace = T.SRGBColorSpace;
      this.mesh = new T.Mesh(
        new T.PlaneGeometry(5, 1),
        new T.MeshBasicMaterial({ map: this.texture, transparent: true, fog: false, depthWrite: false, depthTest: false })
      );
      this.mesh.renderOrder = 5;
      scene.add(this.mesh);
      this.text = null;
    }
    write(text, tone, big) {
      const key = `${text}|${tone}|${big}`;
      if (key === this.text) return;
      this.text = key;
      const c = this.canvas.getContext("2d");
      c.clearRect(0, 0, 640, 128);
      let size = big ? 78 : 60;
      do {
        size -= 2;
        c.font = `700 ${size}px ${family}`;
      } while (c.measureText(text).width > 560 && size > 24);
      const w = c.measureText(text).width + 60;
      c.beginPath();
      c.roundRect(320 - w / 2, 10, w, 108, 26);
      c.fillStyle = this.tones.sky;
      c.fill();
      c.lineWidth = 6;
      c.strokeStyle = this.tones[tone];
      c.stroke();
      c.fillStyle = this.tones.white;
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillText(text, 320, 68);
      this.texture.needsUpdate = true;
    }
  }

  /* ---- World --------------------------------------------------------------- */

  class World {
    constructor(canvas, data, options) {
      this.data = data;
      this.samples = options.samples;
      this.dims = data.dims || [];
      this.tones = data.tones;
      this.color = Object.fromEntries(Object.entries(data.tones).map(([k, v]) => [k, new T.Color(v)]));
      this.gl = new T.WebGLRenderer({ canvas, antialias: false, preserveDrawingBuffer: true });
      let scale = options.scale;
      if (/swiftshader|llvmpipe|basic render/i.test(this.device())) {
        // No graphics card: a plainer picture in a time somebody can wait for.
        this.samples = Math.max(3, Math.round(this.samples / 4));
        scale = Math.min(1, scale);
      }
      const width = Math.round(W * scale);
      const height = Math.round(H * scale);
      this.pixels = [width, height];
      this.gl.setPixelRatio(1);
      this.gl.setSize(width, height, false);
      this.gl.shadowMap.enabled = true;
      this.gl.shadowMap.type = T.PCFShadowMap;
      this.gl.toneMapping = T.NoToneMapping;
      this.scene = new T.Scene();
      this.camera = new T.PerspectiveCamera(FOV, W / H, 0.2, 160);
      this.actions = data.shots
        .flatMap((s) => s.actions.map((a) => ({ ...a, shot: s })))
        .sort((a, b) => a.t - b.t);
      this.light();
      this.table();
      this.things = new Map();
      data.things.forEach((spec, i) => this.things.set(spec.id, this.build(spec, i)));
      this.settle();
      this.crowds();
      this.extras();
      this.accumulate();
      this.views = data.shots.map((s) => this.aim(s));
    }

    device() {
      const gl = this.gl.getContext();
      const info = gl.getExtension("WEBGL_debug_renderer_info");
      return String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER));
    }

    light() {
      const env = new T.Scene();
      env.background = this.color.deep.clone().multiplyScalar(1.6);
      const lamp = (tone, power, x, y, z, w, h, d) => {
        const m = new T.Mesh(
          new T.BoxGeometry(w, h, d),
          new T.MeshBasicMaterial({ color: this.color[tone].clone().multiplyScalar(power) })
        );
        m.position.set(x, y, z);
        env.add(m);
      };
      lamp("white", 8, 1, 9, 1, 7, 0.2, 6);
      lamp("blue", 9, -9, 3.5, -1, 0.2, 6, 9);
      lamp("tint", 4.5, 9, 4, 4, 0.2, 5, 7);
      const pmrem = new T.PMREMGenerator(this.gl);
      this.scene.environment = pmrem.fromScene(env, 0.03).texture;
      this.scene.environmentIntensity = 0.62;
      this.scene.background = this.color.sky;
      this.scene.fog = new T.Fog(this.color.sky, 24, 62);
      const sun = (tone, power) => {
        const l = new T.DirectionalLight(this.color[tone], power);
        l.castShadow = true;
        l.shadow.mapSize.set(1024, 1024);
        l.shadow.bias = -0.0006;
        l.shadow.normalBias = 0.03;
        this.scene.add(l, l.target);
        return l;
      };
      this.sun = sun("white", 2.7);
      this.sky = sun("tint", 1.35);
    }

    table() {
      const lines = paint(512, 512, (c, w) => {
        c.fillStyle = this.tones.table;
        c.fillRect(0, 0, w, w);
        c.strokeStyle = this.tones.blue;
        for (const [step, alpha] of [[w / 4, 0.1], [w, 0.24]]) {
          c.globalAlpha = alpha;
          c.lineWidth = 3;
          for (let i = 0; i <= w; i += step) {
            c.beginPath();
            c.moveTo(i, 0); c.lineTo(i, w); c.moveTo(0, i); c.lineTo(w, i);
            c.stroke();
          }
        }
      });
      lines.wrapS = lines.wrapT = T.RepeatWrapping;
      lines.repeat.set(32, 32);
      const top = new T.Mesh(
        new T.PlaneGeometry(128, 128),
        new T.MeshPhysicalMaterial({ map: lines, roughness: 0.62, clearcoat: 0.18, clearcoatRoughness: 0.45 })
      );
      top.rotation.x = -Math.PI / 2;
      top.receiveShadow = true;
      this.scene.add(top);
    }

    material(tone, finish) {
      const o = { ...FINISH[finish] };
      const m = new T.MeshPhysicalMaterial({ color: this.color[tone], ...o });
      m.userData = { tone, finish, opacity: o.opacity || 1 };
      if (tone === "metal" && finish === "plastic") Object.assign(m, FINISH.metal);
      if (finish === "glow") {
        m.emissive = this.color[tone].clone();
        m.emissiveIntensity = 1.25;
      }
      return m;
    }

    /* A thing: chunks that move alone (lids, wheels, levels) and one chunk per material. */
    build(spec, index) {
      const acts = this.actions.filter((a) => a.who.includes(spec.id));
      const apart = acts.some((a) => a.do === "explode" || a.do === "break");
      const copies = Math.max(1, ...acts.filter((a) => a.do === "multiply").map((a) => a.n));
      const many = spec.count > 1 ? spec.count : copies;
      const group = new T.Group();
      const materials = new Map();
      const chunks = new Map();
      const pivots = {};
      spec.parts.forEach((p, i) => {
        const finish = p.finish || "plastic";
        const tone = p.tone || "main";
        const key = `${tone}|${finish}|${p.text || ""}`;
        const { geometry, centre } = shapeOf(p);
        const role = p.role || "";
        if (role === "lid" && !pivots.lid) pivots.lid = p.pivot ? V(...p.pivot) : null;
        const alone = apart || role === "spin" || p.text;
        const id = alone ? `${key}#${i}` : `${key}@${role}`;
        const chunk = chunks.get(id) || { list: [], role, centre, axis: p.axis || "y", key, tone, finish, text: p.text };
        chunk.list.push(geometry);
        chunks.set(id, chunk);
      });
      const meshes = [];
      const box = { min: V(1e9, 1e9, 1e9), max: V(-1e9, -1e9, -1e9) };
      const inner = { min: V(1e9, 1e9, 1e9), max: V(-1e9, -1e9, -1e9) };
      for (const c of chunks.values()) {
        if (!materials.has(c.key)) {
          const m = this.material(c.tone === "main" ? spec.tone : c.tone, c.finish);
          m.userData.main = c.tone === "main";
          if (c.text) {
            m.map = this.word(c.text, c.tone === "main" ? spec.tone : c.tone);
            m.color.set(0xffffff);
            m.transparent = true;
          }
          materials.set(c.key, m);
        }
        const geometry = c.list.length > 1 ? join(c.list) : c.list[0];
        const mesh = many > 1
          ? new T.InstancedMesh(geometry, materials.get(c.key), many)
          : new T.Mesh(geometry, materials.get(c.key));
        mesh.frustumCulled = false;
        mesh.castShadow = !c.text && c.finish !== "glass";
        mesh.receiveShadow = true;
        geometry.computeBoundingBox();
        box.min.min(geometry.boundingBox.min);
        box.max.max(geometry.boundingBox.max);
        if (c.role === "level") {
          inner.min.min(geometry.boundingBox.min);
          inner.max.max(geometry.boundingBox.max);
        }
        c.mesh = mesh;
        geometry.boundingBox.getCenter((c.middle = V(0, 0, 0)));
        group.add(mesh);
        meshes.push(c);
      }
      this.scene.add(group);
      const lids = meshes.filter((c) => c.role === "lid");
      if (lids.length && !pivots.lid) {
        const b = lids.map((c) => c.mesh.geometry.boundingBox);
        pivots.lid = V(0, Math.max(...b.map((x) => x.max.y)), Math.min(...b.map((x) => x.min.z)));
      }
      return { spec, index, acts, group, materials, meshes, box, inner, lid: pivots.lid, many, copies, x: spec.at[0], z: spec.at[1], y: 0 };
    }

    word(text, tone) {
      return paint(256, 256, (c) => {
        c.fillStyle = this.tones[tone];
        c.textAlign = "center";
        c.textBaseline = "middle";
        let size = 200;
        do {
          size -= 4;
          c.font = `700 ${size}px ${family}`;
        } while (c.measureText(text).width > 246 && size > 20);
        c.fillText(text, 128, 136);
      });
    }

    size(th) {
      const s = th.spec.scale;
      const a = rad(th.spec.turn);
      const w = (th.box.max.x - th.box.min.x) * s;
      const d = (th.box.max.z - th.box.min.z) * s;
      const cos = Math.abs(Math.cos(a));
      const sin = Math.abs(Math.sin(a));
      return { w: w * cos + d * sin, h: th.box.max.y * s, d: w * sin + d * cos };
    }

    settle() {
      for (let i = 0; i < 4; i++) {
        for (const th of this.things.values()) {
          const base = th.spec.on && this.things.get(th.spec.on);
          if (base) {
            th.y = base.y + this.size(base).h;
            th.x = base.x + clamp(th.spec.at[0] - base.x, -0.4 * this.size(base).w, 0.4 * this.size(base).w);
            th.z = base.z + clamp(th.spec.at[1] - base.z, -0.4 * this.size(base).d, 0.4 * this.size(base).d);
          }
        }
      }
    }

    /* Where each member of a crowd stands: anywhere free around its place. */
    crowds() {
      const solids = [...this.things.values()].filter((t) => t.spec.count === 1);
      for (const th of this.things.values()) {
        if (th.many === 1) continue;
        const rnd = random(th.index + 3);
        const s = this.size(th);
        th.places = [];
        if (th.spec.count > 1) {
          for (let tries = 0; th.places.length < th.many && tries < th.many * 30; tries++) {
            const a = rnd() * Math.PI * 2;
            const r = th.spec.spread * Math.sqrt(rnd());
            const p = { x: Math.cos(a) * r, z: Math.sin(a) * r, seed: rnd(), turn: rnd() * 6.28 };
            const clear = (o, room) => Math.abs(th.x + p.x - o.x) > o.w / 2 + room || Math.abs(th.z + p.z - o.z) > o.d / 2 + room;
            const near = th.places.some((q) => Math.hypot(q.x - p.x, q.z - p.z) < 0.8 * Math.max(s.w, s.d));
            if (!near && solids.every((o) => clear({ x: o.x, z: o.z, ...this.size(o) }, 0.3 + s.w / 2))) th.places.push(p);
          }
          th.tints = th.places.map((p) => (p.seed < 0.45 ? "main" : p.seed < 0.9 ? "white" : "tint"));
        } else {
          const cols = Math.ceil(Math.sqrt(th.many));
          const gapX = s.w * 1.22;
          const gapZ = s.d * 1.35;
          for (let i = 0; i < th.many; i++) {
            const col = i % cols;
            const side = col % 2 ? (col + 1) / 2 : -col / 2;
            th.places.push({ x: side * gapX, z: -Math.floor(i / cols) * gapZ, seed: rnd(), turn: 0 });
          }
        }
        for (const c of th.meshes) {
          c.mesh.count = th.places.length;
          if (!th.tints) continue;
          const own = c.mesh.material.userData.main;
          th.tints.forEach((tone, i) => c.mesh.setColorAt(i, own && tone !== "main" ? this.color[tone] : own ? this.color[th.spec.tone] : this.color.white));
          if (own) c.mesh.material.color.set(0xffffff);
        }
      }
    }

    /* Cables, travelling cubes, scan lights and signs. */
    extras() {
      this.cables = [];
      this.streams = [];
      this.scans = [];
      this.signs = [];
      const cube = rounded(0.34, 0.34, 0.34);
      for (const a of this.actions) {
        if (a.do === "link") {
          for (const id of a.who) {
            const curve = this.route(this.things.get(id), this.things.get(a.to));
            const mesh = new T.Mesh(new T.TubeGeometry(curve, 60, 0.07, 12, false), this.material(a.tone || "tint", "plastic"));
            mesh.castShadow = mesh.receiveShadow = true;
            this.scene.add(mesh);
            this.cables.push({ a, id, curve, mesh, total: mesh.geometry.index.count });
          }
        } else if (a.do === "flow") {
          for (const id of a.who) {
            const from = this.things.get(id);
            const n = clamp(a.n || 7, 1, 16);
            const mesh = new T.InstancedMesh(cube, this.material(a.tone || "blue", "plastic"), n);
            mesh.frustumCulled = false;
            mesh.castShadow = mesh.receiveShadow = true;
            this.scene.add(mesh);
            const cable = this.cables.find((c) => c.id === id && c.a.to === a.to);
            this.streams.push({ a, id, n, mesh, curve: cable ? cable.curve : this.route(from, this.things.get(a.to), 0.45) });
          }
        } else if (a.do === "scan") {
          for (const id of a.who) {
            const s = this.size(this.things.get(id));
            const mesh = new T.Mesh(new T.BoxGeometry(0.06, s.h * 1.12, s.d * 1.12), this.material("tint", "glow"));
            mesh.material.transparent = true;
            mesh.material.opacity = 0.5;
            mesh.material.depthWrite = false;
            this.scene.add(mesh);
            this.scans.push({ a, id, mesh });
          }
        } else if (a.do === "say" || a.do === "count") {
          this.signs.push({ a, id: a.who[0], plate: new Plate(this.tones, this.scene) });
        }
      }
      for (const th of this.things.values()) {
        if (th.spec.label) this.signs.push({ id: th.spec.id, label: th.spec.label, plate: new Plate(this.tones, this.scene) });
      }
    }

    route(a, b, lift = 0.12) {
      const p = V(a.x, a.y, a.z);
      const q = V(b.x, b.y, b.z);
      const dir = q.clone().sub(p).setY(0).normalize();
      const edge = (th, sign) => {
        const s = this.size(th);
        const reach = Math.min(s.w / 2 / Math.max(0.001, Math.abs(dir.x)), s.d / 2 / Math.max(0.001, Math.abs(dir.z)));
        const inside = th.spec.count > 1 ? 0 : reach * 0.94;
        return V(th.x + sign * dir.x * inside, th.y + Math.min(0.4 * s.h, 0.55), th.z + sign * dir.z * inside);
      };
      const start = edge(a, 1);
      const end = edge(b, -1);
      const far = start.distanceTo(end);
      const mid = (k) => start.clone().lerp(end, k).setY(mix(start.y, end.y, k) + lift * Math.min(3, far) + 0.1);
      return new T.CatmullRomCurve3([start, mid(0.3), mid(0.7), end], false, "centripetal");
    }

    accumulate() {
      const [w, h] = this.pixels;
      this.one = new T.WebGLRenderTarget(w, h, { type: T.HalfFloatType });
      this.sum = new T.WebGLRenderTarget(w, h, { type: T.FloatType, depthBuffer: false });
      const full = (uniforms, fragmentShader, extra) => {
        const material = new T.ShaderMaterial({
          uniforms, fragmentShader, depthTest: false, depthWrite: false,
          vertexShader: "varying vec2 v;void main(){v=uv;gl_Position=vec4(position.xy,0.,1.);}",
          ...extra,
        });
        const quad = new T.Mesh(new T.PlaneGeometry(2, 2), material);
        quad.frustumCulled = false;
        const scene = new T.Scene();
        scene.add(quad);
        return { scene, uniforms };
      };
      this.add = full(
        { t: { value: this.one.texture }, k: { value: 1 } },
        "uniform sampler2D t;uniform float k;varying vec2 v;void main(){gl_FragColor=vec4(min(texture2D(t,v).rgb,vec3(12.))*k,1.);}",
        { blending: T.CustomBlending, blendSrc: T.OneFactor, blendDst: T.OneFactor, transparent: true }
      );
      // Khronos PBR Neutral: brand colours stay what they are; only the highlights are squeezed.
      this.show = full(
        { t: { value: this.sum.texture } },
        `uniform sampler2D t;varying vec2 v;
        vec3 neutral(vec3 c){float s=.76,x=min(c.r,min(c.g,c.b)),o=x<.08?x-6.25*x*x:.04;c-=o;
        float p=max(c.r,max(c.g,c.b));if(p<s)return c;float d=1.-s,n=1.-d*d/(p+d-s);c*=n/p;
        float g=1.-1./(.15*(p-n)+1.);return mix(c,vec3(n),g);}
        vec3 srgb(vec3 c){return mix(1.055*pow(max(c,vec3(0.)),vec3(1./2.4))-.055,c*12.92,step(c,vec3(.0031308)));}
        void main(){vec3 c=texture2D(t,v).rgb;vec2 q=(v-vec2(.5,.55))*vec2(.8,1.);
        c*=1.-.42*smoothstep(.34,.85,length(q));gl_FragColor=vec4(srgb(clamp(neutral(c),0.,1.)),1.);}`
      );
      this.flat = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    }

    /* ---- State of a thing at a moment ---- */

    state(th, t) {
      const s = {
        on: !th.spec.hidden, x: th.x, y: th.y, z: th.z, turn: rad(th.spec.turn), size: th.spec.scale,
        squash: 1, open: 0, apart: 0, broken: -1, mended: 0, ghost: 0, level: th.spec.level ?? 1, glow: 0,
        tone: th.spec.tone, from: th.spec.tone, blend: 1, copies: th.spec.count > 1 ? 1 : 0, spread: -1, hop: 0, alarm: 0,
      };
      for (const a of th.acts) {
        if (t < a.t) break;
        const p = clamp((t - a.t) / a.d);
        const since = t - a.t;
        switch (a.do) {
          case "drop":
            s.on = true;
            s.y += (1 - bounce(p)) * 7;
            s.squash *= 1 - 0.12 * Math.max(0, 1 - Math.abs(p - 0.6) / 0.1);
            break;
          case "rise": s.on = true; s.y -= (1 - back(p)) * (this.size(th).h + 0.3); break;
          case "grow": s.on = true; s.size *= Math.max(0.001, back(p)); break;
          case "leave": s.size *= Math.max(0.001, 1 - smooth(p)); if (p >= 1) s.on = false; break;
          case "go":
          case "stack": {
            const goal = this.things.get(a.to);
            const g = this.size(goal);
            const m = this.size(th);
            const k = smooth(p);
            let to;
            if (a.do === "stack") {
              to = V(goal.x, goal.y + g.h, goal.z);
            } else {
              const dir = V(s.x - goal.x, 0, s.z - goal.z).normalize();
              const reach = Math.min((g.w + m.w) / 2 / Math.max(0.01, Math.abs(dir.x)), (g.d + m.d) / 2 / Math.max(0.01, Math.abs(dir.z)));
              to = V(goal.x + dir.x * (reach + 0.15), 0, goal.z + dir.z * (reach + 0.15));
            }
            s.y = mix(s.y, to.y, k) + Math.sin(Math.PI * k) * (a.do === "stack" ? 1.6 : 0.5);
            s.x = mix(s.x, to.x, k);
            s.z = mix(s.z, to.z, k);
            break;
          }
          case "open": s.open = mix(s.open, 1, smooth(p)); break;
          case "close": s.open = mix(s.open, 0, smooth(p)); break;
          case "explode": s.apart = mix(s.apart, 1, back(p)); break;
          case "join":
            s.apart = mix(s.apart, 0, smooth(p));
            s.mended = smooth(p);
            if (s.mended >= 1) s.broken = -1;
            break;
          case "multiply": s.copies = 1; s.spread = p; break;
          case "fill": s.level = mix(s.level, a.level, smooth(p)); break;
          case "shake":
            if (p < 1) s.x += Math.sin(since * 58) * 0.09 * (1 - p);
            // Clean blinks: half-way between blue and orange there is a purple nobody asked for.
            if (since < 1.5) s.alarm = Math.max(s.alarm, clamp(0.5 + 3 * Math.cos(since * 12.6)));
            break;
          case "break": s.broken = since; s.mended = 0; break;
          case "glow": s.glow = 0.35 * out(p) + 0.9 * Math.sin(Math.PI * p); break;
          case "paint": s.from = s.tone; s.tone = a.tone; s.blend = smooth(p); break;
          case "spin": s.turn += Math.PI * 2 * smooth(p); break;
          case "hop": s.hop = p < 1 ? Math.sin(Math.PI * p) : 0; s.hopping = since; break;
          case "ghost": s.ghost = mix(s.ghost, 1, smooth(p)); break;
          case "solid": s.ghost = mix(s.ghost, 0, smooth(p)); break;
          default:
        }
      }
      return s;
    }

    /* Paint reaches the whole thing: fully its main colour, a little the rest. It changes
     * through white, because blue and orange meet in purple. */
    dye(mat, first, s) {
      const u = mat.userData;
      const now = (tone) => (u.main ? this.color[tone] : tone === first ? this.color[u.tone] : this.color[u.tone].clone().lerp(this.color[tone], u.tone === "white" ? 0.24 : 0.08));
      const a = now(s.from);
      const b = now(s.tone);
      const mid = this.color.white;
      if (s.blend < 0.5) mat.color.copy(a).lerp(mid, s.blend * 2 * 0.8);
      else mat.color.copy(mid).lerp(a, 0.2 * (2 - 2 * s.blend)).lerp(b, s.blend * 2 - 1);
      if (s.blend >= 1) mat.color.copy(b);
      if (s.alarm > 0) mat.color.lerp(this.color.warn, s.alarm * (u.main ? 1 : 0.45));
    }

    pose(t) {
      const m = new T.Matrix4();
      const o = new T.Object3D();
      for (const th of this.things.values()) {
        const s = (th.now = this.state(th, t));
        th.group.visible = s.on && s.size > 0.004;
        if (!th.group.visible) continue;
        const jump = th.many === 1 && s.hop ? Math.abs(Math.sin(s.hopping * 9)) * 0.35 * s.hop : 0;
        th.group.position.set(s.x, s.y + jump, s.z);
        th.group.rotation.y = s.turn;
        th.group.scale.set(s.size, s.size * s.squash, s.size);
        for (const mat of th.materials.values()) {
          const u = mat.userData;
          if (!mat.map && !th.tints && u.finish !== "glow") this.dye(mat, th.spec.tone, s);
          mat.opacity = u.opacity * mix(1, 0.16, s.ghost);
          mat.transparent = mat.opacity < 1 || Boolean(mat.map);
          mat.depthWrite = mat.opacity > 0.9;
          if (u.finish !== "glow") {
            mat.emissive.copy(s.alarm > 0.01 ? this.color.warn : u.main ? mat.color : this.color.tint);
            mat.emissiveIntensity = Math.max(s.alarm * 0.35, s.glow * (u.main ? 0.75 : 0.12));
          } else {
            const shown = u.main ? s.tone : u.tone;
            mat.emissive.copy(this.color[shown]);
            mat.color.copy(this.color[shown]);
            mat.emissiveIntensity = 1.25 + s.glow + 0.12 * Math.sin(t * 3 + th.index);
          }
        }
        const rnd = random(th.index + 11);
        for (const c of th.meshes) {
          const local = m.identity();
          const about = (point, turn) => {
            local.multiply(new T.Matrix4().makeTranslation(point.x, point.y, point.z)).multiply(turn)
              .multiply(new T.Matrix4().makeTranslation(-point.x, -point.y, -point.z));
          };
          if (s.apart > 0.001) {
            const mid = th.box.min.clone().add(th.box.max).multiplyScalar(0.5);
            const away = c.middle.clone().sub(mid);
            local.makeTranslation(away.x * 0.75 * s.apart, (away.y * 0.95 + 0.25 * (th.box.max.y - th.box.min.y)) * s.apart, away.z * 1.15 * s.apart);
          }
          if (s.broken >= 0) {
            const mid = th.box.min.clone().add(th.box.max).multiplyScalar(0.5);
            const dir = c.middle.clone().sub(mid).add(V(rnd() - 0.5, 0, rnd() - 0.5)).setY(0).normalize();
            const speed = 1.6 + 1.8 * rnd();
            const up = 2.5 + 3 * rnd();
            const spin = [rnd() * 5, rnd() * 5, rnd() * 5];
            const fall = (up + Math.sqrt(up * up + 2 * 14 * Math.max(0, c.middle.y - 0.12))) / 14;
            const k = Math.min(s.broken, fall) * (1 - s.mended); // mending runs the fall backwards
            const y = Math.max(Math.min(0, 0.12 - c.middle.y), up * k - 7 * k * k);
            local.makeTranslation(dir.x * speed * k, y, dir.z * speed * k);
            about(c.middle, new T.Matrix4().makeRotationFromEuler(new T.Euler(spin[0] * k, spin[1] * k, spin[2] * k)));
          }
          if (c.role === "lid" && s.open > 0) about(th.lid, new T.Matrix4().makeRotationX(-rad(112) * s.open));
          if (c.role === "spin") {
            const turn = new T.Matrix4();
            const angle = t * 6.5;
            if (c.axis === "z") turn.makeRotationZ(-angle); else if (c.axis === "x") turn.makeRotationX(angle); else turn.makeRotationY(angle);
            about(c.centre, turn);
          }
          if (c.role === "level") {
            const y0 = th.inner.min.y;
            const k = Math.max(0.004, s.level);
            local.multiply(new T.Matrix4().set(1, 0, 0, 0, 0, k, 0, y0 * (1 - k), 0, 0, 1, 0, 0, 0, 0, 1));
          }
          c.mesh.castShadow = !c.text && c.finish !== "glass" && s.ghost < 0.5;
          if (th.many === 1) {
            c.mesh.matrixAutoUpdate = false;
            c.mesh.matrix.copy(local);
            continue;
          }
          th.places.forEach((p, i) => {
            let k = 1;
            let y = 0;
            if (th.tints) {
              const wave = s.hop ? Math.abs(Math.sin(s.hopping * 8 + p.seed * 6)) * 0.5 * s.hop : 0;
              y = Math.abs(Math.sin(t * 3.2 + p.seed * 20)) * 0.035 + wave;
            } else if (i > 0) {
              k = s.spread < 0 ? 0 : back(clamp(s.spread * 1.7 - (0.7 * i) / th.places.length));
            }
            o.position.set(p.x / th.spec.scale, y, p.z / th.spec.scale);
            o.rotation.set(0, th.tints ? p.turn : 0, 0);
            o.scale.setScalar(Math.max(0.0001, k));
            o.updateMatrix();
            c.mesh.setMatrixAt(i, o.matrix.multiply(local));
          });
          c.mesh.instanceMatrix.needsUpdate = true;
        }
      }
      this.poseExtras(t, o);
    }

    poseExtras(t, o) {
      const seen = (id) => this.things.get(id).group.visible;
      for (const c of this.cables) {
        const p = smooth((t - c.a.t) / c.a.d);
        c.mesh.visible = t >= c.a.t && seen(c.id) && seen(c.a.to);
        c.mesh.geometry.setDrawRange(0, Math.floor((c.total / 36) * p) * 36);
      }
      for (const s of this.streams) {
        const live = t >= s.a.t && t < s.a.shot.t1 + 0.4 && seen(s.id) && seen(s.a.to);
        s.mesh.visible = live;
        if (!live) continue;
        const length = Math.max(1, s.curve.getLength());
        for (let i = 0; i < s.n; i++) {
          const run = ((t - s.a.t) * 2.6) / length - i / s.n;
          const u = ((run % 1) + 1) % 1;
          s.curve.getPointAt(u, o.position);
          const grown = run < 0 ? 0 : Math.min(1, u * 9, (1 - u) * 9, (s.a.shot.t1 + 0.4 - t) * 4);
          o.rotation.set(0, u * 2.5 + i, 0);
          o.scale.setScalar(Math.max(0.0001, grown));
          o.updateMatrix();
          s.mesh.setMatrixAt(i, o.matrix);
        }
        s.mesh.instanceMatrix.needsUpdate = true;
      }
      for (const s of this.scans) {
        const p = (t - s.a.t) / s.a.d;
        const th = this.things.get(s.id);
        s.mesh.visible = p >= 0 && p <= 1 && seen(s.id);
        const size = this.size(th);
        s.mesh.position.set(th.now.x + (smooth(p) - 0.5) * size.w * 1.15, th.now.y + size.h * 0.56, th.now.z);
      }
    }

    /* ---- Camera ---- */

    bounds(th, t) {
      const s = this.state(th, t);
      const size = this.size(th);
      // A crowd may run out of the picture: what matters is where it begins.
      const wide = th.spec.count > 1 ? Math.min(2.2, 0.5 * th.spec.spread) : 0;
      const box = { x0: s.x - size.w / 2 - wide, x1: s.x + size.w / 2 + wide, z0: s.z - size.d / 2 - 1.3 * wide, z1: s.z + size.d / 2 + 0.2 * wide, y0: s.y, y1: s.y + size.h };
      if (s.apart > 0.5) { box.y1 += 0.62 * size.h; box.x0 -= 0.3 * size.w; box.x1 += 0.3 * size.w; }
      if (s.open > 0.5 && th.lid) box.y1 += 0.3 * size.h;
      if (s.spread >= 0) {
        for (const p of th.places) {
          box.x0 = Math.min(box.x0, s.x + p.x - size.w / 2);
          box.x1 = Math.max(box.x1, s.x + p.x + size.w / 2);
          box.z0 = Math.min(box.z0, s.z + p.z - size.d / 2);
        }
      }
      return box;
    }

    place(v) {
      const az = rad(v.az);
      const el = rad(v.el);
      const dir = V(Math.sin(az) * Math.cos(el), Math.sin(el), Math.cos(az) * Math.cos(el));
      this.camera.position.copy(v.at).addScaledVector(dir, v.dist);
      this.camera.up.set(0, 1, 0);
      this.camera.lookAt(v.at);
      this.camera.updateMatrixWorld();
      this.camera.updateProjectionMatrix();
    }

    /* The closest camera that shows everything the scene looks at inside the free part of the
     * screen: under the title and over the captions. */
    view(shot, [az, el] = ANGLES[shot.angle]) {
      // Room for everything it will be during the scene: open, taken apart, moved...
      const moments = [...shot.actions.map((a) => a.t + a.d), shot.t1 - 0.05];
      const boxes = shot.look.flatMap((id) => {
        const th = this.things.get(id);
        const seen = moments.filter((t) => this.state(th, t).on);
        return (seen.length ? seen : [shot.t1]).map((t) => this.bounds(th, t));
      });
      const corners = boxes.flatMap((b) => [b.x0, b.x1].flatMap((x) => [b.y0, b.y1].flatMap((y) => [b.z0, b.z1].map((z) => V(x, y, z)))));
      const at = V(0, 0, 0);
      corners.forEach((c) => at.addScaledVector(c, 1 / corners.length));
      const safeY = [...(shot.safe || SAFE_Y)];
      if (shot.actions.some((a) => a.do === "say" || a.do === "count")) safeY[0] += 44; // the sign goes over it
      const v = { az, el, at, dist: 12 };
      const extent = () => {
        this.place(v);
        const r = { x0: 1e9, x1: -1e9, y0: 1e9, y1: -1e9 };
        for (const c of corners) {
          const p = c.clone().project(this.camera);
          const x = ((p.x + 1) / 2) * W;
          const y = ((1 - p.y) / 2) * H;
          r.x0 = Math.min(r.x0, x); r.x1 = Math.max(r.x1, x); r.y0 = Math.min(r.y0, y); r.y1 = Math.max(r.y1, y);
        }
        return r;
      };
      for (let i = 0; i < 14; i++) {
        const r = extent();
        const zoom = Math.max((r.x1 - r.x0) / (SAFE_X[1] - SAFE_X[0]), (r.y1 - r.y0) / (safeY[1] - safeY[0]));
        v.dist = clamp(v.dist * clamp(zoom, 0.5, 2), 4.2, 58);
        const q = extent();
        const px = (2 * v.dist * Math.tan(rad(FOV / 2))) / H; // world units per pixel at the target
        const right = V(0, 0, 0).setFromMatrixColumn(this.camera.matrixWorld, 0);
        const up = V(0, 0, 0).setFromMatrixColumn(this.camera.matrixWorld, 1);
        v.at.addScaledVector(right, ((q.x0 + q.x1) / 2 - W / 2) * px);
        v.at.addScaledVector(up, -((q.y0 + q.y1) / 2 - (safeY[0] + safeY[1]) / 2) * px);
      }
      v.dist *= 1.04;
      v.shot = shot;
      return v;
    }

    /* The angle that was asked for or, when something stands in front of what the scene looks at,
     * the nearest one from where it is seen. */
    aim(shot) {
      const [az, el] = ANGLES[shot.angle];
      const moments = [mix(shot.t0, shot.t1, 0.5), shot.t1 - 0.05];
      let best = null;
      for (const [turn, rise] of DETOURS) {
        const v = this.view(shot, [az + turn, Math.min(70, el + rise)]);
        const hidden = Math.max(0, ...moments.flatMap((t) => this.covered(v, t).map((f) => f.hidden)));
        if (!best || hidden < best.hidden - 10) best = { v, hidden };
        if (hidden <= 20) break;
      }
      return best.v;
    }

    moved(v, t) {
      const s = v.shot;
      const u = clamp((t - s.t0) / Math.max(0.5, s.t1 - s.t0));
      const w = { az: v.az, el: v.el, dist: v.dist, at: v.at.clone() };
      if (s.move === "push") w.dist *= mix(1.14, 1, out(u));
      else if (s.move === "pull") w.dist *= mix(1, 1.16, smooth(u));
      else if (s.move === "orbit") { w.az += mix(-15, 15, u); w.dist *= 1.06; }
      else if (s.move === "slide") w.at.add(V(mix(-0.05, 0.05, u) * v.dist, 0, 0));
      else if (s.move === "rise") { w.el += mix(-9, 7, smooth(u)); w.dist *= 1.03; }
      else w.dist *= mix(1.03, 1, u);
      return w;
    }

    fly(t) {
      const n = this.views.length;
      let i = 0;
      while (i < n - 1 && t >= this.views[i + 1].shot.t0) i++;
      const here = this.moved(this.views[i], t);
      const blend = (a, b, k) => {
        const w = { az: mix(a.az, b.az, k), el: mix(a.el, b.el, k), dist: Math.exp(mix(Math.log(a.dist), Math.log(b.dist), k)), at: a.at.clone().lerp(b.at, k) };
        w.dist *= 1 + 0.1 * Math.sin(Math.PI * k) * Math.min(1, a.at.distanceTo(b.at) / 6);
        return w;
      };
      const span = FLY[0] + FLY[1];
      const next = this.views[i + 1];
      if (next && !next.shot.cut && t > next.shot.t0 - FLY[0]) {
        return blend(here, this.moved(next, t), smooth((t - next.shot.t0 + FLY[0]) / span));
      }
      if (i > 0 && !this.views[i].shot.cut && t < this.views[i].shot.t0 + FLY[1]) {
        return blend(this.moved(this.views[i - 1], t), here, smooth((t - this.views[i].shot.t0 + FLY[0]) / span));
      }
      return here;
    }

    /* How much of each thing the scene looks at is seen, from ``v`` at ``t``. */
    covered(v, t) {
      this.place(this.moved(v, t));
      const rects = [...this.things.values()].filter((th) => th.spec.count === 1 && this.state(th, t).on).map((th) => {
        const b = this.bounds(th, t);
        const r = { id: th.spec.id, x0: 1e9, x1: -1e9, y0: 1e9, y1: -1e9 };
        for (const x of [b.x0, b.x1]) for (const y of [b.y0, b.y1]) for (const z of [b.z0, b.z1]) {
          const p = V(x, y, z).project(this.camera);
          r.x0 = Math.min(r.x0, (p.x + 1) / 2); r.x1 = Math.max(r.x1, (p.x + 1) / 2);
          r.y0 = Math.min(r.y0, (1 - p.y) / 2); r.y1 = Math.max(r.y1, (1 - p.y) / 2);
        }
        r.far = this.camera.position.distanceTo(V((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2, (b.z0 + b.z1) / 2));
        r.area = Math.max(1e-6, (r.x1 - r.x0) * (r.y1 - r.y0));
        return r;
      });
      return rects.filter((r) => v.shot.look.includes(r.id)).map((r) => {
        let hidden = 0;
        let by = null;
        for (const q of rects) {
          if (q === r || q.far >= r.far) continue;
          const w = Math.min(r.x1, q.x1) - Math.max(r.x0, q.x0);
          const h = Math.min(r.y1, q.y1) - Math.max(r.y0, q.y0);
          const part = w > 0 && h > 0 ? (w * h) / r.area : 0;
          if (part > hidden) { hidden = part; by = q.id; }
        }
        return { id: r.id, hidden: Math.round(hidden * 100), by, width: Math.round((r.x1 - r.x0) * 100), height: Math.round((r.y1 - r.y0) * 100) };
      });
    }

    /* What a reviewer cannot measure by eye, by scene. */
    report() {
      return this.views.flatMap((v) => this.covered(v, v.shot.t1 - 0.05).map((f) => ({ beat_id: v.shot.beat_id, ...f })));
    }

    signsAt(t, v) {
      this.place(v);
      const px = (2 * Math.tan(rad(FOV / 2))) / H;
      const shot = this.views.reduce((last, w) => (t >= w.shot.t0 - 0.2 ? w.shot : last), this.views[0].shot);
      for (const s of this.signs) {
        const th = this.things.get(s.id);
        const mesh = s.plate.mesh;
        const size = this.size(th);
        let k = 1;
        let text = s.label;
        let tone = "blue";
        const pos = V(th.now.x, th.now.y, th.now.z);
        if (s.a) {
          const p = (t - s.a.t) / s.a.d;
          k = back(p * 1.5) * clamp((s.a.shot.t1 + 0.15 - t) * 6);
          tone = s.a.tone || "blue";
          text = s.a.text;
          if (s.a.do === "count") text = `${number.format(Math.round(s.a.n * out(p)))}${s.a.text ? ` ${s.a.text}` : ""}`;
          pos.y += size.h + 0.45;
        } else {
          // Only what the scene looks at keeps its name on screen.
          k = shot.look.includes(s.id) ? 1 : 0;
          pos.y += 0.1;
          pos.z += size.d / 2 + 0.25;
        }
        mesh.visible = k > 0.01 && th.group.visible && Boolean(text);
        if (!mesh.visible) continue;
        s.plate.write(text, tone, Boolean(s.a));
        mesh.position.copy(pos);
        mesh.quaternion.copy(this.camera.quaternion);
        const depth = this.camera.position.distanceTo(pos);
        const unit = depth * px * (s.a ? 46 : 36); // plate height on screen, in design pixels
        mesh.scale.setScalar(unit * k);
        // Never outside the screen, and never naming something that is not on it.
        const q = pos.clone().project(this.camera);
        if (Math.abs(q.x) > 1.05 || q.y < -1.02) {
          mesh.visible = false;
          continue;
        }
        q.x = clamp(q.x, -0.64, 0.64);
        if (s.a) q.y = Math.min(q.y, 1 - (2 * ((shot.safe || SAFE_Y)[0] + 12)) / H); // under the title
        mesh.position.copy(q.unproject(this.camera));
      }
    }

    /* ---- One frame ---- */

    seek(t) {
      const hidden = this.dims.some(([a, b]) => t > a && t < b);
      const n = hidden ? Math.min(3, this.samples) : this.samples;
      const gl = this.gl;
      const [w, h] = this.pixels;
      const tan = Math.tan(rad(FOV / 2));
      const pair = (i, step, shift) => {
        const j = ((i * step) % n) + shift;
        return [(0.5 + j * 0.7548776662) % 1, (0.5 + j * 0.569840291) % 1];
      };
      gl.setRenderTarget(this.sum);
      gl.setClearColor(0x000000, 1);
      gl.clear();
      for (let i = 0; i < n; i++) {
        const at = t + ((i + 0.5) / n - 0.5) * (0.45 / 30);
        this.pose(at);
        const v = this.fly(at);
        this.signsAt(at, v);
        this.place(v);
        const cam = this.camera;
        const [l0, l1] = pair(i, 1, 0);
        const lens = Math.sqrt(l0) * 0.0062 * v.dist;
        const lx = Math.cos(l1 * 6.2832) * lens;
        const ly = Math.sin(l1 * 6.2832) * lens;
        const right = V(0, 0, 0).setFromMatrixColumn(cam.matrixWorld, 0);
        const up = V(0, 0, 0).setFromMatrixColumn(cam.matrixWorld, 1);
        cam.position.addScaledVector(right, lx).addScaledVector(up, ly);
        cam.updateMatrixWorld();
        const [j0, j1] = pair(i, 3, 5);
        cam.projectionMatrix.elements[8] += -lx / (v.dist * tan * cam.aspect) + ((j0 - 0.5) * 2) / w;
        cam.projectionMatrix.elements[9] += -ly / (v.dist * tan) + ((j1 - 0.5) * 2) / h;
        cam.projectionMatrixInverse.copy(cam.projectionMatrix).invert();
        this.scene.fog.near = v.dist * 1.25;
        this.scene.fog.far = v.dist * 3.4;
        this.lights(v, pair(i, 5, 9), pair(i, 7, 13));
        gl.autoClear = true;
        gl.setRenderTarget(this.one);
        gl.render(this.scene, cam);
        gl.autoClear = false;
        this.add.uniforms.k.value = 1 / n;
        gl.setRenderTarget(this.sum);
        gl.render(this.add.scene, this.flat);
      }
      gl.autoClear = true;
      gl.setRenderTarget(null);
      gl.render(this.show.scene, this.flat);
    }

    lights(v, [a, b], [c, d]) {
      const reach = clamp(v.dist * 0.62, 5, 26);
      const centre = V(v.at.x, 0, v.at.z);
      for (const l of [this.sun, this.sky]) {
        const cam = l.shadow.camera;
        cam.left = cam.bottom = -reach;
        cam.right = cam.top = reach;
        cam.near = 1;
        cam.far = 80;
        cam.updateProjectionMatrix();
        l.target.position.copy(centre);
        l.target.updateMatrixWorld();
      }
      const r = Math.sqrt(a) * 0.13;
      const turn = b * 6.2832;
      this.sun.position.copy(centre).addScaledVector(V(0.5 + Math.cos(turn) * r, 0.92, 0.62 + Math.sin(turn) * r).normalize(), 38);
      const up = Math.sqrt(1 - c * 0.93);
      const side = Math.sqrt(1 - up * up);
      this.sky.position.copy(centre).addScaledVector(V(Math.cos(d * 6.2832) * side, up, Math.sin(d * 6.2832) * side), 38);
    }
  }

  /* ``window.__world`` is what the page's clock moves; ``null`` when there is nothing to draw. */
  window.__startWorld = async () => {
    const canvas = document.getElementById("world");
    const raw = document.getElementById("world-data");
    if (!canvas || !raw) return;
    family = getComputedStyle(document.body).fontFamily;
    await document.fonts.load(`700 40px ${family}`);
    window.__world = new World(canvas, JSON.parse(raw.textContent), {
      samples: Number(canvas.dataset.samples || 16),
      scale: Number(canvas.dataset.scale || 1),
    });
  };
})();
