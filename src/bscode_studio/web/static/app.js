// BSCode Studio panel: tabs, counters, teleprompter, copy, toast. Vanilla, no build.
(function () {
  "use strict";

  // --- tabs (hash keeps the active platform across HX-Refresh reloads) -------------------
  function selectTab(name, push) {
    var tabs = document.querySelectorAll('[role="tab"][data-tab]');
    if (!tabs.length) return;
    var found = false;
    tabs.forEach(function (t) { if (t.dataset.tab === name) found = true; });
    if (!found) name = tabs[0].dataset.tab;
    tabs.forEach(function (t) {
      var on = t.dataset.tab === name;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      var panel = document.getElementById(t.getAttribute("aria-controls"));
      if (panel) panel.hidden = !on;
    });
    if (push) history.replaceState(null, "", "#" + name);
  }

  document.addEventListener("click", function (e) {
    var tab = e.target.closest('[role="tab"][data-tab]');
    if (tab) selectTab(tab.dataset.tab, true);
  });

  // --- character counters (code points, like Python len) ---------------------------------
  function len(s) { return [...s].length; }

  function updateCounters(form) {
    form.querySelectorAll("output.counter").forEach(function (out) {
      var limit = parseInt(out.dataset.limit, 10);
      if (out.dataset.tags) {
        var f = form.elements[out.dataset.tags];
        var n = f ? f.value.split(/[\s,]+/).filter(Boolean).length : 0;
        var min = parseInt(out.dataset.min || "0", 10);
        out.textContent = n + "/" + limit;
        out.classList.toggle("over", n > limit || n < min);
        return;
      }
      var total = parseInt(out.dataset.fixed || "0", 10);
      out.dataset.count.split(" ").forEach(function (name) {
        var el = form.elements[name];
        if (el) total += len(el.value.trim());
      });
      out.textContent = total + "/" + limit;
      out.classList.toggle("over", total > limit);
    });
  }

  document.addEventListener("input", function (e) {
    var form = e.target.form;
    if (form && form.querySelector("output.counter")) updateCounters(form);
  });

  // --- teleprompter: 2.5 words/s, tap to pause ------------------------------------------
  function Teleprompter(stage) {
    var box = stage.querySelector(".stage-scroll");
    var hint = document.querySelector("[data-tp-hint]");
    var wps = parseFloat(box.dataset.wps || "2.5");
    var words = box.textContent.trim().split(/\s+/).length;
    var playing = false, last = 0, pos = 0;

    function speed() {
      var text = box.querySelector("p");
      return text.offsetHeight / (words / wps); // px per second
    }
    function frame(ts) {
      if (!playing) return;
      if (last) pos += (ts - last) / 1000 * speed();
      last = ts;
      box.scrollTop = pos;
      if (pos >= box.scrollHeight - box.clientHeight) { pause(); return; }
      requestAnimationFrame(frame);
    }
    function play() {
      if (playing) return;
      playing = true; last = 0; pos = box.scrollTop;
      stage.classList.add("playing");
      if (hint) hint.textContent = "Toca para pausar";
      requestAnimationFrame(frame);
    }
    function pause() {
      playing = false;
      stage.classList.remove("playing");
      if (hint) hint.textContent = "En pausa: toca para seguir";
    }
    function reset() { pause(); pos = 0; box.scrollTop = 0; if (hint) hint.textContent = "Toca el texto para empezar"; }

    box.addEventListener("click", function () { playing ? pause() : play(); });
    box.addEventListener("keydown", function (e) {
      if (e.key === " " || e.key === "Enter") { e.preventDefault(); playing ? pause() : play(); }
    });
    document.querySelectorAll("[data-tp-reset]").forEach(function (b) { b.addEventListener("click", reset); });
    document.addEventListener("tp:start", function () { reset(); play(); });
    document.addEventListener("tp:pause", pause);
  }

  // --- copy caption ---------------------------------------------------------------------
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    var src = document.getElementById(btn.dataset.copy);
    if (!src) return;
    var done = function () { btn.textContent = "Copiado"; setTimeout(function () { btn.textContent = "Copiar texto"; }, 2000); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(src.value).then(done, function () { src.hidden = false; src.select(); });
    } else {
      src.hidden = false; src.focus(); src.select();
      try { if (document.execCommand("copy")) done(); } catch (err) { /* text stays selected */ }
    }
  });

  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-reload]")) location.reload();
  });

  // --- toast ----------------------------------------------------------------------------
  var toastTimer = 0;
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-dismiss]")) e.target.closest(".flash").remove();
  });
  document.addEventListener("htmx:afterSwap", function (e) {
    if (e.target.id === "toast") {
      clearTimeout(toastTimer);
      toastTimer = setTimeout(function () { e.target.innerHTML = ""; }, 7000);
    }
    var form = e.target.querySelector && e.target.querySelector("form");
    if (form) updateCounters(form);
  });
  document.addEventListener("htmx:sendError", function () {
    var t = document.getElementById("toast");
    if (t) t.innerHTML = '<div class="flash error" role="alert"><p>Sin conexión con el panel. ¿Sigue activo Tailscale?</p></div>';
  });

  document.addEventListener("DOMContentLoaded", function () {
    selectTab((location.hash || "").slice(1), false);
    document.querySelectorAll("[data-teleprompter]").forEach(function (s) { new Teleprompter(s); });
  });
})();

// --- TikTok Direct Post form: disclosure options, consent text, branded != private ----------
(function () {
  "use strict";
  function sync(fs) {
    var disclose = fs.querySelector("[data-tt-disclose]");
    var organic = fs.querySelector("[data-tt-organic]");
    var branded = fs.querySelector("[data-tt-branded]");
    var on = disclose && disclose.checked;
    var box = fs.querySelector("[data-tt-brand]");
    if (box) box.hidden = !on;
    var isBranded = on && branded && branded.checked;
    var need = fs.querySelector("[data-tt-brand-need]");
    if (need) need.hidden = !(on && !(organic && organic.checked) && !isBranded);
    var plain = fs.querySelector("[data-tt-consent]");
    var withBc = fs.querySelector("[data-tt-consent-branded]");
    if (plain) plain.hidden = !!isBranded;
    if (withBc) withBc.hidden = !isBranded;
    var priv = fs.querySelector('select[name="tt_privacy"]');
    if (priv) {
      var self = priv.querySelector('option[value="SELF_ONLY"]');
      if (self) {
        self.disabled = !!isBranded;
        if (isBranded && priv.value === "SELF_ONLY") priv.value = "";
      }
    }
    var form = fs.closest("form");
    var btn = form && form.querySelector('button[type="submit"]');
    if (btn && !btn.dataset.ttLocked) btn.disabled = !!(on && !(organic && organic.checked) && !isBranded);
  }
  document.addEventListener("change", function (e) {
    var fs = e.target.closest("[data-tt]");
    if (fs) sync(fs);
  });
  function init(root) { (root || document).querySelectorAll("[data-tt]").forEach(sync); }
  document.addEventListener("DOMContentLoaded", function () { init(); });
  document.addEventListener("htmx:afterSwap", function (e) { init(e.target); });
})();
