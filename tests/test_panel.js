const R = require("../src/premiere_panel/com.asiaplus.ugard/js/core.js");
const T = 254016000000, path = require("path");
const clip = { track: 0, name: "test clip.mov", media: path.resolve(__dirname, "out/src_h264.mov"), nodeId: "1",
  start: "0", end: String(T * 2), inT: String(T * 4 / 25 * 1), outT: String(T * 14 / 25), speed: 0.2, reversed: false, interpFps: 0 };
let placed = null;
const core = R.makeCore({ req: require, extDir: path.join(__dirname, "ext"), log: m => console.log("LOG", m), storage: { getItem() { return null; }, setItem() {} },
  evalES: code => { placed = code; return Promise.resolve('{"ok":true,"track":2,"addedTrack":false,"placed":true,"animated":0}'); } });
(async () => {
  const info = await core.probe(clip.media);
  const e = R.estimate(clip, info, String(T / 25), null);
  console.log("estimate", e.count, e.realShare);
  let last;
  const r = await core.render(clip, { frameTicks: String(T / 25) }, "/home/claude/ugard/tests/out/proj.prproj", { quality: "fast" }, p => last = p);
  console.log("result", r.frames, r.real, r.ai, r.out, "last progress", JSON.stringify(last));
  const pl = await core.place(clip, { frameTicks: String(T / 25) }, r, { disable: true });
  console.log("place call:", placed);
  if (r.frames !== e.count) throw new Error("count mismatch");
  // отмена
  const p2 = core.render(clip, { frameTicks: String(T / 25) }, "/home/claude/ugard/tests/out/proj.prproj", { quality: "fast", target: 0.1 }, () => {});
  setTimeout(() => core.cancel(), 4000);
  try { await p2; console.log("NOT CANCELLED"); } catch (err) { console.log("cancel ->", err.message); }
  const fs = require("fs"); console.log("leftovers:", fs.readdirSync(path.join(__dirname, "out/uGard")));
})().catch(e => { console.error("FAIL", e); process.exit(1); });
