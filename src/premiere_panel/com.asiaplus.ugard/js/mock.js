/* uGard — демо-данные для просмотра панели в обычном браузере (в Premiere не используется).
   index.html?state=empty|one|multi|progress|result */
(function () {
  "use strict";
  if (window.__adobe_cep__) return;
  var T = 254016000000;
  var state = (location.search.match(/state=(\w+)/) || [])[1] || "one";
  var clipA = { track: 0, name: "A001_C014_танец_у_фонтана.MP4", media: "/footage/A001_C014.MP4", nodeId: "1",
    start: "0", end: String(T * 4), inT: String(T * 12), outT: String(T * 13), speed: 0.25, reversed: false, interpFps: 0 };
  var clipB = { track: 1, name: "DJI_0042_панорама.MOV", media: "/footage/DJI_0042.MOV", nodeId: "2",
    start: String(T * 6), end: String(T * 8), inT: "0", outT: String(T * 2), speed: 1, reversed: false, interpFps: 0 };
  var infos = {
    "/footage/A001_C014.MP4": { fps: [50, 1], fps_float: 50, width: 3840, height: 2160, bits: 10, vfr: false },
    "/footage/DJI_0042.MOV": { fps: [30000, 1001], fps_float: 29.97, width: 1920, height: 1080, bits: 8, vfr: true }
  };
  function sel() {
    var clips = state === "empty" ? [] : state === "multi" ? [clipA, clipB] : [clipA];
    return { seq: { name: "Репортаж_Навруз_монтаж", frameTicks: String(T / 25) }, project: "/proj/Навруз.prproj", clips: clips, skipped: [] };
  }
  var hooks = {};
  window.uGardMock = {
    attach: function (h) {
      hooks = h;
      if (state === "progress") setTimeout(function () {
        document.querySelector("#prog").classList.remove("hide");
        document.querySelector("#pTtl").textContent = clipA.name;
        hooks.setProg({ done: 132, total: 400, fps: 7.4, eta: 36, real: 33, ai: 99 });
      }, 300);
      if (state === "result") setTimeout(function () { document.querySelector("#go").click(); }, 300);
    },
    core: function (log) {
      return {
        cfg: { toolDir: "/demo", python: "python3" },
        installed: function () { return true; },
        selection: function () { return Promise.resolve(sel()); },
        probe: function (m) { return Promise.resolve(infos[m]); },
        gpus: function () { return Promise.resolve({ gpus: [{ id: 0, name: "NVIDIA GeForce RTX 3060" }, { id: 1, name: "Intel(R) UHD Graphics 770" }], best: 0 }); },
        render: function (clip, seq, project, o, prog) {
          return new Promise(function (res) {
            var n = 0, total = 200;
            var iv = setInterval(function () {
              n += 50; prog({ done: Math.min(n, total), total: total, fps: 8.1, eta: (total - n) / 8, real: n / 4, ai: n * 3 / 4 });
              if (n >= total) { clearInterval(iv); res({ out: "/proj/uGard/clip - uGard 25pct.mov", frames: 200, seconds: 24.6, speed: 0.25, real: 50, ai: 148, cut: 0, dup: 2 }); }
            }, state === "result" ? 30 : 400);
          });
        },
        place: function () { return Promise.resolve({ track: 2, addedTrack: false, animated: 0 }); },
        cancel: function () {}, reveal: function () {}, openDir: function () {},
        outDir: function () { return "/proj/uGard"; }, isRunning: function () { return false; }
      };
    }
  };
})();
