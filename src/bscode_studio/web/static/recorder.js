// Voice take: MediaRecorder (webm/opus) over HTTPS, file input otherwise; upload with progress.
(function () {
  "use strict";
  var MAX_BYTES = 50 * 1024 * 1024, MAX_SECONDS = 180, MIN_SECONDS = 5;

  function textOf(html) {
    var doc = new DOMParser().parseFromString(html, "text/html");
    return (doc.body.textContent || "").replace(/\s+/g, " ").replace("×", "").trim();
  }
  function clock(s) { s = Math.floor(s); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); }

  function Recorder(root) {
    var $ = function (sel) { return root.querySelector(sel); };
    var live = $("[data-rec-live]"), review = $("[data-rec-review]"), fileBox = $("[data-rec-file]");
    var startBtn = $("[data-rec-start]"), label = $("[data-rec-label]"), time = $("[data-rec-time]");
    var audio = $("[data-rec-audio]"), msg = $("[data-rec-msg]"), progress = $("[data-rec-progress]");
    var input = $("[data-rec-input]"), fileHint = $("[data-rec-filehint]");
    var url = root.dataset.upload;
    var uploadBtn = $("[data-rec-upload]");
    var rec = null, stream = null, chunks = [], take = null, seconds = 0, tick = 0, started = 0;

    var canRecord = window.isSecureContext && navigator.mediaDevices &&
      navigator.mediaDevices.getUserMedia && window.MediaRecorder;
    if (canRecord) {
      live.hidden = false;
      fileHint.textContent = "¿Ya tienes la toma grabada? Súbela (5 a 180 s, máximo 50 MB).";
    } else {
      fileHint.textContent = "La grabación directa necesita HTTPS (tailscale serve). Graba con la app de grabadora y súbela aquí.";
    }

    // One upload at a time: a double tap must not send the take twice.
    function busy(on) { uploadBtn.disabled = on; input.disabled = on; root.classList.toggle("uploading", on); }

    function say(text, bad) { msg.textContent = text; msg.classList.toggle("bad", !!bad); }

    function mime() {
      var options = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];
      for (var i = 0; i < options.length; i++) if (MediaRecorder.isTypeSupported(options[i])) return options[i];
      return "";
    }

    function stopTracks() { if (stream) stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; }

    function start() {
      say("");
      navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, autoGainControl: false } })
        .then(function (s) {
          stream = s; chunks = [];
          var type = mime();
          rec = type ? new MediaRecorder(s, { mimeType: type }) : new MediaRecorder(s);
          rec.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
          rec.onstop = finish;
          rec.start(1000);
          started = Date.now();
          root.classList.add("recording");
          label.textContent = "Detener";
          tick = setInterval(function () {
            seconds = (Date.now() - started) / 1000;
            time.textContent = clock(seconds);
            if (seconds >= MAX_SECONDS) stop();
          }, 250);
          document.dispatchEvent(new CustomEvent("tp:start"));
        })
        .catch(function (err) {
          say("No hay acceso al micrófono (" + err.name + "). Revisa el permiso del navegador o sube un archivo.", true);
        });
    }

    function stop() {
      clearInterval(tick);
      if (rec && rec.state !== "inactive") rec.stop();
      document.dispatchEvent(new CustomEvent("tp:pause"));
    }

    function finish() {
      stopTracks();
      root.classList.remove("recording");
      label.textContent = "Grabar";
      var type = (rec && rec.mimeType) || "audio/webm";
      take = new Blob(chunks, { type: type });
      audio.src = URL.createObjectURL(take);
      live.hidden = true; review.hidden = false;
      if (seconds < MIN_SECONDS) say("La toma dura " + clock(seconds) + ": el mínimo son 5 s.", true);
      else say("Escúchala y súbela si te gusta.");
    }

    function upload(blob, name) {
      if (!blob || !blob.size) { say("La grabación está vacía.", true); return; }
      if (blob.size > MAX_BYTES) { say("El archivo pasa de 50 MB.", true); return; }
      var fd = new FormData();
      fd.append("file", blob, name);
      var xhr = new XMLHttpRequest();
      busy(true);
      xhr.open("POST", url);
      xhr.setRequestHeader("HX-Request", "true");
      progress.hidden = false;
      var bar = progress.querySelector("span");
      bar.style.width = "0%";
      xhr.upload.onprogress = function (e) {
        if (e.lengthComputable) bar.style.width = Math.round(e.loaded / e.total * 100) + "%";
        say("Subiendo… " + (e.lengthComputable ? Math.round(e.loaded / e.total * 100) + " %" : ""));
      };
      xhr.onload = function () {
        progress.hidden = true;
        busy(false);
        if (xhr.status === 202) {
          input.value = "";
          review.hidden = true; fileBox.hidden = true;
          say("Toma recibida.");
          var slot = document.getElementById("voice-job");
          slot.innerHTML = xhr.responseText; // server-rendered job partial (same origin)
          if (window.htmx) window.htmx.process(slot);
        } else {
          say(textOf(xhr.responseText) || ("Error " + xhr.status), true);
        }
      };
      xhr.onerror = function () { progress.hidden = true; busy(false); say("Se cortó la conexión al subir. Inténtalo de nuevo.", true); };
      xhr.send(fd);
    }

    startBtn.addEventListener("click", function () { rec && rec.state === "recording" ? stop() : start(); });
    $("[data-rec-again]").addEventListener("click", function () {
      review.hidden = true; live.hidden = !canRecord; take = null; time.textContent = "0:00"; say("");
    });
    uploadBtn.addEventListener("click", function () {
      if (uploadBtn.disabled) return;
      var ext = take && take.type.indexOf("mp4") >= 0 ? "m4a" : "webm";
      upload(take, "take." + ext);
    });
    input.addEventListener("change", function () {
      if (input.files && input.files[0]) upload(input.files[0], input.files[0].name || "take.m4a");
    });
  }

  // A finished job reloads the page, which would lose the take: the job keeps asking every
  // 2 s, so the reload waits until the take is sent or discarded.
  document.addEventListener("htmx:beforeOnLoad", function (e) {
    var unsent = "[data-recorder].recording, [data-recorder].uploading, [data-rec-review]:not([hidden])";
    if (e.detail.xhr.getResponseHeader("HX-Refresh") && document.querySelector(unsent)) e.preventDefault();
  });

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-recorder]").forEach(function (r) { new Recorder(r); });
  });
})();
