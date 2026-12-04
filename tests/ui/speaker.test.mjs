// The speaker button beside the message box: with speech off it opens the Speech page; with it on, a click turns
// reading answers aloud on and off (and stops what is being read), and a right-click opens the voice menu.
// Shoggoth doesn't listen any more: the page must have no microphone, no recording and no transcribe route.
// Run: node tests/ui/speaker.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const html = readFileSync(new URL("../../shoggoth/index.html", import.meta.url), "utf8");
const require = createRequire(import.meta.url);
const { boot, closeAll } = require("./page.cjs");
const api = JSON.parse(readFileSync(new URL("./api.json", import.meta.url), "utf8"));

// ---- nothing listens
for (const gone of ["getUserMedia", "AudioWorklet", "/ui/speech/transcribe", "cwmicbtn", "MIC_SEND", "vadMake", "Ctrl+Space"])
  assert.ok(!html.includes(gone), "index.html still has " + gone);

// ---- off: dimmed, and a click goes to the Speech page
{
  const { w, wait, problems } = await boot();
  const btn = w.document.getElementById("cwspkbtn");
  assert.ok(btn, "the composer has no speaker button");
  assert.ok(w.document.getElementById("cwform").contains(btn), "the speaker is outside the composer");
  await wait(100);
  assert.match(btn.title, /Speech is off/);
  assert.ok(btn.classList.contains("dim"), "the speaker is not dimmed while speech is off");
  w.eval("window.shown = []; show = v => window.shown.push(v)");   // the recorded profile is a first run, which would route to Welcome
  btn.click();
  assert.equal(w.eval("window.shown.join()"), "speech", "the speaker did not open the Speech page while speech is off");
  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}

// ---- on: the click toggles reading answers aloud, and turning it off stops what is being read
{
  const ON = { ...api["/ui/speechmode"], enabled: true, ready: true, answers: "always" };
  const { w, wait, problems } = await boot({ "/ui/speechmode": ON });
  await wait(100);
  const btn = w.document.getElementById("cwspkbtn");
  assert.ok(!btn.classList.contains("dim"), "the speaker is dimmed while speech is on");
  assert.equal(btn.getAttribute("aria-pressed"), "true", "answers are read but the speaker shows off");
  assert.match(btn.title, /reads the answers aloud/);
  assert.equal(w.eval("spAuto()"), true, "answers aren't read while the speaker is on");

  w.eval("window.stopped = 0; const s0 = spStopAll; spStopAll = () => { window.stopped++; s0(); }");
  w.eval("spPost = async (path, body) => { window.lastPost = [path, body]; spApply({...SP.st, ...body}); }");
  btn.click(); await wait(50);
  assert.equal(w.eval("JSON.stringify(window.lastPost)"), '["/ui/speechmode/config",{"answers":"never"}]', "the click did not post answers: never");
  assert.equal(w.eval("window.stopped"), 1, "turning the speaker off did not stop the reading");
  assert.equal(btn.getAttribute("aria-pressed"), "false", "the speaker still shows on");
  assert.match(btn.title, /stay silent/);
  assert.equal(w.eval("spAuto()"), false, "answers are still read with the speaker off");

  btn.click(); await wait(50);
  assert.equal(w.eval("JSON.stringify(window.lastPost)"), '["/ui/speechmode/config",{"answers":"always"}]', "the click did not post answers: always");
  assert.equal(w.eval("window.stopped"), 1, "turning the speaker on stopped something");
  assert.equal(btn.getAttribute("aria-pressed"), "true");

  // right-click opens the voice menu, and it has no listening choices
  btn.dispatchEvent(new w.MouseEvent("contextmenu", { bubbles: true, cancelable: true }));
  await wait(250);
  const m = w.document.getElementById("cwspmenu");
  assert.ok(!m.hidden, "right-click did not open the speech menu");
  assert.ok(m.querySelector("[data-spmvoice]") && m.querySelector("[data-spmout]"), "the menu has no voice or language");
  assert.ok(!m.querySelector("[data-spmlang], [data-spmtalk]"), "the menu still offers listening");

  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}

console.log("ok: the speaker button off and on, its menu, and no microphone anywhere");
