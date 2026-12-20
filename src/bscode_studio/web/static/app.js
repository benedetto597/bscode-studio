// BSCode Studio panel: accessible confirm dialog, tabs, teleprompter, counters, live announcements.
(function () {
  "use strict";

  // --- polite live announcements --------------------------------------------------------
  function announce(msg) {
    if (!msg) return;
    var live = document.getElementById("live");
    if (!live) return;
    live.textContent = "";
    window.setTimeout(function () { live.textContent = msg; }, 20);
  }

  // --- accessible <dialog> confirmation for HTMX requests -------------------------------
  function initConfirmDialog() {
    var dialog = document.getElementById("confirm-dialog");
    if (!dialog) return;
    var msgEl = dialog.querySelector("#confirm-msg");
    var cancelBtn = dialog.querySelector("[data-confirm-cancel]");
    var okBtn = dialog.querySelector("[data-confirm-ok]");
    var pending = null;
    var trigger = null;

    function focusables() {
      return Array.prototype.slice.call(
        dialog.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')
      );
    }

    function openDialog(message, isDanger, el, issueRequest) {
      pending = issueRequest;
      trigger = el;
      msgEl.textContent = message;
      okBtn.classList.toggle("btn-danger", isDanger);
      okBtn.classList.toggle("btn-primary", !isDanger);
      dialog.showModal();
      cancelBtn.focus();
    }

    dialog.addEventListener("keydown", function (e) {
      if (e.key !== "Tab") return;
      var items = focusables();
      if (!items.length) return;
      var first = items[0];
      var last = items[items.length - 1];
      if (e.shiftKey) {
        if (document.activeElement === first || !dialog.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else if (document.activeElement === last || !dialog.contains(document.activeElement)) {
        e.preventDefault();
        first.focus();
      }
    });

    dialog.addEventListener("click", function (e) {
      if (e.target === dialog) dialog.close("cancel");
    });

    cancelBtn.addEventListener("click", function () {
      dialog.close("cancel");
    });

    okBtn.addEventListener("click", function () {
      var issue = pending;
      pending = null;
      dialog.close("confirm");
      if (issue) issue(true);
    });

    dialog.addEventListener("close", function () {
      pending = null;
      var el = trigger;
      trigger = null;
      if (el && document.contains(el)) el.focus();
    });

    document.addEventListener("htmx:confirm", function (e) {
      var elt = e.detail && e.detail.elt;
      var holder = elt && elt.closest ? elt.closest("[data-confirm]") : null;
      if (!holder) return;
      e.preventDefault();
      var isDanger = holder.hasAttribute("data-confirm-danger") || holder.classList.contains("btn-danger");
      openDialog(holder.dataset.confirm, isDanger, elt, e.detail.issueRequest);
    });
  }

  // --- platform tabs: roving tabindex + Arrow/Home/End + hash persistence ---------------
  function getTabs(tablist) {
    return Array.prototype.slice.call(tablist.querySelectorAll('[role="tab"][data-tab]'));
  }

  function selectTab(name, push, focusTab) {
    var tabs = document.querySelectorAll('[role="tab"][data-tab]');
    if (!tabs.length) return;
    var active = null;
    tabs.forEach(function (t) { if (t.dataset.tab === name) active = t; });
    if (!active) active = tabs[0];
    var activeName = active.dataset.tab;
    tabs.forEach(function (t) {
      var on = t.dataset.tab === activeName;
      t.setAttribute("aria-selected", on ? "true" : "false");
      t.tabIndex = on ? 0 : -1;
      var panel = document.getElementById(t.getAttribute("aria-controls"));
      if (panel) panel.hidden = !on;
    });
    if (focusTab) active.focus();
    if (push) history.replaceState(null, "", "#" + activeName);
  }

  document.addEventListener("click", function (e) {
    var tab = e.target.closest('[role="tab"][data-tab]');
    if (tab) selectTab(tab.dataset.tab, true, false);
  });

  document.addEventListener("keydown", function (e) {
    var tab = e.target.closest('[role="tab"][data-tab]');
    if (!tab) return;
    var list = tab.closest('[role="tablist"]');
    if (!list) return;
    var tabs = getTabs(list);
    var idx = tabs.indexOf(tab);
    if (idx < 0) return;
    var next = -1;
    if (e.key === "ArrowRight") next = (idx + 1) % tabs.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabs.length - 1;
    if (next >= 0) {
      e.preventDefault();
      selectTab(tabs[next].dataset.tab, true, true);
    }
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

  // --- teleprompter: 2.5 words/s, tap to pause, S/M/L size persisted in localStorage ----
  var TP_KEY = "tp-size";
  var TP_VALID = { s: "pequeño", m: "mediano", l: "grande" };

  function applyTeleprompterSize(stage, size, save) {
    if (!TP_VALID[size]) size = "m";
    stage.dataset.tpSize = size;
    document.querySelectorAll("button[data-tp-size]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.dataset.tpSize === size ? "true" : "false");
    });
    if (save) {
      try { window.localStorage.setItem(TP_KEY, size); } catch (err) { /* ignore storage quota */ }
      announce("Tamaño del guion: " + TP_VALID[size]);
    }
  }

  function Teleprompter(stage) {
    var box = stage.querySelector(".stage-scroll");
    var hint = document.querySelector("[data-tp-hint]");
    var wps = parseFloat(box.dataset.wps || "2.5");
    var words = Math.max(box.textContent.trim().split(/\s+/).length, 1);
    var playing = false, last = 0, pos = 0;

    var saved = "m";
    try { saved = window.localStorage.getItem(TP_KEY) || "m"; } catch (err) { saved = "m"; }
    applyTeleprompterSize(stage, saved, false);

    document.querySelectorAll("button[data-tp-size]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        applyTeleprompterSize(stage, btn.dataset.tpSize, true);
      });
    });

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
    var done = function () {
      btn.textContent = "Copiado";
      announce("Texto copiado al portapapeles.");
      setTimeout(function () { btn.textContent = "Copiar texto"; }, 2000);
    };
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

  // --- toast & HTMX swap announcements --------------------------------------------------
  var toastTimer = 0;
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-dismiss]")) e.target.closest(".flash").remove();
  });

  document.addEventListener("announce", function (e) {
    var detail = e.detail;
    if (typeof detail === "string") announce(detail);
    else if (detail && detail.value) announce(detail.value);
  });

  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail && e.detail.elt;
    if (!elt || !elt.getAttribute) return;
    var trigger = (elt.getAttribute("hx-trigger") || "").trim();
    if (/^every\b/.test(trigger) && document.querySelector("dialog[open]")) {
      e.preventDefault();
    }
  });

  document.addEventListener("htmx:afterSwap", function (e) {
    var target = e.target;
    if (target.id === "toast") {
      clearTimeout(toastTimer);
      toastTimer = setTimeout(function () { target.innerHTML = ""; }, 7000);
      var toastText = target.querySelector("p");
      if (toastText) announce(toastText.textContent.trim());
    }
    var msg = target.dataset && target.dataset.announce;
    if (!msg && target.querySelector) {
      var carrier = target.querySelector("[data-announce]");
      if (carrier) msg = carrier.dataset.announce;
    }
    if (msg) announce(msg);
    var form = target.querySelector && target.querySelector("form");
    if (form) updateCounters(form);
  });

  document.addEventListener("htmx:sendError", function () {
    var t = document.getElementById("toast");
    var msg = "Sin conexión con el panel. ¿Sigue activo Tailscale?";
    if (t) t.innerHTML = '<div class="flash error" role="alert"><span class="flash-glyph" aria-hidden="true">⚠</span><p>' + msg + '</p></div>';
    announce(msg);
  });

  document.addEventListener("DOMContentLoaded", function () {
    initConfirmDialog();
    selectTab((location.hash || "").slice(1), false, false);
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
