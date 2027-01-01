/* Draws a planned mural (see flat/schema.py and world/timeline.py) for any second: a pure
 * function of t, like world/world.js, but flat. Every shape becomes a list of points; the studio
 * adds the light side, the shadow, the background and the camera. Colours arrive as tones. */
(() => {
  "use strict";
  const W = 540;
  const H = 960;
  const SAFE_X = [44, 496];
  const SAFE_Y = [205, 640];
  const ZOOM = [20, 210]; // design pixels per unit
  const ENTER = ["drop", "rise", "grow", "draw"];
  const FLY = [0.2, 0.7]; // seconds before and after a scene starts
  const ASIDE = 0.3; // how solid is what the scene is not about
  const TAU = Math.PI * 2;
  const OPEN = (105 * Math.PI) / 180; // how far a lid turns
  const rad = (deg) => (deg * Math.PI) / 180;
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const mix = (a, b, k) => a + (b - a) * k;
  const smooth = (x) => { const p = clamp(x); return p * p * p * (p * (6 * p - 15) + 10); };
  const out = (x) => 1 - (1 - clamp(x)) ** 3;
  const back = (x) => { const p = clamp(x) - 1; return 1 + 2.7 * p * p * p + 1.7 * p * p; };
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
  const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  const blend = (a, b, k) => a.map((v, i) => mix(v, b[i], k));
  const css = (c, alpha = 1) => `rgba(${c.map((v) => Math.round(v)).join(",")},${alpha})`;
  const number = new Intl.NumberFormat("es-ES", { useGrouping: "always" });
  let family = "sans-serif";

  /* ---- Shapes as points ---------------------------------------------------- */

  const turned = (pts, a) => {
    const [c, s] = [Math.cos(a), Math.sin(a)];
    return pts.map(([x, y]) => [x * c - y * s, x * s + y * c]);
  };
  const moved = (pts, dx, dy) => pts.map(([x, y]) => [x + dx, y + dy]);

  function curve(pts, closed) {
    const n = pts.length;
    if (n < 3) return pts;
    const at = (i) => (closed ? pts[(i + n) % n] : pts[clamp(i, 0, n - 1)]);
    const all = [];
    for (let i = 0; i < (closed ? n : n - 1); i++) {
      const [p, q, r, s] = [at(i - 1), at(i), at(i + 1), at(i + 2)];
      for (let j = 0; j < 14; j++) {
        const u = j / 14;
        all.push([0, 1].map((k) => 0.5 * (2 * q[k] + (r[k] - p[k]) * u
          + (2 * p[k] - 5 * q[k] + 4 * r[k] - s[k]) * u * u + (3 * q[k] - p[k] - 3 * r[k] + s[k]) * u ** 3)));
      }
    }
    if (!closed) all.push(pts[n - 1]);
    return all;
  }

  function round(w, h, r) {
    const q = Math.min(r, w / 2, h / 2);
    const corners = [[w / 2 - q, h / 2 - q, 0], [q - w / 2, h / 2 - q, 1], [q - w / 2, q - h / 2, 2], [w / 2 - q, q - h / 2, 3]];
    return corners.flatMap(([x, y, k]) => Array.from({ length: q > 0 ? 13 : 1 }, (_, i) => {
      const a = (k + i / 12) * (Math.PI / 2);
      return [x + q * Math.cos(a), y + q * Math.sin(a)];
    }));
  }

  /* The outline of one shape around its centre: [points, closed]. */
  function outline(p) {
    const [w, h] = p.size || [1, 1];
    switch (p.shape) {
      case "oval": return [Array.from({ length: 96 }, (_, i) => [(w / 2) * Math.cos((i * TAU) / 96), (h / 2) * Math.sin((i * TAU) / 96)]), true];
      case "arc": {
        const [from, to] = (p.sweep || [0, 360]).map(rad);
        const whole = Math.abs(to - from) >= TAU - 0.001;
        const n = Math.max(8, Math.round(Math.abs(to - from) * 16));
        return [Array.from({ length: whole ? n : n + 1 }, (_, i) => [(w / 2) * Math.cos(mix(from, to, i / n)), (w / 2) * Math.sin(mix(from, to, i / n))]), whole];
      }
      case "poly": return [p.smooth ? curve(p.points, true) : p.points, true];
      case "line": return [p.smooth ? curve(p.points, false) : p.points, false];
      default: return [round(w, h, p.r ?? 0.12), true];
    }
  }

  function pathOf(lines, closed) {
    const path = new Path2D();
    for (const line of lines) {
      line.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)));
      if (closed) path.closePath();
    }
    return path;
  }

  const length = (line, closed) => line.reduce((sum, p, i) => {
    const q = i ? line[i - 1] : closed ? line[line.length - 1] : p;
    return sum + Math.hypot(p[0] - q[0], p[1] - q[1]);
  }, 0);

  const boxOf = (pts, grow = 0) => ({
    x0: Math.min(...pts.map((p) => p[0])) - grow, x1: Math.max(...pts.map((p) => p[0])) + grow,
    y0: Math.min(...pts.map((p) => p[1])) - grow, y1: Math.max(...pts.map((p) => p[1])) + grow,
  });
  const join = (boxes) => ({
    x0: Math.min(...boxes.map((b) => b.x0)), x1: Math.max(...boxes.map((b) => b.x1)),
    y0: Math.min(...boxes.map((b) => b.y0)), y1: Math.max(...boxes.map((b) => b.y1)),
  });
  const middle = (b) => [(b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2];

  /* A part with all its copies, ready to be painted many times. */
  function prepare(p) {
    const [x, y] = p.at || [0, 0];
    const [base, closed] = outline(p);
    const shape = turned(base, rad(p.rot || 0));
    const ring = p.around
      ? Array.from({ length: p.around[0] }, (_, i) => turned(moved(shape, 0, p.around[1]), (-i * TAU) / p.around[0]))
      : [shape];
    const [dx, dy] = p.step || [0, 0];
    const lines = Array.from({ length: p.n || 1 }, (_, i) => ring.map((r) => moved(r, x + i * dx, y + i * dy))).flat();
    const stroke = p.shape === "line" || p.shape === "arc" || p.paint === "stroke";
    const width = p.shape === "arc" ? p.size[1] : p.width || 0.14;
    const box = join(lines.map((l) => boxOf(l, stroke ? width / 2 : 0)));
    const one = boxOf(shape);
    return {
      lines, closed, stroke, width, box, text: p.shape === "text" ? p.text : null, size: p.size, rot: rad(p.rot || 0),
      path: pathOf(lines, closed), long: Math.max(...lines.map((l) => length(l, closed))),
      thin: Math.min(one.x1 - one.x0, one.y1 - one.y0),
      tone: p.tone || "main", soft: p.paint === "soft", role: p.role || "",
      centre: p.around || (p.n || 1) === 1 ? [x, y] : middle(box), pivot: p.pivot || null,
    };
  }

  /* ---- The mural ------------------------------------------------------------ */

  class Mural {
    constructor(canvas, data, scale) {
      this.canvas = canvas;
      this.data = data;
      this.scale = scale;
      canvas.width = Math.round(W * scale);
      canvas.height = Math.round(H * scale);
      this.main = canvas.getContext("2d");
      const layer = document.createElement("canvas");
      layer.width = canvas.width;
      layer.height = canvas.height;
      this.layer = layer.getContext("2d");
      this.c = this.main;
      this.color = Object.fromEntries(Object.entries(data.tones).map(([k, v]) => [k, rgb(v)]));
      this.actions = data.shots.flatMap((s) => s.actions.map((a) => ({ ...a, shot: s }))).sort((a, b) => a.t - b.t);
      this.things = new Map();
      data.things.forEach((spec, i) => this.things.set(spec.id, this.build(spec, i)));
      this.settle();
      for (const th of this.things.values()) this.crowd(th);
      this.wires();
      this.views = data.shots.map((s) => this.view(s));
      this.scenery();
    }

    build(spec, index) {
      const parts = spec.parts.map(prepare);
      const box = join(parts.map((p) => p.box));
      const acts = this.actions.filter((a) => a.who.includes(spec.id));
      const copies = Math.max(1, ...acts.filter((a) => a.do === "multiply").map((a) => a.n));
      const levels = parts.filter((p) => p.role === "level");
      const lid = parts.filter((p) => p.role === "lid");
      const hinge = lid.length ? this.hinge(lid) : null;
      const many = spec.count > 1 ? spec.count : copies;
      // What enters is not there before, whether or not somebody said so.
      const late = spec.hidden || ENTER.includes(acts[0]?.do);
      return { spec, index, parts, box, acts, late, many, hinge, tank: levels.length ? join(levels.map((p) => p.box)) : null, x: spec.at[0], y: spec.at[1] };
    }

    hinge(lid) {
      const box = join(lid.map((p) => p.box));
      const pivot = lid.find((p) => p.pivot)?.pivot || [box.x0, box.y0];
      const side = pivot[0] <= middle(box)[0] + 0.001 ? 1 : -1;
      const corners = [[box.x0, box.y0], [box.x1, box.y0], [box.x0, box.y1], [box.x1, box.y1]];
      const open = moved(turned(moved(corners, -pivot[0], -pivot[1]), side * OPEN), ...pivot);
      return { pivot, side, open: boxOf(open) };
    }

    /* Width, height and where the base is, as it stands. */
    size(th) {
      const s = th.spec.scale;
      const b = boxOf(turned([[th.box.x0, th.box.y0], [th.box.x1, th.box.y0], [th.box.x0, th.box.y1], [th.box.x1, th.box.y1]], rad(th.spec.turn)));
      return { w: (b.x1 - b.x0) * s, h: (b.y1 - b.y0) * s, x: b.x0 * s, y: b.y0 * s, top: b.y1 * s };
    }

    settle() {
      for (let i = 0; i < 4; i++) {
        for (const th of this.things.values()) {
          const base = th.spec.on && this.things.get(th.spec.on);
          if (!base) continue;
          const room = 0.4 * this.size(base).w;
          th.y = base.y + this.size(base).top - this.size(th).y;
          th.x = base.x + clamp(th.spec.at[0] - base.x, -room, room);
        }
      }
    }

    /* Where each copy goes: anywhere free around its place, or in tidy rows. */
    crowd(th) {
      if (th.many === 1) return;
      const rnd = random(th.index + 3);
      const s = this.size(th);
      const places = [];
      if (th.spec.count > 1) {
        const solids = [...this.things.values()].filter((o) => o.many === 1).map((o) => ({ o, s: this.size(o) }));
        for (let tries = 0; places.length < th.many && tries < th.many * 30; tries++) {
          const a = rnd() * TAU;
          const r = th.spec.spread * Math.sqrt(rnd());
          const p = { x: Math.cos(a) * r, y: Math.sin(a) * r * 0.62, seed: rnd() };
          const near = places.some((q) => Math.abs(q.x - p.x) < 0.8 * s.w && Math.abs(q.y - p.y) < 0.42 * s.h);
          const clear = solids.every(({ o, s: b }) => {
            const [x, y] = [th.x + p.x, th.y + p.y];
            return x + s.w / 2 < o.x + b.x || x - s.w / 2 > o.x + b.x + b.w || y + s.h < o.y + b.y || y > o.y + b.top;
          });
          if (!near && clear) places.push({ ...p, tone: p.seed < 0.45 ? "main" : p.seed < 0.85 ? "white" : "tint" });
        }
      } else {
        const cols = Math.ceil(Math.sqrt(th.many));
        for (let i = 0; i < th.many; i++) {
          const col = i % cols;
          places.push({ x: (col % 2 ? (col + 1) / 2 : -col / 2) * s.w * 1.16, y: Math.floor(i / cols) * s.h * 1.16, seed: rnd(), order: i });
        }
      }
      th.places = places.sort((a, b) => b.y - a.y);
    }

    wires() {
      this.links = [];
      this.streams = [];
      for (const a of this.actions) {
        if (a.do !== "link" && a.do !== "flow") continue;
        for (const id of a.who) {
          const twin = a.do === "flow" && this.links.find((l) => l.id === id && l.a.to === a.to);
          const line = twin ? twin.line : this.route(this.things.get(id), this.things.get(a.to));
          (a.do === "link" ? this.links : this.streams).push({ a, id, line, long: length(line, false) });
        }
      }
    }

    route(a, b) {
      const mid = (th) => { const s = this.size(th); return [th.x + s.x + s.w / 2, th.y + s.y + s.h / 2]; };
      const [p, q] = [mid(a), mid(b)];
      const far = Math.max(0.001, Math.hypot(q[0] - p[0], q[1] - p[1]));
      const d = [(q[0] - p[0]) / far, (q[1] - p[1]) / far];
      const edge = (th, c, sign) => {
        const s = this.size(th);
        const reach = th.spec.count > 1 ? 0.3 : Math.min(s.w / 2 / Math.max(0.001, Math.abs(d[0])), s.h / 2 / Math.max(0.001, Math.abs(d[1]))) + 0.16;
        const k = Math.min(reach, far * 0.42) * sign;
        return [c[0] + d[0] * k, c[1] + d[1] * k];
      };
      const [s, e] = [edge(a, p, 1), edge(b, q, -1)];
      const bend = Math.min(0.9, 0.14 * far) * (d[0] >= 0 ? 1 : -1);
      const m = [(s[0] + e[0]) / 2 - d[1] * bend, (s[1] + e[1]) / 2 + d[0] * bend];
      return Array.from({ length: 41 }, (_, i) => {
        const u = i / 40;
        return [0, 1].map((k) => (1 - u) ** 2 * s[k] + 2 * u * (1 - u) * m[k] + u * u * e[k]);
      });
    }

    /* ---- State of a thing at a moment ---- */

    state(th, t) {
      const s = {
        on: !th.late, x: th.x, y: th.y, turn: rad(th.spec.turn), size: th.spec.scale, wide: 1, tall: 1, alpha: 1,
        open: 0, apart: 0, broken: -1, mended: 0, ghost: 0, level: th.spec.level ?? 1, glow: 0, drawn: 1, alarm: 0,
        tone: th.spec.tone, from: th.spec.tone, blend: 1, spread: -1, hop: 0, hopping: 0,
      };
      for (const a of th.acts) {
        if (t < a.t) break;
        const since = t - a.t;
        const p = clamp(since / a.d);
        switch (a.do) {
          case "drop": {
            s.on = true;
            s.y += (1 - bounce(p)) * 6;
            const hit = 0.2 * Math.max(0, 1 - Math.abs(p - 0.6) / 0.12);
            s.tall *= 1 - hit;
            s.wide *= 1 + hit * 0.7;
            break;
          }
          case "rise": s.on = true; s.y -= (1 - back(p)) * 1.6; s.alpha *= clamp(p * 3); break;
          case "grow": s.on = true; s.size *= Math.max(0.001, back(p)); break;
          case "draw": s.on = true; s.drawn = p; break;
          case "leave": s.size *= Math.max(0.001, 1 - smooth(p)); if (p >= 1) s.on = false; break;
          case "go":
          case "stack": {
            const goal = this.things.get(a.to);
            const [g, m] = [this.size(goal), this.size(th)];
            const k = smooth(p);
            let to = [goal.x, goal.y + g.top - m.y];
            if (a.do === "go") {
              const [dx, dy] = [s.x - goal.x, s.y - goal.y];
              const side = Math.abs(dx) * (g.h + m.h) >= Math.abs(dy) * (g.w + m.w);
              to = side
                ? [goal.x + (dx < 0 ? g.x - m.x - m.w - 0.2 : g.x + g.w - m.x + 0.2), goal.y]
                : [goal.x, dy < 0 ? goal.y + g.y - m.top - 0.2 : goal.y + g.top - m.y + 0.2];
            }
            s.x = mix(s.x, to[0], k);
            s.y = mix(s.y, to[1], k) + Math.sin(Math.PI * k) * (a.do === "stack" ? 1.1 : 0.45);
            s.turn -= Math.sin(TAU * k) * 0.09 * Math.sign(to[0] - th.x || 1);
            break;
          }
          case "open": s.open = mix(s.open, 1, back(p)); break;
          case "close": s.open = mix(s.open, 0, smooth(p)); break;
          case "explode": s.apart = mix(s.apart, 1, back(p)); break;
          case "join":
            s.apart = mix(s.apart, 0, smooth(p));
            s.mended = smooth(p);
            if (s.mended >= 1) s.broken = -1;
            break;
          case "multiply": s.spread = p; break;
          case "fill": s.level = mix(s.level, a.level, smooth(p)); break;
          case "shake":
            if (p < 1) { s.x += Math.sin(since * 58) * 0.09 * (1 - p); s.turn += Math.sin(since * 47) * 0.035 * (1 - p); }
            if (since < 1.5) s.alarm = Math.max(s.alarm, clamp(0.5 + 3 * Math.cos(since * 12.6)));
            break;
          case "break": s.broken = since; s.mended = 0; break;
          case "glow": s.glow = 0.4 * out(p) + 0.6 * Math.sin(Math.PI * p); s.size *= 1 + 0.07 * Math.sin(Math.PI * p); break;
          case "paint": s.from = s.tone; s.tone = a.tone; s.blend = smooth(p); break;
          case "spin": s.turn -= TAU * smooth(p); break;
          case "hop": s.hop = p < 1 ? Math.sin(Math.PI * p) : 0; s.hopping = since; break;
          case "ghost": s.ghost = mix(s.ghost, 1, smooth(p)); break;
          case "solid": s.ghost = mix(s.ghost, 0, smooth(p)); break;
          default:
        }
      }
      return s;
    }

    /* Paint goes through white: half-way between blue and orange there is a purple nobody asked
     * for. It covers what is of the main tone, and a little of the rest. */
    dye(part, spec, s, main) {
      const own = part.tone === "main";
      const tone = (name) => (own ? this.color[name] : blend(this.color[part.tone], this.color[name], name === spec.tone ? 0 : 0.16));
      let c = tone(s.tone);
      if (s.blend < 1) c = s.blend < 0.5 ? blend(tone(s.from), this.color.white, s.blend * 1.6) : blend(blend(this.color.white, tone(s.from), 0.4 * (1 - s.blend)), c, s.blend * 2 - 1);
      if (own && main) c = this.color[main];
      if (s.alarm > 0) c = blend(c, this.color.warn, s.alarm * (own ? 1 : 0.4));
      return s.glow > 0 ? blend(c, this.color.white, (own ? 0.2 : 0.08) * s.glow) : c;
    }

    /* ---- Painting ---- */

    /* Everything ``draw`` paints, see-through as one piece. */
    faded(alpha, draw) {
      if (alpha >= 0.995 || this.c !== this.main) return draw();
      if (alpha <= 0.005) return undefined;
      const [from, to] = [this.main, this.layer];
      to.setTransform(1, 0, 0, 1, 0, 0);
      to.clearRect(0, 0, this.canvas.width, this.canvas.height);
      to.setTransform(from.getTransform());
      this.c = to;
      draw();
      this.c = from;
      from.save();
      from.setTransform(1, 0, 0, 1, 0, 0);
      from.globalAlpha = alpha;
      from.drawImage(to.canvas, 0, 0);
      from.restore();
      return undefined;
    }

    write(text, px, color, room) {
      const c = this.c;
      c.save();
      c.scale(1, -1);
      let size = px;
      do {
        c.font = `700 ${size}px ${family}`;
        size *= 0.94;
      } while (c.measureText(text).width > room && size > px * 0.2);
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillStyle = color;
      c.fillText(text, 0, px * 0.04);
      c.restore();
    }

    /* One part. ``drawn`` 0..1 traces its outline first and then lets the colour in. */
    paint(part, color, drawn, zoom) {
      const c = this.c;
      if (part.text) {
        if (drawn < 0.6) return;
        c.save();
        c.translate(...part.centre);
        c.rotate(part.rot);
        this.write(part.text, part.size[1], css(color, clamp((drawn - 0.6) * 2.5)), part.size[0]);
        c.restore();
        return;
      }
      c.lineCap = c.lineJoin = "round";
      if (part.stroke || drawn < 1) {
        const k = part.stroke ? smooth(drawn) : smooth(drawn / 0.7);
        const fade = part.stroke ? 1 : 1 - clamp((drawn - 0.7) / 0.3);
        if (k < 1) c.setLineDash([part.long * k + 0.0001, part.long * 1.02 + 0.1]);
        c.lineWidth = part.stroke ? part.width : Math.min(0.09, part.thin / 2);
        c.strokeStyle = css(color, fade);
        if (k > 0 && fade > 0) c.stroke(part.path);
        c.setLineDash([]);
        if (part.stroke) return;
      }
      const alpha = clamp((drawn - 0.55) / 0.35);
      if (alpha <= 0) return;
      if (part.soft) {
        c.fillStyle = css(color, 0.2 * alpha);
        c.fill(part.path);
        c.lineWidth = 0.07;
        c.strokeStyle = css(color, 0.75 * alpha);
        c.stroke(part.path);
        return;
      }
      // The light comes from the upper left: a darker edge stays on the other side.
      const edge = Math.min(0.2, part.thin * 0.13);
      if (edge * zoom < 1.5 || alpha < 1) {
        c.fillStyle = css(color, alpha);
        c.fill(part.path);
        return;
      }
      c.fillStyle = css(blend(color, this.color.deep, 0.26));
      c.fill(part.path);
      c.save();
      c.clip(part.path);
      c.translate(-edge, edge);
      c.fillStyle = css(color);
      c.fill(part.path);
      c.restore();
    }

    /* How a part moves alone: lids, wheels, a thing taken apart or broken. */
    shift(th, part, s, t, rnd) {
      const c = this.c;
      const [mx, my] = middle(th.box);
      const [px, py] = middle(part.box);
      const about = ([x, y], a) => { c.translate(x, y); c.rotate(a); c.translate(-x, -y); };
      if (s.apart > 0.001) c.translate((px - mx) * 0.55 * s.apart, (py - my) * 0.75 * s.apart);
      if (s.broken >= 0) {
        const [side, speed, up, spin] = [rnd() - 0.5, 0.7 + 1.5 * rnd(), 2 + 3 * rnd(), (rnd() - 0.5) * 7];
        const drop = Math.max(0, py - th.box.y0 - 0.15);
        const fall = (up + Math.sqrt(up * up + 26 * drop)) / 13;
        const k = Math.min(s.broken, fall) * (1 - s.mended); // mending runs the fall backwards
        c.translate((Math.sign(px - mx) * 0.6 + side) * speed * k, up * k - 6.5 * k * k);
        about([px, py], spin * k);
      }
      if (part.role === "lid" && s.open) about(th.hinge.pivot, th.hinge.side * OPEN * s.open);
      if (part.role === "spin") about(part.centre, -t * 2.1);
    }

    body(th, s, t, zoom, main) {
      const c = this.c;
      const rnd = random(th.index + 11);
      for (const part of th.parts) {
        c.save();
        this.shift(th, part, s, t, rnd);
        if (part.role === "level" && s.level < 1) {
          const b = th.tank;
          const top = mix(b.y0, b.y1, s.level);
          const wave = 0.05 * Math.min(1, s.level * 8, (1 - s.level) * 8);
          const pool = new Path2D();
          pool.moveTo(b.x0 - 1, b.y0 - 1);
          for (let i = 0; i <= 30; i++) {
            const x = mix(b.x0 - 0.1, b.x1 + 0.1, i / 30);
            pool.lineTo(x, top + wave * Math.sin(x * 4 + t * 4));
          }
          pool.lineTo(b.x1 + 1, b.y0 - 1);
          c.clip(pool);
        }
        this.paint(part, this.dye(part, th.spec, s, main), s.drawn, zoom);
        c.restore();
      }
    }

    /* The whole outline in one colour: what makes its shadow and its light. */
    silhouette(th, s, t, color, blur = 0) {
      const c = this.c;
      const rnd = random(th.index + 11);
      c.shadowColor = blur ? color : "transparent";
      c.shadowBlur = blur * this.scale;
      for (const part of th.parts) {
        if (part.text || part.soft) continue;
        c.save();
        this.shift(th, part, s, t, rnd);
        c.fillStyle = c.strokeStyle = color;
        c.lineWidth = part.width;
        c.lineCap = c.lineJoin = "round";
        if (part.stroke) c.stroke(part.path); else c.fill(part.path);
        c.restore();
      }
      c.shadowBlur = 0;
      c.shadowColor = "transparent";
    }

    thing(th, t, zoom) {
      const s = this.state(th, t);
      if (!s.on || s.size < 0.004) return;
      const c = this.c;
      const near = zoom * s.size;
      const jump = th.many === 1 && s.hop ? Math.abs(Math.sin(s.hopping * 9)) * 0.4 * s.hop : 0;
      const float = th.spec.on || th.many > 1 ? 0 : 0.022 * Math.sin(t * 1.7 + th.index * 1.9);
      const pose = (x, y, k, draw) => {
        this.c.save();
        this.c.translate(x, y);
        this.c.rotate(s.turn);
        this.c.scale(s.size * s.wide * k, s.size * s.tall * k);
        draw();
        this.c.restore();
      };
      if (th.many > 1) {
        for (const p of th.places) {
          let k = 1;
          let y = 0;
          if (th.spec.count > 1) y = Math.abs(Math.sin(t * 3.2 + p.seed * 20)) * 0.05 + (s.hop ? Math.abs(Math.sin(s.hopping * 8 + p.seed * 6)) * 0.5 * s.hop : 0);
          else if (p.order > 0) k = s.spread < 0 ? 0 : back(clamp(s.spread * 1.7 - (0.7 * p.order) / th.places.length));
          if (k > 0.004) this.faded(s.alpha * mix(1, 0.25, s.ghost), () => pose(s.x + p.x, s.y + p.y + y, k, () => this.body(th, s, t, near, p.tone === "main" ? null : p.tone)));
        }
        return;
      }
      const solid = s.drawn >= 1 && s.broken < 0 ? 1 - s.ghost : 0;
      if (solid > 0 && !th.spec.on) {
        const z = this.size(th);
        const lift = clamp(1 - Math.abs(s.y + jump - th.y) / 5);
        c.fillStyle = css(this.color.deep, 0.5 * solid * lift * s.alpha);
        c.beginPath();
        c.ellipse(s.x + z.x + z.w / 2, (th.acts.some((a) => a.do === "stack" || a.do === "go") ? s.y : th.y) + z.y - 0.06, Math.max(0.01, z.w * 0.5 * lift), 0.13, 0, 0, TAU);
        c.fill();
      }
      this.faded(s.alpha * mix(1, 0.25, s.ghost), () => {
        if (s.glow > 0.01) pose(s.x, s.y + jump + float, 1, () => this.silhouette(th, s, t, css(this.color[s.tone], 0.9 * s.glow), 46));
        if (solid > 0) pose(s.x + 0.09, s.y + jump + float - 0.1, 1, () => this.silhouette(th, s, t, css(this.color.deep, 0.38 * solid)));
        pose(s.x, s.y + jump + float, 1, () => this.body(th, s, t, near, null));
      });
      this.scan(th, s, t);
    }

    scan(th, s, t) {
      const a = th.acts.findLast((x) => x.do === "scan" && t >= x.t && t <= x.t + x.d);
      if (!a) return;
      const c = this.c;
      const z = this.size(th);
      const [x0, y0] = [s.x + z.x - 0.15, s.y + z.y - 0.15];
      const x = mix(x0, x0 + z.w + 0.3, smooth((t - a.t) / a.d));
      const light = c.createLinearGradient(x - 1, 0, x, 0);
      light.addColorStop(0, css(this.color.tint, 0));
      light.addColorStop(1, css(this.color.tint, 0.55));
      c.fillStyle = light;
      c.fillRect(Math.max(x0, x - 1), y0, Math.min(1, x - x0), z.h + 0.3);
      c.fillStyle = css(this.color.white);
      c.fillRect(x - 0.03, y0, 0.06, z.h + 0.3);
    }

    seen(id, t) { return this.state(this.things.get(id), t).on; }

    connect(t) {
      const c = this.main;
      c.lineCap = c.lineJoin = "round";
      for (const l of this.links) {
        const p = smooth((t - l.a.t) / l.a.d);
        if (t < l.a.t || !this.seen(l.id, t) || !this.seen(l.a.to, t)) continue;
        const path = pathOf([l.line], false);
        for (const [tone, width] of [["deep", 0.3], [l.a.tone || "tint", 0.13]]) {
          c.setLineDash([l.long * p + 0.0001, l.long * 1.1]);
          c.lineWidth = width;
          c.strokeStyle = css(this.color[tone], tone === "deep" ? 0.55 : 1);
          c.stroke(path);
        }
        c.setLineDash([]);
        c.fillStyle = css(this.color[l.a.tone || "tint"]);
        for (const [x, y] of [l.line[0], l.line[Math.round(40 * p)]]) { c.beginPath(); c.arc(x, y, 0.17, 0, TAU); c.fill(); }
      }
    }

    flow(t) {
      const c = this.main;
      for (const s of this.streams) {
        const end = s.a.shot.t1 + 0.4;
        if (t < s.a.t || t >= end || !this.seen(s.id, t) || !this.seen(s.a.to, t)) continue;
        const n = clamp(s.a.n || 6, 1, 16);
        for (let i = 0; i < n; i++) {
          const run = ((t - s.a.t) * 2.8) / Math.max(1, s.long) - i / n;
          if (run < 0) continue;
          const u = run % 1;
          const [a, b] = [s.line[Math.floor(u * 40)], s.line[Math.min(40, Math.floor(u * 40) + 1)]];
          const k = (u * 40) % 1;
          const r = 0.17 * Math.max(0, Math.min(1, u * 9, (1 - u) * 9, (end - t) * 4));
          c.fillStyle = css(this.color[s.a.tone || "white"]);
          c.beginPath();
          c.roundRect(mix(a[0], b[0], k) - r, mix(a[1], b[1], k) - r, 2 * r, 2 * r, r * 0.45);
          c.fill();
        }
      }
    }

    /* ---- Camera ---- */

    bounds(th, t) {
      const s = this.state(th, t);
      const z = this.size(th);
      const wide = th.spec.count > 1 ? Math.min(3, 0.75 * th.spec.spread) : 0;
      const b = { x0: s.x + z.x - wide, x1: s.x + z.x + z.w + wide, y0: s.y + z.y - 0.62 * wide, y1: s.y + z.top + 0.62 * wide };
      if (s.apart > 0.5) { b.x0 -= 0.28 * z.w; b.x1 += 0.28 * z.w; b.y0 -= 0.38 * z.h; b.y1 += 0.38 * z.h; }
      if (s.open > 0.5 && th.hinge) {
        const o = th.hinge.open;
        const k = th.spec.scale;
        b.x0 = Math.min(b.x0, s.x + o.x0 * k); b.x1 = Math.max(b.x1, s.x + o.x1 * k); b.y1 = Math.max(b.y1, s.y + o.y1 * k);
      }
      if (s.spread >= 0) for (const p of th.places) { b.x0 = Math.min(b.x0, s.x + p.x + z.x); b.x1 = Math.max(b.x1, s.x + p.x + z.x + z.w); b.y1 = Math.max(b.y1, s.y + p.y + z.top); }
      return b;
    }

    /* The closest view of what the scene looks at, under the title and over the captions. */
    view(shot) {
      const moments = [...shot.actions.map((a) => a.t + a.d), shot.t1 - 0.05];
      const box = join(shot.look.flatMap((id) => {
        const th = this.things.get(id);
        const seen = moments.filter((t) => this.state(th, t).on);
        return (seen.length ? seen : [shot.t1]).map((t) => this.bounds(th, t));
      }));
      const safe = [...(shot.safe || SAFE_Y)];
      if (shot.actions.some((a) => a.do === "say" || a.do === "count")) safe[0] += 50; // the sign goes over it
      if (shot.look.some((id) => this.things.get(id).spec.label)) safe[1] -= 40;
      const fit = Math.min((SAFE_X[1] - SAFE_X[0]) / (box.x1 - box.x0), (safe[1] - safe[0]) / (box.y1 - box.y0));
      const zoom = clamp(fit / 1.05, ...ZOOM);
      const [x, y] = middle(box);
      return { shot, zoom, x, y: y - (H / 2 - (safe[0] + safe[1]) / 2) / zoom, box };
    }

    moved(v, t) {
      const s = v.shot;
      const u = clamp((t - s.t0) / Math.max(0.5, s.t1 - s.t0));
      const w = { zoom: v.zoom, x: v.x, y: v.y };
      if (s.move === "push") w.zoom *= mix(0.88, 1, out(u));
      else if (s.move === "pull") w.zoom *= mix(1, 0.86, smooth(u));
      else if (s.move === "slide") { w.zoom *= 0.95; w.x += (mix(-13, 13, u)) / v.zoom; }
      else if (s.move === "rise") { w.zoom *= 0.95; w.y += (mix(-20, 14, smooth(u))) / v.zoom; }
      else w.zoom *= mix(0.975, 1, u);
      return w;
    }

    fly(t) {
      let i = 0;
      while (i < this.views.length - 1 && t >= this.views[i + 1].shot.t0) i++;
      const here = this.moved(this.views[i], t);
      const between = (a, b, k) => {
        const far = Math.hypot(a.x - b.x, a.y - b.y) * Math.min(a.zoom, b.zoom);
        const zoom = Math.exp(mix(Math.log(a.zoom), Math.log(b.zoom), k)) * (1 - 0.3 * Math.sin(Math.PI * k) * Math.min(1, far / 900));
        return { zoom, x: mix(a.x, b.x, k), y: mix(a.y, b.y, k) };
      };
      const at = (v) => smooth((t - v.shot.t0 + FLY[0]) / (FLY[0] + FLY[1]));
      const [prev, now, next] = [this.views[i - 1], this.views[i], this.views[i + 1]];
      if (next && !next.shot.cut && t > next.shot.t0 - FLY[0]) return between(here, this.moved(next, t), at(next));
      if (prev && !now.shot.cut && t < now.shot.t0 + FLY[1]) return between(this.moved(prev, t), here, at(now));
      return here;
    }

    /* How much a thing matters now: what the scene neither looks at nor moves steps back. */
    focus(th, t) {
      const matters = (v) => (v.shot.look.includes(th.spec.id) || v.shot.actions.some((a) => a.who.includes(th.spec.id) || a.to === th.spec.id) ? 1 : ASIDE);
      let i = 0;
      while (i < this.views.length - 1 && t >= this.views[i + 1].shot.t0) i++;
      const now = this.views[i];
      return i ? mix(matters(this.views[i - 1]), matters(now), smooth((t - now.shot.t0) / FLY[1])) : matters(now);
    }

    aim(v, depth = 1) {
      const k = v.zoom * this.scale;
      const zoom = depth === 1 ? k : k * depth + (1 - depth) * 60 * this.scale;
      this.main.setTransform(zoom, 0, 0, -zoom, (W / 2) * this.scale - v.x * zoom * (depth === 1 ? 1 : depth), (H / 2) * this.scale + v.y * zoom * (depth === 1 ? 1 : depth));
    }

    /* ---- Background ---- */

    scenery() {
      const rnd = random(this.data.things.length * 31 + this.data.shots.length);
      const kinds = ["ring", "disc", "cross", "ring", "disc"];
      this.far = Array.from({ length: 70 }, (_, i) => ({ kind: kinds[i % 5], x: (rnd() - 0.5) * 60, y: (rnd() - 0.5) * 60, r: 0.25 + rnd() * (i % 5 === 1 ? 2.6 : 0.9), a: 0.05 + rnd() * 0.07 }));
    }

    behind(v) {
      const c = this.main;
      const k = this.scale;
      c.setTransform(k, 0, 0, k, 0, 0);
      const light = c.createRadialGradient(W / 2, 420, 40, W / 2, 440, 640);
      light.addColorStop(0, css(blend(this.color.table, this.color.blue, 0.1)));
      light.addColorStop(0.55, css(blend(this.color.table, this.color.sky, 0.55)));
      light.addColorStop(1, css(this.color.sky));
      c.fillStyle = light;
      c.fillRect(0, 0, W, H);
      this.aim(v, 0.45);
      for (const f of this.far) {
        c.fillStyle = c.strokeStyle = css(this.color.blue, f.a);
        c.lineWidth = 0.09;
        c.beginPath();
        if (f.kind === "cross") { c.moveTo(f.x - 0.2, f.y); c.lineTo(f.x + 0.2, f.y); c.moveTo(f.x, f.y - 0.2); c.lineTo(f.x, f.y + 0.2); c.stroke(); continue; }
        c.arc(f.x, f.y, f.r, 0, TAU);
        if (f.kind === "ring") c.stroke(); else c.fill();
      }
      this.aim(v);
      for (const { box } of this.views) {
        const [x, y] = middle(box);
        const r = 0.56 * Math.hypot(box.x1 - box.x0, box.y1 - box.y0) + 0.3;
        c.fillStyle = css(this.color.blue, 0.085);
        c.beginPath(); c.arc(x, y, r, 0, TAU); c.fill();
        c.strokeStyle = css(this.color.blue, 0.2);
        c.lineWidth = 0.04;
        c.beginPath(); c.arc(x, y, r + 0.35, 0, TAU); c.stroke();
      }
    }

    /* ---- Signs: always the same size on screen ---- */

    signs(t, v) {
      const c = this.main;
      const k = this.scale;
      const shot = this.views.reduce((last, w) => (t >= w.shot.t0 ? w.shot : last), this.views[0].shot);
      const top = (shot.safe || SAFE_Y)[0];
      const plate = (th, text, tone, over, grown) => {
        const s = this.state(th, t);
        if (!s.on || !text || grown <= 0.01) return;
        const z = this.size(th);
        const px = over ? 26 : 20;
        c.setTransform(k, 0, 0, k, 0, 0);
        c.font = `700 ${px}px ${family}`;
        const w = c.measureText(text).width + px * 1.3;
        const h = px * 1.75;
        const sx = W / 2 + (s.x + z.x + z.w / 2 - v.x) * v.zoom;
        const sy = H / 2 - (s.y + (over ? z.top : z.y) - v.y) * v.zoom + (over ? -h / 2 - 14 : h / 2 + 12);
        if (sx < -20 || sx > W + 20 || sy > H) return;
        c.translate(clamp(sx, w / 2 + 14, W - w / 2 - 14), over ? Math.max(sy, top + h / 2 - 4) : sy);
        c.scale(grown, grown);
        c.beginPath();
        c.roundRect(-w / 2, -h / 2, w, h, h * 0.32);
        c.fillStyle = css(this.color.sky, 0.95);
        c.fill();
        c.lineWidth = 2.5;
        c.strokeStyle = css(this.color[tone]);
        c.stroke();
        c.fillStyle = css(this.color.white);
        c.textAlign = "center";
        c.textBaseline = "middle";
        c.fillText(text, 0, px * 0.06);
      };
      for (const th of this.things.values()) {
        if (!th.spec.label || !shot.look.includes(th.spec.id)) continue;
        const enter = th.acts.find((a) => ENTER.includes(a.do));
        plate(th, th.spec.label, "blue", false, th.late && enter ? out((t - enter.t - 0.5 * enter.d) * 3) : 1);
      }
      for (const a of this.actions) {
        if ((a.do !== "say" && a.do !== "count") || t < a.t) continue;
        const p = (t - a.t) / a.d;
        const text = a.do === "count" ? `${number.format(Math.round(a.n * out(p)))}${a.text ? ` ${a.text}` : ""}` : a.text;
        plate(this.things.get(a.who[0]), text, a.tone || "blue", true, back(p * 1.5) * clamp((a.shot.t1 + 0.15 - t) * 6));
      }
    }

    /* What a reviewer cannot measure by eye, by scene: the same facts as the 3D world. */
    report() {
      const order = [...this.things.values()];
      return this.views.flatMap((v) => {
        const t = v.shot.t1 - 0.05;
        const boxes = order.filter((th) => th.many === 1 && this.state(th, t).on).map((th) => ({ id: th.spec.id, on: th.spec.on, ...this.bounds(th, t) }));
        const zoom = this.moved(v, t).zoom;
        return boxes.filter((b) => v.shot.look.includes(b.id)).map((b) => {
          const area = Math.max(1e-6, (b.x1 - b.x0) * (b.y1 - b.y0));
          let hidden = 0;
          let by = null;
          for (const q of boxes.slice(boxes.indexOf(b) + 1)) {
            const w = Math.min(b.x1, q.x1) - Math.max(b.x0, q.x0);
            const h = Math.min(b.y1, q.y1) - Math.max(b.y0, q.y0);
            const part = w > 0 && h > 0 ? (w * h) / area : 0;
            if (part > hidden) { hidden = part; by = q.id; }
          }
          const share = (size, all) => Math.round((size * zoom * 100) / all);
          return { beat_id: v.shot.beat_id, id: b.id, hidden: Math.round(hidden * 100), by, width: share(b.x1 - b.x0, W), height: share(b.y1 - b.y0, H) };
        });
      });
    }

    /* In a mixed video the mural is only there during its scenes. */
    shown(t) {
      const spans = this.data.spans;
      if (!spans) return 1;
      return Math.max(0, ...spans.map(([a, b]) => clamp(Math.min((t - a) / 0.25 + (a <= 0 ? 1 : 0), t < b ? 1 : 0))));
    }

    seek(t) {
      const alpha = this.shown(t);
      this.canvas.style.opacity = alpha;
      if (alpha <= 0) return;
      const v = this.fly(t);
      this.behind(v);
      this.connect(t);
      for (const th of this.things.values()) { this.aim(v); this.faded(this.focus(th, t), () => this.thing(th, t, v.zoom)); }
      this.aim(v);
      this.flow(t);
      this.signs(t, v);
    }
  }

  /* ``window.__flat`` is what the page's clock moves, when there is something to draw. */
  window.__startFlat = async () => {
    const canvas = document.getElementById("flat");
    const raw = document.getElementById("flat-data");
    if (!canvas || !raw) return;
    family = getComputedStyle(document.body).fontFamily;
    await document.fonts.load(`700 40px ${family}`);
    window.__flat = new Mural(canvas, JSON.parse(raw.textContent), Number(canvas.dataset.scale || 1));
  };
})();
