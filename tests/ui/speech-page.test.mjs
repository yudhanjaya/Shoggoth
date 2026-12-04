// The Speech page: the sidebar's new tile and Help pill, the page's three states, the posts it makes, the speaker
// when speech is off, and the pure string work behind reading aloud (the sentence splitter and the cleaner).
// The status and voice answers are built here, with exactly the keys the plan says /ui/speechmode returns.
// Run: node tests/ui/speech-page.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const html = readFileSync(new URL("../../shoggoth/index.html", import.meta.url), "utf8");
const slice = (from, to) => {
  const a = html.indexOf(from), b = html.indexOf(to, a + 1);
  assert.ok(a > 0 && b > a, from + " ... " + to + " not found in index.html");
  return html.slice(a, b);
};

// ---- the sidebar: Speech in the nav grid, Help as a labelled pill in the brand row
{
  const brand = slice('<div class="brand">', '<div class="nav">');
  assert.match(brand, /class="helpbtn" data-view="help"/, "the brand row has no Help button");
  assert.match(brand, /<span>Help<\/span>/, "the Help button lost its word");
  assert.match(brand, /circle cx="12" cy="12" r="9"/, "the Help button lost its question-mark icon");
  const nav = slice('<div class="nav">', '<div class="railchats"');
  const order = ["cowork", "jobs", "models", "skills", "speech", "advanced"].map(v => nav.indexOf(`data-view="${v}"`));
  assert.ok(order.every(i => i > 0), "a nav tile is missing: " + order);
  assert.deepEqual(order, [...order].sort((a, b) => a - b), "the tiles are out of order");
  assert.ok(nav.indexOf('data-view="speech"') < nav.indexOf('data-view="advanced"'), "Speech is not the fifth tile");
  assert.match(nav, /data-view="speech"[\s\S]*?class="navlamp" id="navlamp"/, "the Speech tile has no lamp");
  assert.match(html, /speech:"Speech"/, "TITLES has no Speech entry");
  assert.ok(html.includes('id="v-speech"'), "there is no Speech view section");
  assert.ok(html.includes('$(".brand .helpbtn").addEventListener("click", () => show("help"))'), "the Help button is not wired to show");
}

// ---- the pure string work behind reading aloud: what a reply says, and where it is cut into sentences
const { speakable, speakSplit, spGrow } = new Function(slice("function speakable", "const spAuto") + "; return {speakable, speakSplit, spGrow};")();
{
  // code, tables and pictures say one short line each; links say their text; tags and entities do not
  const said = speakable('<p>You spent <b>18,450 rupees</b> on fuel.</p><pre><code>SELECT SUM(cost) FROM t</code></pre>' +
    '<div class="tablewrap"><table><thead><tr><th>Month</th></tr></thead></table></div>' +
    '<p>See <a href="https://example.com">the receipts page</a>.</p><img alt="Drawing" src="x">');
  assert.ok(said.includes("You spent 18,450 rupees on fuel."), said);
  assert.ok(said.includes("A code block is here."), "a code block is not said as one line");
  assert.ok(said.includes("A table is here."), "a table is not said as one line");
  assert.ok(said.includes("A picture is here."), "a picture is not said as one line");
  assert.ok(said.includes("See the receipts page."), "a link is not read as its text");
  assert.ok(!said.includes("SELECT"), "code is read aloud");
  assert.ok(!said.includes("href"), "markup is read aloud");
  assert.equal(speakable("Fish &amp; chips &lt;today&gt;"), "Fish & chips <today>", "entities are not unescaped");
  assert.equal(speakable(""), "", "empty is empty");
  assert.equal(speakable("<svg><path d='M1 1'/></svg>ok"), "ok", "a drawing's markup is read aloud");
}
{
  // a sentence ends at . ! ? or the Chinese full stop, followed by a space or the end; 3.5 stays whole
  const one = speakSplit("Hello there. How much did I spend on fuel in June?");
  assert.deepEqual(one.sentences, ["Hello there.", "How much did I spend on fuel in June?"]);
  assert.equal(one.rest, "");
  const num = speakSplit("It costs 3.5 rupees, e.g. in June. Really!");
  assert.deepEqual(num.sentences, ["It costs 3.5 rupees, e.g.", "in June.", "Really!"], "3.5 must stay whole");
  const open = speakSplit("One sentence. The next one is still ");
  assert.deepEqual(open.sentences, ["One sentence."]);
  assert.equal(open.rest, "The next one is still");
  const zh = speakSplit("你好。第二句。");
  assert.deepEqual(zh.sentences, ["你好。", "第二句。"], "the Chinese full stop does not end a sentence");
  const dots = speakSplit("Wait... let me think. Okay.");
  assert.deepEqual(dots.sentences, ["Wait...", "let me think.", "Okay."], "an ellipsis cuts a sentence in two");
}
{
  // while the answer streams, only the words that grew since the last look are fed to the queue
  assert.equal(spGrow("abc", "abc"), "");
  assert.equal(spGrow("", "abc"), "abc");
  assert.equal(spGrow("Four sco", "Four score and seven"), "re and seven");
  assert.equal(spGrow("abc", "ab"), "", "text that went backwards feeds nothing");
}

// ---- the recorded answers the page is tested against: exactly the keys the route table promises
const EN = {code: "en", english: "English", native: "English"}, DE = {code: "de", english: "German", native: "Deutsch"};
const OFF = {enabled: false, ready: false, out_lang: "en", out_language: EN,
  voice: "alba", voice_name: "Alba", answers: "always", speed: 1, steps: [], busy: false,
  error: null, download_size: 234641335, running: false, runs_on: "Runs on the processor", disk: []};
const SETTING_UP = {...OFF, busy: true, download_size: 0, steps: [
  {id: "pocket", label: "Speaking program (Pocket TTS)", state: "done", bytes: 8641335, total: 8641335, error: null},
  {id: "lang-en", label: "Voice model: English", state: "running", bytes: 120000000, total: 226000000, error: null}]};
const FAILED = {...OFF, steps: [
  {id: "pocket", label: "Speaking program (Pocket TTS)", state: "done", bytes: 8641335, total: 8641335, error: null},
  {id: "lang-en", label: "Voice model: English", state: "failed", bytes: 0, total: 226000000, error: "The download stopped halfway."}],
  error: "The download stopped halfway."};
const ON = {...OFF, enabled: true, ready: true, busy: false, download_size: 0, out_lang: "de", out_language: DE,
  voice: "juergen", voice_name: "Juergen", running: true, disk: [
    {what: "Speaking program (Pocket TTS)", bytes: 24634728, removable: false},
    {what: "Voice model: English", bytes: 219274216, removable: true, lang: "en"},
    {what: "Voice model: German", bytes: 219274402, removable: false, lang: "de"}]};
const VOICES = {voices: [
  {key: "alba", name: "Alba", made_for: "en"},
  {key: "juergen", name: "Juergen", made_for: "de"},
  {key: "marius", name: "Marius", made_for: ""},
  {key: "bill_boerst", name: "Bill Boerst", made_for: ""}],
  languages: [
    {code: "en", english: "English", native: "English"},
    {code: "fr", english: "French", native: "Français"},
    {code: "de", english: "German", native: "Deutsch"},
    {code: "it", english: "Italian", native: "Italiano"},
    {code: "es", english: "Spanish", native: "Español"},
    {code: "nl", english: "Dutch", native: "Nederlands"}]};

const require = createRequire(import.meta.url);
const { boot, closeAll } = require("./page.cjs");
const wrapFetch = w => {              // record every call the page makes, then answer as the mock does
  const calls = [], orig = w.fetch;
  w.fetch = (u, o) => { calls.push([String(u), (o && o.method) || "GET", o && o.body || null]); return orig(u, o); };
  return calls;
};
const posts = (calls, path) => calls.filter(c => c[0] === path && c[1] === "POST").map(c => c[2]);

// ---- the page, from the recorded answers
{
  // off: the Enable button, the download size, no lamp, no chip, a dim speaker
  const { w, wait, problems } = await boot({"/ui/speechmode": OFF});
  await wait(400);
  const $ = q => w.document.querySelector(q);
  assert.ok($("#navlamp").hidden, "the sidebar lamp shows while speech is off");
  assert.ok($("#cwspachip").hidden, "the speaker's chip shows while speech is off");
  assert.ok($("#cwspkbtn").classList.contains("dim"), "the speaker is not dimmed while speech is off");
  assert.ok(!$("#cwmicbtn"), "the composer still has a mic");
  w.eval('show("speech")'); await wait(300);
  const page = $("#speechpage").textContent;
  assert.ok(page.includes("Speech is off"), "the off card does not say so");
  assert.ok(page.includes("Enable Speech Mode"), "the off card has no Enable button");
  assert.ok(page.includes("Downloads about 230 MB once: Pocket TTS and a voice for your language."), "the off card does not say what the download is");
  assert.ok(!page.includes("Try it") && !/listen|microphone|talk to/i.test(page), "the off card still talks about listening");

  // the brand-row Help button opens Help, and marks itself as the current page
  assert.ok(!$("#v-help").classList.contains("active"), "Help starts shown");
  $(".brand .helpbtn").click(); await wait(100);
  assert.ok($("#v-help").classList.contains("active"), "the Help pill does not open Help");
  assert.equal($(".brand .helpbtn").getAttribute("aria-current"), "page", "the Help pill is not marked current");
  assert.equal($("#title").textContent, "Help");
  w.eval('show("cowork")'); await wait(50);
  assert.equal($(".brand .helpbtn").getAttribute("aria-current"), null, "the Help pill stays marked on another page");

  // enabling posts to the right route
  const calls = wrapFetch(w);
  w.eval('show("speech")'); await wait(200);
  $('[data-sp="enable"]').click(); await wait(250);
  assert.equal(posts(calls, "/ui/speechmode/enable").length, 1, "clicking Enable did not post once");

  // first start: a profile that never tried asks for the setup once, with auto; one that tried, or is on, doesn't
  const before = posts(calls, "/ui/speechmode/enable").length;
  w.eval('SP.autoAsked = false; spApply(' + JSON.stringify({...OFF, auto_tried: false}) + ')'); await wait(150);
  assert.deepEqual(posts(calls, "/ui/speechmode/enable").slice(before), ['{"auto":true}'], "the first start did not set speech up");
  w.eval('spApply(' + JSON.stringify({...OFF, auto_tried: false}) + ')'); await wait(150);
  w.eval('SP.autoAsked = false; spApply(' + JSON.stringify({...OFF, auto_tried: true}) + ')'); await wait(150);
  assert.equal(posts(calls, "/ui/speechmode/enable").length, before + 1, "the setup was asked for more than once, or after it was tried");
  w.eval('spApply(' + JSON.stringify(OFF) + ')'); await wait(50);

  // the speaker, with speech off, goes to the Speech page
  w.eval('show("cowork")'); await wait(50);
  $("#cwspkbtn").click(); await wait(150);
  assert.equal(w.eval("S.view"), "speech", "the speaker did not open the Speech page");
  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}
{
  // setting up: the checklist with a bar per step, and Cancel
  const { w, wait, problems } = await boot({"/ui/speechmode": SETTING_UP});
  await wait(400);
  const $ = q => w.document.querySelector(q), $$ = q => [...w.document.querySelectorAll(q)];
  w.eval('show("speech")'); await wait(300);
  const page = $("#speechpage").textContent;
  assert.ok(page.includes("Getting speech ready"), "the busy card does not say what it is doing");
  assert.ok(page.includes("Speaking program (Pocket TTS)"), "a finished step is missing from the checklist");
  assert.ok(page.includes("120 MB / 226 MB"), "the running step does not show its progress");
  assert.ok(page.includes("Voice model: English"), "the waiting step is missing");
  assert.equal($$(".steps li.done").length, 1, "the finished step is not marked done");
  assert.equal($$(".steps li.now").length, 1, "the running step is not marked now");
  assert.equal($$(".steps .bar").length, 1, "the running step has no bar");
  const calls = wrapFetch(w);
  $('[data-sp="cancel"]').click(); await wait(200);
  assert.equal(posts(calls, "/ui/speechmode/cancel").length, 1, "Cancel did not post");
  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}
{
  // a failed step: in red, with its reason and Try again
  const { w, wait } = await boot({"/ui/speechmode": FAILED});
  await wait(400);
  const $ = q => w.document.querySelector(q);
  w.eval('show("speech")'); await wait(300);
  assert.ok($("#speechpage").textContent.includes("The download stopped halfway."), "the step's reason is missing");
  assert.equal(w.document.querySelectorAll(".steps li.fail").length, 1, "the failed step is not marked failed");
  const calls = wrapFetch(w);
  $('[data-sp="enable"]').click(); await wait(200);
  assert.equal(posts(calls, "/ui/speechmode/enable").length, 1, "Try again does not post to enable");
  closeAll();
}
{
  // on: the lamp, the chip, the languages, the voice gallery and the disk card
  const { w, wait, problems } = await boot({"/ui/speechmode": ON, "/ui/speechmode/voices?lang=all": VOICES});
  await wait(400);
  const $ = q => w.document.querySelector(q), $$ = q => [...w.document.querySelectorAll(q)];
  assert.ok(!$("#navlamp").hidden, "the sidebar lamp does not show while speech is on");
  assert.match($("#cwspachip").textContent, /DE · Juergen/, "the speaker's chip does not show the language and voice");
  assert.ok(!$("#cwspachip").textContent.includes("→"), "the chip still shows an input language");
  assert.match($("#cwspkbtn").title, /reads the answers aloud/, "the speaker's title ignores speech mode");
  assert.equal($("#cwspkbtn").getAttribute("aria-pressed"), "true", "the speaker isn't shown on while answers are read");
  w.eval('show("speech")'); await wait(300);
  const page = $("#speechpage").textContent;
  assert.ok(page.includes("Speech is on"), "the on card does not say so");
  assert.ok(page.includes("Ready"), "the on card has no Ready lamp");
  assert.ok(page.includes("Juergen reads answers in German."), "the on card does not name the voice");
  assert.ok(page.includes("Turn off") && !page.includes("Try it"), "the on card's buttons are wrong");
  assert.ok(!/input language|Talking|Hands-free|Hold the mic|listen/i.test(page), "the page still offers listening");

  // the heading says what it is for, and the language chips are the six, the current one marked
  assert.ok(page.includes("Select voice and language"), "the voice heading is wrong");
  const chips = $$("#spoutlangs .chip");
  assert.deepEqual(chips.map(c => c.getAttribute("data-spoutlang")), ["en", "fr", "de", "it", "es", "nl"], "the languages are not the six");
  assert.equal($("#spoutlangs .chip.cur").getAttribute("data-spoutlang"), "de", "the answer language is not marked");
  assert.equal($$("[data-spans]").length, 1, "Answers should be one switch");
  assert.ok($('[data-spans="always"]').checked, "Read every answer aloud isn't ticked");

  // the voices: every one, the one in use marked
  assert.equal($$("#spvoices .vc").length, 4, "the gallery does not list every voice");
  assert.equal($(".vc.sel b").textContent, "Juergen", "the voice in use is not marked");
  assert.ok(page.includes("Made for German") && page.includes("Speaks all six"), "the voices do not say what they were made for");

  // the disk card, and Remove only for a language answers aren't read in
  assert.equal($$(".spstore tr").length, 3,"the disk card does not list what is on this computer");
  assert.equal($$("[data-spremove]").length, 1, "Remove shows for something other than a spare language");

  // clicking a voice or a language posts config; Remove posts too
  const calls = wrapFetch(w);
  $('[data-spvoice="marius"]').click(); await wait(200);
  assert.deepEqual(posts(calls, "/ui/speechmode/config"), ['{"voice":"marius"}'], "picking a voice did not post config");
  w.eval('show("speech")'); await wait(200);
  const box = $('[data-spans="always"]'); box.checked = false;
  box.dispatchEvent(new w.Event("change", {bubbles: true})); await wait(200);
  assert.ok(posts(calls, "/ui/speechmode/config").includes('{"answers":"never"}'), "unticking Read every answer did not post config");
  w.eval('show("speech")'); await wait(200);
  $('[data-spoutlang="nl"]').click(); await wait(200);
  assert.ok(posts(calls, "/ui/speechmode/config").includes('{"out_lang":"nl"}'), "picking an output language did not post config");
  $('[data-spremove="en"]').click(); await wait(200);
  assert.deepEqual(posts(calls, "/ui/speechmode/remove"), ['{"lang":"en"}'], "Remove did not post");
  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}
{
  // the speech menu: the chip opens it, the selects post config, and the link goes to the Speech page
  const { w, wait, problems } = await boot({"/ui/speechmode": ON, "/ui/speechmode/voices?lang=all": VOICES});
  await wait(400);
  const $ = q => w.document.querySelector(q);
  $("#cwspachip").click(); await wait(250);
  const m = $("#cwspmenu");
  assert.ok(!m.hidden, "the chip did not open the speech menu");
  assert.match(m.textContent, /Speech[\s\S]*On/, "the menu does not show speech is on");
  assert.match(m.textContent, /Select voice and language/, "the menu's label is wrong");
  assert.ok(!m.querySelector("[data-spmlang], [data-spmtalk]"), "the menu still offers listening choices");
  assert.equal(m.querySelectorAll("[data-spmout] option").length, 6, "the menu does not list the six output languages");
  assert.equal(m.querySelectorAll("[data-spmvoice] option").length, 4, "the menu does not list every voice");
  const calls = wrapFetch(w);
  const out = m.querySelector("[data-spmout]");
  out.value = "it";
  out.dispatchEvent(new w.Event("change", {bubbles: true})); await wait(200);
  assert.ok(posts(calls, "/ui/speechmode/config").includes('{"out_lang":"it"}'), "the menu's output language select did not post config");
  m.querySelector("[data-spmgo]").click(); await wait(150);
  assert.ok(m.hidden, "the menu did not close");
  assert.equal(w.eval("S.view"), "speech", "All speech settings does not open the Speech page");
  // clicking away from the menu closes it
  w.eval('show("cowork")'); await wait(100);
  $("#cwspachip").click(); await wait(150);
  assert.ok(!$("#cwspmenu").hidden, "the chip did not reopen the menu");
  w.document.body.click(); await wait(100);
  assert.ok($("#cwspmenu").hidden, "clicking away did not close the menu");
  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}
{
  // reading aloud: the queue draws the strip, Skip moves on and Stop clears it
  const { w, wait, problems } = await boot({"/ui/speechmode": ON});
  await wait(400);
  const $ = q => w.document.querySelector(q);
  w.Audio = class { play(){ return Promise.resolve(); } pause(){ if(this.onpause) this.onpause(); } };
  w.URL.createObjectURL = () => "blob:mock";
  const calls = wrapFetch(w), f0 = w.fetch;
  w.fetch = async (u, o) => { const r = await f0(u, o); r.blob = async () => new w.Blob(["RIFF"]); return r; };   // the WAV the speak route answers
  assert.ok($("#speakbar").hidden, "the speaking strip shows with nothing to read");
  w.eval('spQueue("First sentence here.")'); await wait(250);
  assert.ok(!$("#speakbar").hidden, "queueing a sentence did not show the strip");
  assert.match($("#speakbar").textContent, /Reading aloud/);
  assert.match($("#speakbar").textContent, /Juergen · 1\.0×/, "the strip does not name the voice and speed");
  assert.ok($("#speakbar").textContent.includes("Skip") && $("#speakbar").textContent.includes("Stop"), "the strip is missing its buttons");
  assert.equal(posts(calls, "/ui/speech/speak").length, 1, "nothing was sent to /ui/speech/speak");
  assert.deepEqual(JSON.parse(posts(calls, "/ui/speech/speak")[0]), {text: "First sentence here."});
  w.eval('spQueue("Second sentence.")'); await wait(150);
  w.eval('spSkip()'); await wait(150);
  assert.ok(!$("#speakbar").hidden, "Skip ended the reading early");
  w.eval('spStopAll()'); await wait(150);
  assert.ok($("#speakbar").hidden, "Stop did not clear the strip");
  assert.equal(w.eval("SP.sayQ.length"), 0, "Stop left sentences in the queue");
  assert.equal(problems.length, 0, "the page raised errors: " + problems.join(" | "));
  closeAll();
}

console.log("ok: the sidebar's Speech tile and Help pill, the page's three states, its posts, the speaker when off, the splitter and the cleaner");
