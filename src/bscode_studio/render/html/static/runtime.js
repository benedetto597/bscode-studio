/* Deterministic timeline runtime for the BSCode HTML scene engine.
 * No requestAnimationFrame, no timers: window.__seek(t) is a pure function of t.
 */
(() => {
  "use strict";

  const formatters = new Map();
  function getFormatter(decimals) {
    if (!formatters.has(decimals)) {
      formatters.set(
        decimals,
        new Intl.NumberFormat("es-ES", {
          minimumFractionDigits: decimals,
          maximumFractionDigits: decimals,
          useGrouping: "always", // es-ES would print 1200 (no separator below 10.000)
        })
      );
    }
    return formatters.get(decimals);
  }

  function resolvePath(selector) {
    if (!selector) return null;
    if (
      selector.startsWith("#") ||
      selector.startsWith(".") ||
      selector.includes(" ") ||
      selector.includes("[")
    ) {
      return document.querySelector(selector);
    }
    return document.getElementById(selector) || document.querySelector(selector);
  }

  function easeInOutQuad(p) {
    return p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
  }

  function easeOutCubic(p) {
    return 1 - Math.pow(1 - p, 3);
  }

  let initialized = false;
  let beats = [];
  let dots = [];
  let counters = [];
  let clips = [];

  function ensureInit() {
    if (initialized) return;
    beats = Array.from(document.querySelectorAll("section.beat")).map((el) => ({
      el,
      start: Number(el.dataset.start || 0),
      end: Number(el.dataset.end || 0),
    }));
    dots = Array.from(document.querySelectorAll(".dot[data-path]")).map((el) => {
      const path = resolvePath(el.dataset.path);
      return {
        el,
        path,
        len: path && typeof path.getTotalLength === "function" ? path.getTotalLength() : 0,
        start: Number(el.dataset.start || 0),
        dur: Number(el.dataset.dur || 1),
        loops: Number(el.dataset.loops || 1),
      };
    });
    counters = Array.from(document.querySelectorAll("[data-count]")).map((el) => {
      const rawDecimals = el.dataset.decimals;
      const decimals =
        rawDecimals !== undefined && rawDecimals !== "" ? Math.max(0, Number(rawDecimals)) : 0;
      return {
        el,
        from: Number(el.dataset.from ?? 0),
        to: Number(el.dataset.to ?? 0),
        start: Number(el.dataset.start ?? 0),
        dur: Number(el.dataset.dur ?? 0),
        decimals,
      };
    });
    clips = Array.from(document.querySelectorAll("canvas[data-clip]")).map((el) => ({
      el,
      ctx: el.getContext("2d"),
      beat: el.closest("section.beat"),
      fps: Number(el.dataset.fps || 16),
      start: Number(el.dataset.start || 0),
      frames: Array.from({ length: Number(el.dataset.frames || 0) }, (_, i) => {
        const img = new Image();
        img.src = `${el.dataset.clip}${String(i + 1).padStart(4, "0")}.jpg`;
        return img;
      }),
    }));
    initialized = true;
  }

  const domReady =
    document.readyState === "loading"
      ? new Promise((resolve) =>
          document.addEventListener("DOMContentLoaded", resolve, { once: true })
        )
      : Promise.resolve();

  window.__seek = (t) => {
    ensureInit();
    const time = Number(t) || 0;

    // 1. Toggle hidden FIRST so newly visible beats instantiate their CSS animations
    //    before we freeze every animation at time * 1000.
    for (const b of beats) {
      b.el.hidden = !(time >= b.start - 0.5 && time <= b.end + 0.5);
    }

    // 2. Freeze every CSS/Web animation deterministically at time * 1000 ms.
    const ms = time * 1000;
    for (const anim of document.getAnimations()) {
      anim.pause();
      anim.currentTime = ms;
    }
    // Force style and layout flush so the paused animation state commits before capture.
    void document.body.getBoundingClientRect();

    // 3. Position path-following dots along their SVG paths.
    for (const d of dots) {
      if (!d.path || typeof d.path.getTotalLength !== "function") {
        d.el.style.opacity = "0";
        continue;
      }
      if (d.len <= 0) {
        d.len = d.path.getTotalLength();
      }
      if (d.len <= 0) {
        d.el.style.opacity = "0";
        continue;
      }
      const local = d.dur > 0 ? (time - d.start) / d.dur : time >= d.start ? d.loops : -1;
      if (local < 0 || local >= d.loops) {
        d.el.style.opacity = "0";
        continue;
      }
      const p = local % 1;
      const pt = d.path.getPointAtLength(easeInOutQuad(p) * d.len);
      d.el.style.opacity = String(Math.min(1, p * 6, (1 - p) * 6));
      d.el.style.transform = `translate(${pt.x}px, ${pt.y}px)`;
    }

    // 4. Update formatted count-up numbers.
    for (const c of counters) {
      let raw;
      if (time <= c.start) {
        raw = c.from;
      } else if (c.dur <= 0 || time >= c.start + c.dur) {
        raw = c.to;
      } else {
        const p = (time - c.start) / c.dur;
        raw = c.from + (c.to - c.from) * easeOutCubic(p);
      }
      const val = c.decimals > 0 ? Number(raw.toFixed(c.decimals)) : Math.round(raw);
      c.el.textContent = getFormatter(c.decimals).format(val);
    }

    // 5. Paint the clip frame for this moment: forwards, then backwards, so it never jumps.
    for (const c of clips) {
      if (c.beat && c.beat.hidden) continue;
      const last = c.frames.length - 1;
      const step = Math.max(0, Math.floor((time - c.start) * c.fps + 1e-6));
      const turn = last > 0 ? step % (2 * last) : 0;
      const frame = c.frames[turn > last ? 2 * last - turn : turn];
      if (frame && frame.naturalWidth > 0) {
        c.ctx.drawImage(frame, 0, 0, c.el.width, c.el.height);
      }
    }

    // 6. The 3D world and the mural behind the scenes, when the document has them.
    if (window.__world) window.__world.seek(time);
    if (window.__flat) window.__flat.seek(time);
  };

  window.__ready = (async () => {
    await domReady;
    ensureInit();
    if (document.fonts && document.fonts.ready) {
      await document.fonts.ready;
    }
    const imgs = [...document.images, ...clips.flatMap((c) => c.frames)];
    await Promise.all(
      imgs.map((img) => {
        if (img.complete) {
          return typeof img.decode === "function"
            ? img.decode().catch(() => {})
            : Promise.resolve();
        }
        return new Promise((resolve) => {
          const finish = () => {
            if (typeof img.decode === "function") {
              img.decode().catch(() => {}).finally(resolve);
            } else {
              resolve();
            }
          };
          img.addEventListener("load", finish, { once: true });
          img.addEventListener("error", resolve, { once: true });
        });
      })
    );
    if (window.__startWorld) await window.__startWorld();
    if (window.__startFlat) await window.__startFlat();
    window.__seek(0);
    return true;
  })();
})();
