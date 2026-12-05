/* uGard — логика панели (без DOM). Работает в CEP (Node включён) и в Node для тестов. */
(function () {
  "use strict";

  var TICKS = 254016000000;

  // Оценка без запуска: сколько кадров получится и сколько из них настоящих
  function estimate(clip, info, frameTicks, target) {
    var seqFps = TICKS / Number(frameTicks);
    var native = info ? info.fps[0] / info.fps[1] : seqFps;
    var fpsI = clip.interpFps > 0 && Math.abs(clip.interpFps - native) / native > 0.0005 ? clip.interpFps : native;
    var span = (Number(clip.outT) - Number(clip.inT)) / TICKS;
    var speed = target || clip.speed || 1;
    var count = target ? Math.round(span / speed * seqFps)
                       : Math.round((Number(clip.end) - Number(clip.start)) / Number(frameTicks));
    count = Math.max(1, count);
    var step = speed * fpsI / seqFps, x0 = Number(clip.inT) / TICKS * fpsI;
    var n = Math.min(count, 400), real = 0;
    for (var j = 0; j < n; j++) {
      var x = x0 + j * step;
      if (Math.abs(x - Math.round(x)) < 1e-4) real++;
    }
    var realShare = real / n;
    return {
      count: count, step: step, speed: speed, seqFps: seqFps, srcFps: fpsI,
      seconds: count / seqFps, realShare: realShare, aiShare: 1 - realShare,
      slower: 1 / step,                         // во сколько раз растягивается движение
      noWork: realShare > 0.999 && Math.abs(speed - (clip.speed || 1)) < 1e-6
    };
  }

  function fmtTime(s) {
    if (s == null || !isFinite(s)) return "—";
    s = Math.max(0, Math.round(s));
    var m = Math.floor(s / 60), r = s % 60;
    return m >= 60 ? Math.floor(m / 60) + " ч " + (m % 60) + " мин" : m + ":" + (r < 10 ? "0" : "") + r;
  }

  function pct(speed) {
    var v = Math.round(speed * 1000) / 10;
    return (v % 1 ? v.toFixed(1).replace(".", ",") : String(v)) + "%";
  }

  function makeCore(deps) {
    // deps: { evalES(code)->Promise<string>, req, extDir, log(msg), storage, platform? }
    var cp = deps.req("child_process"), fs = deps.req("fs"), path = deps.req("path"), os = deps.req("os");
    var platform = deps.platform || os.platform();
    var cfg = { toolDir: "", python: platform === "win32" ? "python" : "python3" };
    try {
      var c = JSON.parse(fs.readFileSync(path.join(deps.extDir, "config.json"), "utf8"));
      for (var k in c) cfg[k] = c[k];
    } catch (e) { /* нет config.json — программа не установлена */ }

    function es(code) {
      return deps.evalES(code).then(function (r) {
        var j;
        try { j = JSON.parse(r); } catch (e) { throw new Error("Ответ Premiere: " + r); }
        if (!j.ok) throw new Error(j.error || "Ошибка Premiere");
        return j;
      });
    }
    function cli() { return path.join(cfg.toolDir, "ugard_cli.py"); }
    function installed() { return !!cfg.toolDir && fs.existsSync(cli()); }
    function checkTool() {
      if (!installed()) throw new Error("Не найдена программа uGard. Запустите установщик uGard и перезапустите Premiere.");
    }
    function env() {
      var e = {};
      for (var k in process.env) e[k] = process.env[k];
      e.PYTHONIOENCODING = "utf-8"; e.PYTHONUTF8 = "1";
      return e;
    }

    // Короткий вызов: вернуть stdout
    function py(args) {
      checkTool();
      return new Promise(function (resolve, reject) {
        var p, out = "", err = "";
        try { p = cp.spawn(cfg.python, [cli()].concat(args), { cwd: cfg.toolDir, env: env(), windowsHide: true }); }
        catch (e) { return reject(new Error("Не удалось запустить Python: " + e.message)); }
        p.stdout.on("data", function (d) { out += d.toString("utf8"); });
        p.stderr.on("data", function (d) { err += d.toString("utf8"); });
        p.on("error", function (e) { reject(new Error("Python не запустился (" + cfg.python + "): " + e.message)); });
        p.on("close", function () {
          var m = /@@ERROR (.*)/.exec(out);
          if (m) return reject(new Error(m[1]));
          var i = out.indexOf("{");
          if (i < 0) return reject(new Error(err.trim().split(/\r?\n/).slice(-2).join(" ") || "Нет ответа от Python"));
          try { resolve(JSON.parse(out.slice(i))); } catch (e) { reject(new Error("Непонятный ответ: " + out.slice(0, 200))); }
        });
      });
    }

    var probeCache = {};
    function probe(file) {
      if (probeCache[file]) return Promise.resolve(probeCache[file]);
      return py(["--probe", file]).then(function (j) { probeCache[file] = j; return j; });
    }
    function gpus() {
      try {
        var c = JSON.parse(deps.storage.getItem("ugard_gpus") || "null");
        if (c && c.t && Date.now() - c.t < 7 * 86400000) return Promise.resolve(c.v);
      } catch (e) {}
      return py(["--gpus"]).then(function (v) {
        try { deps.storage.setItem("ugard_gpus", JSON.stringify({ t: Date.now(), v: v })); } catch (e) {}
        return v;
      });
    }

    function selection() { return es("rt_selection()"); }

    // ----------------------------------------------------------- папка и имена файлов
    function outDir(project, custom) {
      var dirs = [];
      if (custom) dirs.push(custom);
      if (project) dirs.push(path.join(path.dirname(project), "uGard"));
      dirs.push(path.join(os.homedir(), "Documents", "uGard"), path.join(os.tmpdir(), "uGard"));
      for (var i = 0; i < dirs.length; i++) {
        try { fs.mkdirSync(dirs[i], { recursive: true }); fs.accessSync(dirs[i], fs.constants.W_OK); return dirs[i]; } catch (e) {}
      }
      throw new Error("Нет папки, куда можно записать результат");
    }
    function safe(s) {
      return String(s).replace(/\.[a-z0-9]{2,4}$/i, "").replace(/[\\\/:*?"<>|#%&{}$!'@+`=]+/g, "_").replace(/\s+/g, " ").trim().slice(0, 50) || "clip";
    }
    function outName(dir, clip, speed) {
      var base = safe(clip.name) + " - uGard " + pct(speed).replace(",", ".").replace("%", "pct");
      var p = path.join(dir, base + ".mov"), n = 2;
      while (fs.existsSync(p) || fs.existsSync(p + ".part.mov")) p = path.join(dir, base + " " + (n++) + ".mov");
      return p;
    }

    // ----------------------------------------------------------- рендер
    var running = null;

    function render(clip, seq, project, opts, onProgress) {
      checkTool();
      var speed = opts.target || clip.speed || 1;
      var dir = outDir(project, opts.outDir);
      var out = outName(dir, clip, speed);
      var job = {
        src: clip.media, out: out,
        in_ticks: clip.inT, out_ticks: clip.outT, seq_frame_ticks: seq.frameTicks,
        timeline_ticks: String(Number(clip.end) - Number(clip.start)),
        clip_speed: clip.speed || 1, target_speed: opts.target || null, reversed: !!clip.reversed,
        interp_fps: clip.interpFps || 0,
        quality: opts.quality || "balance", codec: opts.codec || "prores_hq",
        scene_protect: opts.scene !== false, dedupe: opts.dedupe !== false, fast_motion: !!opts.fastMotion,
        gpu: opts.gpu == null || opts.gpu === "auto" ? "auto" : Number(opts.gpu),
        cancel_file: out + ".cancel"
      };
      var jobPath = out + ".job.json";
      fs.writeFileSync(jobPath, JSON.stringify(job), "utf8");
      return new Promise(function (resolve, reject) {
        var p, buf = "", result = null, error = null, errTxt = "";
        try { p = cp.spawn(cfg.python, [cli(), "--render", jobPath], { cwd: cfg.toolDir, env: env(), windowsHide: true }); }
        catch (e) { return reject(new Error("Не удалось запустить Python: " + e.message)); }
        running = { proc: p, cancelFile: job.cancel_file, cancelled: false };
        p.stdout.on("data", function (d) {
          buf += d.toString("utf8");
          var lines = buf.split(/\r?\n/); buf = lines.pop();
          lines.forEach(function (l) {
            if (l.indexOf("@@P ") === 0) { try { onProgress && onProgress(JSON.parse(l.slice(4))); } catch (e) {} }
            else if (l.indexOf("@@LOG ") === 0) deps.log(l.slice(6));
            else if (l.indexOf("@@RESULT ") === 0) result = JSON.parse(l.slice(9));
            else if (l.indexOf("@@ERROR ") === 0) error = l.slice(8);
          });
        });
        p.stderr.on("data", function (d) { errTxt += d.toString("utf8"); if (errTxt.length > 20000) errTxt = errTxt.slice(-8000); });
        p.on("error", function (e) { reject(new Error("Python не запустился: " + e.message)); });
        p.on("close", function (code) {
          var was = running; running = null;
          [jobPath, job.cancel_file].forEach(function (f) { try { fs.unlinkSync(f); } catch (e) {} });
          if (was && was.cancelled) return reject(new Error("Отменено"));
          if (error) return reject(new Error(error));
          if (!result) {
            var tail = errTxt.split(/\r?\n/).filter(function (l) { return l && !/^\[\d+ /.test(l); }).slice(-3).join("\n");
            return reject(new Error(tail || ("Python завершился с кодом " + code)));
          }
          resolve(result);
        });
      });
    }

    function cancel() {
      if (!running) return;
      running.cancelled = true;
      try { fs.writeFileSync(running.cancelFile, "1"); } catch (e) {}
      var r = running;
      setTimeout(function () { if (running === r) try { r.proc.kill(); } catch (e) {} }, 6000);
    }

    function place(clip, seq, result, opts) {
      var dur = String(result.frames * Number(seq.frameTicks));
      var label = safe(clip.name) + " · uGard " + pct(result.speed);
      var args = [clip.track, clip.start, dur, clip.nodeId, result.out, opts.disable ? "1" : "0",
                  opts.copyFx === false ? "0" : "1", label].join("|");
      return es("rt_place(" + JSON.stringify(args) + ")");
    }

    function reveal(file) {
      if (platform === "win32") cp.spawn("explorer", ["/select,", file], { detached: true, stdio: "ignore" }).unref();
      else cp.spawn("open", ["-R", file], { detached: true, stdio: "ignore" }).unref();
    }
    function openDir(dir) {
      cp.spawn(platform === "win32" ? "explorer" : "open", [dir], { detached: true, stdio: "ignore" }).unref();
    }

    return { cfg: cfg, installed: installed, selection: selection, probe: probe, gpus: gpus, render: render,
             cancel: cancel, place: place, outDir: outDir, reveal: reveal, openDir: openDir,
             isRunning: function () { return !!running; } };
  }

  var api = { makeCore: makeCore, estimate: estimate, fmtTime: fmtTime, pct: pct, TICKS: TICKS };
  if (typeof window !== "undefined") window.uGardCore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
