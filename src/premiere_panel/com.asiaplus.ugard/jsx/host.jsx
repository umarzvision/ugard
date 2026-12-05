// uGard — ExtendScript (выполняется внутри Premiere Pro)
// В ExtendScript нет JSON — строки собираем вручную. Время везде в тиках (254016000000 в секунде).

var RT_TICKS = 254016000000;

function rt_q(s) {
    s = String(s);
    return '"' + s.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\r/g, "\\r").replace(/\n/g, "\\n").replace(/\t/g, "\\t") + '"';
}
function rt_err(e) { return '{"ok":false,"error":' + rt_q(e && e.toString ? e.toString() : e) + '}'; }
function rt_num(x) { x = Number(x); return isFinite(x) ? String(x) : "0"; }

function rt_frameTicks(seq) {
    try { return String(seq.getSettings().videoFrameRate.ticks); } catch (e) {}
    try { return String(seq.timebase); } catch (e2) {}
    return "10160640000";
}

function rt_interpFps(pi) {
    try {
        var fi = pi.getFootageInterpretation();
        if (fi && fi.frameRate > 0) return fi.frameRate;
    } catch (e) {}
    return 0;
}

// Подходит ли клип: обычный видеофайл (не секвенция, не мультикам, не картинка, не графика)
function rt_isFootage(ti) {
    var pi = ti.projectItem;
    if (!pi) return "нет исходника";
    try { if (pi.isSequence()) return "это вложенная секвенция"; } catch (e) {}
    try { if (pi.isMulticamClip()) return "это мультикам-клип"; } catch (e) {}
    var mp = "";
    try { mp = pi.getMediaPath(); } catch (e) {}
    if (!mp) return "нет файла (графика или титр)";
    if (/\.(png|jpe?g|tiff?|psd|ai|bmp|gif|webp|heic|exr|dpx)$/i.test(mp)) return "это картинка";
    return "";
}

// Выделенные видеоклипы активной секвенции
function rt_selection() {
    try {
        var seq = app.project.activeSequence;
        if (!seq) return '{"ok":true,"seq":null,"clips":[]}';
        var out = [], skipped = [];
        for (var t = 0; t < seq.videoTracks.numTracks; t++) {
            var clips = seq.videoTracks[t].clips;
            for (var c = 0; c < clips.numItems; c++) {
                var ti = clips[c];
                var sel = false;
                try { sel = ti.isSelected(); } catch (e) {}
                if (!sel) continue;
                var why = rt_isFootage(ti);
                if (why) { skipped.push(rt_q(ti.name + " — " + why)); continue; }
                var pi = ti.projectItem, speed = 1, rev = false, dis = false;
                try { speed = ti.getSpeed(); } catch (e) {}
                try { rev = ti.isSpeedReversed() ? true : false; } catch (e) {}
                try { dis = ti.disabled ? true : false; } catch (e) {}
                out.push('{"track":' + t + ',"name":' + rt_q(ti.name) +
                    ',"media":' + rt_q(pi.getMediaPath()) + ',"nodeId":' + rt_q(pi.nodeId) +
                    ',"start":' + rt_q(ti.start.ticks) + ',"end":' + rt_q(ti.end.ticks) +
                    ',"inT":' + rt_q(ti.inPoint.ticks) + ',"outT":' + rt_q(ti.outPoint.ticks) +
                    ',"speed":' + rt_num(Math.abs(speed)) + ',"reversed":' + (rev || speed < 0 ? "true" : "false") +
                    ',"interpFps":' + rt_num(rt_interpFps(pi)) + ',"disabled":' + (dis ? "true" : "false") + '}');
            }
        }
        return '{"ok":true,"seq":{"name":' + rt_q(seq.name) + ',"id":' + rt_q(seq.sequenceID) +
            ',"frameTicks":' + rt_q(rt_frameTicks(seq)) + ',"tracks":' + seq.videoTracks.numTracks + '},' +
            '"project":' + rt_q(app.project.path || "") + ',"clips":[' + out.join(",") + '],"skipped":[' + skipped.join(",") + ']}';
    } catch (e) { return rt_err(e); }
}

// ---------------------------------------------------------------- укладка результата
function rt_bin(name) {
    var root = app.project.rootItem;
    for (var i = 0; i < root.children.numItems; i++) {
        var it = root.children[i];
        if (it.type === ProjectItemType.BIN && it.name === name) return it;
    }
    return root.createBin(name);
}

function rt_norm(p) { return String(p).replace(/\\/g, "/").toLowerCase(); }

function rt_findItem(bin, path) {
    var want = rt_norm(path);
    for (var i = bin.children.numItems - 1; i >= 0; i--) {
        var it = bin.children[i];
        try { if (it.type === ProjectItemType.CLIP && rt_norm(it.getMediaPath()) === want) return it; } catch (e) {}
    }
    return null;
}

function rt_free(track, a, b) {
    var clips = track.clips;
    for (var c = 0; c < clips.numItems; c++) {
        var s = Number(clips[c].start.ticks), e = Number(clips[c].end.ticks);
        if (s < b && e > a) return false;
    }
    return true;
}

function rt_findClip(seq, trackIdx, startTicks, nodeId) {
    if (trackIdx >= seq.videoTracks.numTracks) return null;
    var clips = seq.videoTracks[trackIdx].clips, best = null, bd = 1e30;
    for (var c = 0; c < clips.numItems; c++) {
        var ti = clips[c], d = Math.abs(Number(ti.start.ticks) - Number(startTicks));
        var same = true;
        try { if (nodeId) same = ti.projectItem && ti.projectItem.nodeId === nodeId; } catch (e) {}
        if (same && d < bd) { bd = d; best = ti; }
    }
    return bd < RT_TICKS / 120 ? best : null;
}

function rt_comp(ti, match) {
    try {
        for (var i = 0; i < ti.components.numItems; i++)
            if (ti.components[i].matchName === match) return ti.components[i];
    } catch (e) {}
    return null;
}

// Копируем «Движение» и «Непрозрачность». Возвращает число анимированных параметров (их не переносим).
function rt_copyFx(src, dst) {
    var animated = 0, names = ["AE.ADBE Motion", "AE.ADBE Opacity"];
    for (var n = 0; n < names.length; n++) {
        var a = rt_comp(src, names[n]), b = rt_comp(dst, names[n]);
        if (!a || !b) continue;
        for (var p = 0; p < a.properties.numItems && p < b.properties.numItems; p++) {
            var pa = a.properties[p], pb = b.properties[p];
            try {
                if (pa.isTimeVarying()) { animated++; continue; }
                pb.setValue(pa.getValue(), true);
            } catch (e) {}
        }
    }
    return animated;
}

// args: "track|startTicks|durTicks|nodeId|path|disable(1/0)|copyFx(1/0)|label"
function rt_place(args) {
    try {
        var a = String(args).split("|");
        var trackIdx = parseInt(a[0], 10), start = a[1], dur = Number(a[2]), nodeId = a[3], path = a[4];
        var disable = a[5] === "1", copyFx = a[6] === "1", label = a.slice(7).join("|");
        var seq = app.project.activeSequence;
        if (!seq) return '{"ok":false,"error":"Нет активной секвенции"}';
        var orig = rt_findClip(seq, trackIdx, start, nodeId);

        var bin = rt_bin("uGard");
        if (!app.project.importFiles([path], true, bin, false)) return '{"ok":false,"error":"Premiere не смог импортировать файл"}';
        var item = rt_findItem(bin, path);
        if (!item) return '{"ok":false,"error":"Импортированный файл не найден в корзине uGard"}';
        try { item.setColorLabel(2); } catch (e) {}

        // свободная дорожка над оригиналом
        var a0 = Number(start), b0 = a0 + dur, target = -1;
        for (var t = trackIdx + 1; t < seq.videoTracks.numTracks; t++)
            if (rt_free(seq.videoTracks[t], a0, b0)) { target = t; break; }
        var added = false;
        if (target < 0) {
            app.enableQE();
            var n = seq.videoTracks.numTracks;
            qe.project.getActiveSequence().addTracks(1, n, 0);
            seq = app.project.activeSequence;
            if (seq.videoTracks.numTracks <= n) return '{"ok":false,"error":"Не удалось добавить видеодорожку"}';
            target = n; added = true;
        }
        var tr = seq.videoTracks[target], tm = new Time();
        tm.ticks = String(start);
        try { tr.overwriteClip(item, tm); } catch (e1) { tr.overwriteClip(item, a0 / RT_TICKS); }

        var placed = rt_findClip(seq, target, start, item.nodeId), animated = 0;
        if (placed) {
            try { if (label) placed.name = label; } catch (e) {}
            if (copyFx && orig) animated = rt_copyFx(orig, placed);
        }
        if (disable && orig) { try { orig.disabled = true; } catch (e) {} }
        return '{"ok":true,"track":' + (target + 1) + ',"addedTrack":' + (added ? "true" : "false") +
            ',"placed":' + (placed ? "true" : "false") + ',"animated":' + animated + '}';
    } catch (e) { return rt_err(e); }
}
