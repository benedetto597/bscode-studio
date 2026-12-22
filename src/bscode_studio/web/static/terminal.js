/* Terminal art form: show only the fields of the chosen sound option. */
(function () {
  "use strict";
  function sync(box) {
    var value = box.querySelector('select[name="sound"]').value;
    box.querySelectorAll("[data-sound-for]").forEach(function (el) {
      el.hidden = el.dataset.soundFor.split(" ").indexOf(value) === -1;
    });
  }
  document.addEventListener("change", function (e) {
    var box = e.target.closest("[data-sound]");
    if (box && e.target.name === "sound") sync(box);
  });
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-sound]").forEach(sync); // the browser may restore a choice
  });
})();
