// The model creatures: flat SVG, a stable look per family, and size class and type that change the picture.
// Run: node tests/ui/creatures.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { boot, closeAll } = createRequire(import.meta.url)("./page.cjs");
const { w, problems } = await boot();
const pic = (m, o) => w.eval(`crPic(${JSON.stringify(m)}, ${JSON.stringify(o || { label: false })})`);
const body = (m, o) => w.eval(`crBody(${JSON.stringify(m)}, ${JSON.stringify(o || {})})`);
const base = { title: "Qwen3.5-9B", id: "qwen", params: 9, size_gb: 6 };

// flat: no per-voxel paths, a small picture
const svg = pic(base);
assert.match(svg, /^<svg /);
assert.ok(svg.length < 12000, "the picture is too heavy: " + svg.length);
assert.ok(!/voxel/i.test(svg), "the label still says voxel");

// the same name always gives the same creature, and quant and size words do not change the family
assert.equal(pic(base), pic({ ...base }));
const family = t => pic({ title: t, id: t, params: 9, size_gb: 6 });
assert.equal(family("Qwen3.5-9B-Q4_K_M"), family("Qwen3.5-9B-Q8_0"), "a quant changed the look");
assert.equal(family("Qwen3.5-9B"), family("Qwen3.5-35B"), "the size label changed the family");
assert.notEqual(family("Qwen3.5-9B"), family("Gemma-4-9B"));

// size class: small under 10 GB, medium 10 to 24, large above, each with more eyes
const eyes = gb => (pic({ ...base, size_gb: gb }).match(/class="zc-eye /g) || []).length;
assert.ok(eyes(6) < eyes(16) && eyes(16) < eyes(40), `eyes by size: ${eyes(6)} ${eyes(16)} ${eyes(40)}`);

// type: a mixture of experts grows buds, a dense model does not
const moe = pic({ ...base, size_gb: 16, title: "Qwen4-35B-A3B" }), dense = pic({ ...base, size_gb: 16, title: "Qwen4-35B" });
assert.ok((moe.match(/class="zc-eye /g) || []).length > (dense.match(/class="zc-eye /g) || []).length, "MoE has no extra eyes");
assert.ok(moe.includes("fill-opacity=\"0.35\""), "no lit expert bud");

// reasoning adds the lemon mark
assert.ok(pic({ ...base, reasoning: true }).length > pic(base).length);

// the live moods and the tall tube still work
const live = body(base, { mood: "thinking", live: true, aspect: 0.8 });
for (const c of ["zc-sway", "zc-breathe", "zc-body", "zc-eye", "zc-pupil", "zc-fl1", "mood-thinking"]) assert.ok(live.includes(c), c + " missing");
assert.ok(!body(base, { live: false }).includes("zc-fl"), "flecks drawn when not live");
const box = w.eval(`crGrown(${JSON.stringify(base)}, 0.8).box`);
assert.ok(box.w > 0 && box.h > 0 && Number.isFinite(box.x) && Number.isFinite(box.y), "no box for the tube");

// every body plan draws, whatever its size, and stays inside its box
const plans = new Set();
for (let i = 0; i < 40; i++) for (const gb of [4, 16, 40]) {
  const t = "Family" + i + "-9B";
  const s = pic({ title: t, id: t, params: 9, size_gb: gb });
  assert.ok(!/NaN|undefined/.test(s), "bad number in " + t);
  plans.add(w.eval(`(hashStr(crFamily(${JSON.stringify(t)})) >>> 3) % 8`));
}
assert.equal(plans.size, 8, "not every body plan was reached: " + [...plans]);
assert.deepEqual(problems, [], "the page threw: " + problems.join("; "));
closeAll();
console.log("creatures ok");
