/* Art section: uploads one file at a time, and the small helpers of the editor. */
(function () {
  "use strict";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function announce(text) {
    document.dispatchEvent(new CustomEvent("announce", { detail: text }));
  }

  // --- upload ---------------------------------------------------------------------------
  var uploading = false;

  /* Resolves with {status, data}; status 0 means that the connection failed. */
  function post(url, fields, onProgress) {
    return new Promise(function (resolve) {
      var xhr = new XMLHttpRequest();
      var body = new FormData();
      Object.keys(fields).forEach(function (name) { body.append(name, fields[name]); });
      xhr.open("POST", url);
      xhr.setRequestHeader("HX-Request", "true"); // a locked panel answers 401, not a redirect
      if (onProgress) xhr.upload.addEventListener("progress", onProgress);
      xhr.addEventListener("loadend", function () {
        var data = {};
        try { data = JSON.parse(xhr.responseText); } catch (err) { /* an error page */ }
        resolve({ status: xhr.status, data: data });
      });
      xhr.send(body);
    });
  }

  function makeRow(file, list, retry) {
    var node = el("li");
    var bar = el("div", "progress");
    var result = el("p", "up-result", "En espera");
    bar.setAttribute("aria-hidden", "true");
    bar.append(el("span"));
    node.append(el("p", "", file.name), bar, result);
    list.append(node);
    var row = { file: file, state: "waiting" };
    row.show = function (state, text) {
      row.state = state;
      node.className = state === "waiting" ? "" : "up-" + state;
      bar.hidden = state !== "waiting";
      result.textContent = text;
    };
    row.progress = function (e) {
      if (!e.lengthComputable) return;
      var part = Math.round(100 * e.loaded / e.total);
      bar.firstChild.style.width = part + "%";
      result.textContent = part < 100 ? "Subiendo, " + part + " %" : "Revisando…";
    };
    row.failed = function (status, message) {
      row.show("bad", message);
      if (status === 401) {
        var link = el("a", "", "Desbloquear con PIN");
        link.href = "/unlock";
        link.target = "_blank";
        link.rel = "noopener";
        result.append(" ", link);
      }
      if (status === 422) return; // the same file would be refused again
      var again = el("button", "btn", "Reintentar");
      again.type = "button";
      again.setAttribute("aria-describedby", result.id = "up-" + list.children.length);
      again.addEventListener("click", function () {
        again.remove();
        row.show("waiting", "En espera");
        retry();
      });
      node.append(again);
    };
    return row;
  }

  function startUpload(form) {
    var list = form.querySelector("[data-up-list]");
    var note = form.elements.note ? form.elements.note.value : "";
    var batch = form.dataset.batch || "";
    var shouldPropose = !batch || form.hasAttribute("data-propose");
    var rows = Array.from(form.elements.files.files).map(function (file) {
      return makeRow(file, list, work);
    });
    list.hidden = false;
    form.querySelectorAll("input, button[type=submit]").forEach(function (f) { f.disabled = true; });

    async function sendOne(row) {
      var answer;
      if (!batch) {
        answer = await post(form.dataset.create, { note: note });
        if (answer.status === 201) batch = answer.data.url;
      }
      if (batch) answer = await post(batch + "/assets", { file: row.file }, row.progress);
      if (answer.status === 201) row.show("done", "Listo");
      else if (answer.status === 422) row.failed(422, answer.data.error || "No sirve aquí");
      else if (answer.status === 401) row.failed(401, "Este dispositivo está bloqueado.");
      else row.failed(answer.status, "No se pudo subir");
    }

    async function work() {
      if (uploading) return; // the loop that is running will reach it
      uploading = true;
      var next;
      while ((next = rows.find(function (r) { return r.state === "waiting"; }))) await sendOne(next);
      uploading = false;
      var bad = rows.filter(function (r) { return r.state === "bad"; }).length;
      if (!bad) {
        if (shouldPropose) await post(batch + "/proposals", { hint: "" });
        window.location.href = batch;
        return;
      }
      announce(bad === 1 ? "Un archivo no se subió" : bad + " archivos no se subieron");
      if (bad < rows.length && !form.querySelector("[data-up-open]")) {
        var open = el("a", "btn btn-primary", "Ver el lote");
        open.href = batch;
        open.dataset.upOpen = "";
        form.append(open);
      }
    }
    work();
  }

  document.addEventListener("submit", function (e) {
    if (e.target.id !== "art-upload") return;
    e.preventDefault();
    startUpload(e.target);
  });

  window.addEventListener("beforeunload", function (e) {
    if (uploading) e.preventDefault();
  });

  // --- editor ---------------------------------------------------------------------------
  function say(form, text) {
    form.querySelector("[data-saved]").textContent = text;
  }

  document.addEventListener("input", function (e) {
    var form = e.target.closest("[data-saves]");
    if (!form) return;
    form.dataset.dirty = "";
    say(form, form.querySelector("button[type=submit]") ? "Sin guardar" : "Guardando…");
  });

  document.addEventListener("htmx:afterRequest", function (e) {
    var form = e.detail.elt;
    if (!form.matches("[data-saves]")) return;
    if (e.detail.successful) delete form.dataset.dirty;
    say(form, e.detail.successful ? "Guardado" : "No se pudo guardar");
  });

  /* «Aprobar» does not leave behind a sound or a cut that he chose and did not save, and
     another version of the edit does not replace the cuts that he is changing. */
  document.addEventListener("htmx:confirm", function (e) {
    var approving = e.detail.elt.matches("[data-approve]");
    if (!approving && !e.detail.elt.matches("#art-cuts [hx-post]:not([data-edit-form])")) return;
    var where = approving ? "[data-saves][data-dirty]" : "[data-edit-form][data-dirty]";
    var button = document.querySelector(where + " button[type=submit]");
    if (!button) return;
    e.preventDefault();
    var text = approving
      ? "Falta guardar este cambio antes de aprobar"
      : "Aplica o deshaz tus cambios antes de pedir otra versión";
    say(button.form, text);
    announce(text);
    (button.disabled ? button.form.querySelector("[data-undo]") || button : button).focus();
  });

  document.addEventListener("click", function (e) {
    if (!e.target.closest("[data-cover]")) return;
    var form = document.getElementById("art-video");
    form.elements.cover.value = document.querySelector("#art-state video").currentTime.toFixed(2);
    form.requestSubmit();
  });

  // --- edited reel cuts -----------------------------------------------------------------
  var MIN_CUT = 0.6;
  var MIN_EDIT = 8;
  var MAX_EDIT = 60;
  var EPS = 1e-4;

  function cleanNum(n) {
    return String(Math.round(n * 1000) / 1000);
  }

  function fmtSec(n) {
    var r = Math.round(n * 10) / 10;
    return (r === Math.trunc(r) ? String(r) : r.toFixed(1)) + " s";
  }

  function cutsSnapshot(list) {
    return Array.from(list.querySelectorAll("[data-cut]")).map(function (row) {
      return row.querySelector('input[name="cut"]').value + ":" +
        row.querySelector('input[name="seconds"]').value;
    }).join(",");
  }

  function makeCutButton(act, glyph, label) {
    var btn = el("button", "btn art-cut-btn");
    btn.type = "button";
    btn.dataset.act = act;
    btn.setAttribute("aria-label", label);
    var span = el("span", "", glyph);
    span.setAttribute("aria-hidden", "true");
    btn.append(span);
    return btn;
  }

  function syncRow(row, index, count, step) {
    var num = index + 1;
    var sec = parseFloat(row.querySelector('input[name="seconds"]').value);
    var maxSec = parseFloat(row.dataset.max || "8");
    var actions = row.querySelector(".art-cut-actions");
    var shorter = actions.querySelector('[data-act="shorter"]');
    var longer = actions.querySelector('[data-act="longer"]');
    var remove = actions.querySelector('[data-act="remove"]');
    var up = actions.querySelector('[data-act="up"]');
    var down = actions.querySelector('[data-act="down"]');

    shorter.setAttribute("aria-label", "Acortar el tramo " + num);
    shorter.disabled = sec - step < MIN_CUT - EPS;
    longer.setAttribute("aria-label", "Alargar el tramo " + num);
    longer.disabled = sec + step > maxSec + EPS;
    remove.setAttribute("aria-label", "Quitar el tramo " + num);

    if (index === 0) {
      if (up) up.remove();
    } else {
      if (!up) {
        up = makeCutButton("up", "↑", "Subir el tramo " + num);
        actions.insertBefore(up, down || remove);
      } else {
        up.setAttribute("aria-label", "Subir el tramo " + num);
      }
    }
    if (index === count - 1) {
      if (down) down.remove();
    } else {
      if (!down) {
        down = makeCutButton("down", "↓", "Bajar el tramo " + num);
        actions.insertBefore(down, remove);
      } else {
        down.setAttribute("aria-label", "Bajar el tramo " + num);
      }
    }
  }

  function syncCutsForm(form, forceDirty) {
    var section = form.closest("#art-cuts");
    var list = form.querySelector("[data-edit-list]");
    var step = parseFloat(form.dataset.step || "0.5");
    var rows = Array.from(list.querySelectorAll("[data-cut]"));
    var sum = 0;
    var hasVideo = false;
    rows.forEach(function (row, idx) {
      sum += parseFloat(row.querySelector('input[name="seconds"]').value);
      if (row.dataset.kind === "video") hasVideo = true;
      syncRow(row, idx, rows.length, step);
    });
    var totalEl = section && section.querySelector("[data-total]");
    if (totalEl) totalEl.textContent = fmtSec(sum);

    var rounded = Math.round(sum * 100) / 100;
    var error = "";
    if (rounded < MIN_EDIT || rounded > MAX_EDIT) {
      error = "Un reel editado dura entre 8 y 60 segundos";
    } else if (!hasVideo) {
      error = "Un reel editado necesita al menos un video";
    }
    var errEl = form.querySelector("[data-edit-error]");
    if (errEl) {
      errEl.textContent = error;
      errEl.hidden = !error;
    }

    var dirty = forceDirty !== undefined
      ? forceDirty
      : (form._initialSnap !== undefined && cutsSnapshot(list) !== form._initialSnap);
    if (dirty) {
      form.dataset.dirty = "";
      say(form, "Sin guardar");
    } else {
      delete form.dataset.dirty;
      say(form, "");
    }
    var undo = form.querySelector("[data-undo]");
    if (undo) undo.hidden = !dirty;
    var apply = form.querySelector('button[type="submit"]');
    if (apply) apply.disabled = !dirty || !!error;
    return sum;
  }

  function focusRow(row, act) {
    var fallback = { up: "down", down: "up", shorter: "longer", longer: "shorter" }[act];
    var target = row.querySelector('[data-act="' + act + '"]:not([disabled])') ||
      (fallback && row.querySelector('[data-act="' + fallback + '"]:not([disabled])')) ||
      row.querySelector("button:not([disabled])");
    if (target) target.focus();
  }

  document.addEventListener("click", function (e) {
    var undo = e.target.closest("[data-undo]");
    if (undo) {
      var undoForm = undo.closest("[data-edit-form]");
      var undoList = undoForm && undoForm.querySelector("[data-edit-list]");
      if (!undoList || undoForm._initialHtml === undefined) return;
      undoList.innerHTML = undoForm._initialHtml;
      syncCutsForm(undoForm, false);
      var firstBtn = undoList.querySelector("button:not([disabled])");
      var head = undoForm.closest("#art-cuts").querySelector("h2[tabindex='-1']");
      (firstBtn || head).focus();
      announce("Cambios deshechos");
      return;
    }

    var btn = e.target.closest("[data-act]");
    if (!btn) return;
    var row = btn.closest("[data-cut]");
    var form = btn.closest("[data-edit-form]");
    var list = form && form.querySelector("[data-edit-list]");
    if (!row || !list) return;
    if (form._initialHtml === undefined) {
      form._initialHtml = list.innerHTML;
      form._initialSnap = cutsSnapshot(list);
    }

    var act = btn.dataset.act;
    var step = parseFloat(form.dataset.step || "0.5");
    if (act === "shorter" || act === "longer") {
      var secInput = row.querySelector('input[name="seconds"]');
      var sec = parseFloat(secInput.value);
      var maxSec = parseFloat(row.dataset.max || "8");
      var next = sec + (act === "longer" ? step : -step);
      if (next < MIN_CUT - EPS || next > maxSec + EPS) return;
      next = Math.max(MIN_CUT, Math.min(maxSec, next));
      secInput.value = cleanNum(next);
      row.querySelector("output").textContent = fmtSec(next);
      var total = syncCutsForm(form);
      var pos = Array.from(list.querySelectorAll("[data-cut]")).indexOf(row) + 1;
      focusRow(row, act);
      announce("Tramo " + pos + ", " + fmtSec(next) + ", " + fmtSec(total) + " en total");
    } else if (act === "up" && row.previousElementSibling) {
      list.insertBefore(row, row.previousElementSibling);
      syncCutsForm(form);
      var upPos = Array.from(list.querySelectorAll("[data-cut]")).indexOf(row) + 1;
      focusRow(row, "up");
      announce("Tramo " + upPos + " de " + list.querySelectorAll("[data-cut]").length);
    } else if (act === "down" && row.nextElementSibling) {
      list.insertBefore(row.nextElementSibling, row);
      syncCutsForm(form);
      var downPos = Array.from(list.querySelectorAll("[data-cut]")).indexOf(row) + 1;
      focusRow(row, "down");
      announce("Tramo " + downPos + " de " + list.querySelectorAll("[data-cut]").length);
    } else if (act === "remove") {
      var neighbor = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      var leftTotal = syncCutsForm(form);
      if (neighbor) {
        focusRow(neighbor, "remove");
      } else {
        var fallbackTarget = form.querySelector("[data-undo]:not([hidden])") ||
          form.closest("#art-cuts").querySelector("h2[tabindex='-1']");
        if (fallbackTarget) fallbackTarget.focus();
      }
      announce("Tramo quitado, " + fmtSec(leftTotal) + " en total");
    }
  });

  var refocusCuts = false;
  var refocusProposals = false;
  document.addEventListener("htmx:beforeSwap", function (e) {
    var swapTarget = e.detail && e.detail.target;
    if (swapTarget && swapTarget.id === "art-proposals" && !e.detail.isError) {
      refocusProposals = !!(document.activeElement && swapTarget.contains(document.activeElement));
    }
    var elt = e.detail && e.detail.elt;
    if (!elt || !elt.closest || e.detail.isError) return;
    var cuts = elt.closest("#art-cuts");
    if (!cuts) return;
    var dirty = cuts.querySelector("[data-saves][data-dirty]");
    if (dirty) delete dirty.dataset.dirty;
  });

  document.addEventListener("htmx:afterSwap", function () {
    if (!refocusProposals) return;
    refocusProposals = false;
    var section = document.getElementById("art-proposals");
    if (!section || section.contains(document.activeElement)) return;
    var target = section.querySelector("h2[tabindex='-1'], summary");
    if (target) target.focus();
  });

  document.addEventListener("art-confirm", function (e) {
    var form = e.target && e.target.closest ? e.target.closest("form") : null;
    var message = typeof e.detail === "string" ? e.detail : (e.detail && e.detail.value);
    if (!form || !message) return;
    var trigger = form.querySelector('button[type="submit"]') || form;
    document.dispatchEvent(new CustomEvent("panel:confirm", {
      detail: {
        message: message,
        danger: true,
        trigger: trigger,
        onConfirm: function () {
          var values = {};
          new FormData(form).forEach(function (val, key) { values[key] = val; });
          values.confirm = "1";
          window.htmx.ajax("POST", form.getAttribute("hx-post"), {
            swap: "none",
            values: values,
          });
        },
      },
    }));
  });

  document.addEventListener("htmx:oobBeforeSwap", function (e) {
    var target = e.detail && e.detail.target;
    if (!target || target.id !== "art-cuts") return;
    if (target.querySelector("[data-saves][data-dirty]")) {
      e.preventDefault();
      e.detail.shouldSwap = false;
      return;
    }
    refocusCuts = !!(document.activeElement && target.contains(document.activeElement));
  });

  document.addEventListener("htmx:oobAfterSwap", function (e) {
    var target = e.detail && e.detail.target;
    if (!target || target.id !== "art-cuts") return;
    if (!refocusCuts) return;
    refocusCuts = false;
    var head = document.querySelector("#art-cuts h2[tabindex='-1']");
    if (head) head.focus();
  });
})();
