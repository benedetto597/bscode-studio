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

  /* «Aprobar» does not leave behind a sound or a cut that he chose and did not save. */
  document.addEventListener("htmx:confirm", function (e) {
    if (!e.detail.elt.matches("[data-approve]")) return;
    var button = document.querySelector("[data-saves][data-dirty] button[type=submit]");
    if (!button) return;
    e.preventDefault();
    say(button.form, "Falta guardar este cambio antes de aprobar");
    announce("Falta guardar este cambio antes de aprobar");
    button.focus();
  });

  document.addEventListener("click", function (e) {
    if (!e.target.closest("[data-cover]")) return;
    var form = document.getElementById("art-video");
    form.elements.cover.value = document.querySelector("#art-state video").currentTime.toFixed(2);
    form.requestSubmit();
  });
})();
