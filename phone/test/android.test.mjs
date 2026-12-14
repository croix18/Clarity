// The Android app's page, driven in a simulated browser with a stand-in for the app's side:
// the Names screen (pick, preview, rename, undo) and saving a cleaned video through the app.
// Run after make-fixtures.sh: npm test
import { JSDOM } from "jsdom";
import { readFileSync, openAsBlob } from "node:fs";
import assert from "node:assert/strict";
const P = new URL("../", import.meta.url).pathname;
const W = new URL("../../android/web/", import.meta.url).pathname;
const html = readFileSync(P + "index.html", "utf8").replace(/<script[^>]*><\/script>/, "");
const dom = new JSDOM(html, { url: "https://appassets.androidplatform.net/", pretendToBeVisual: true, runScripts: "outside-only" });
const w = dom.window;
const errors = [];
w.addEventListener("error", (e) => errors.push(e.message));

// The app's side.
const calls = [];
const saved = {};
let undoable = false;
const scanResult = {
  folder: "Download",
  items: [
    { from: "Inception.2010.1080p.BluRay.x264.mkv", to: "Movies/Inception (2010)/Inception (2010).mkv", label: "Movie", subs: 1 },
    { from: "TV/the.office.us.s02e03.mkv", to: "TV/The Office (US)/Season 02/The Office (US) - S02E03.mkv", label: "Episode", subs: 0 },
  ],
  skipped: [{ from: "PXL_20241005_183000.mp4", why: "Looks like a home video" }],
};
const fake = {
  run(method, arg, id) {
    calls.push([method, JSON.parse(arg)]);
    let out;
    if (method === "apply") { undoable = true; out = { done: 2, failed: [] }; }
    else if (method === "undo") { undoable = false; out = { done: 3, failed: [] }; }
    else if (method === "state") out = { folder: "Download", canUndo: undoable };
    else if (method === "scan") out = undoable ? { folder: "Download", items: [], skipped: scanResult.skipped } : scanResult;
    else if (method === "pickFolder") out = { folder: "Download" };
    else if (method === "saveCopy") {
      // Like the app: copy from the original file, following the recipe, reporting progress on the way.
      const a = JSON.parse(arg);
      if (fake.noSource) out = { fallback: true };
      else {
        const src = readFileSync(P + "test/fixtures/" + a.source.name);
        assert.equal(src.length, a.source.size);
        const bits = a.plan.map((p) => (p.bytes != null ? Buffer.from(p.bytes, "base64") : src.subarray(p.from, p.to)));
        saved[a.name] = Buffer.concat(bits);
        assert.equal(saved[a.name].length, a.size);
        fake.mimes[a.name] = a.mime;
        fake.progressSeen = true;
        setTimeout(() => w.__clarityProgress(id, 0.5), 1);
        out = { ok: true, where: "Movies › Clarity" };
      }
    }
    setTimeout(() => w.__clarityNative(id, JSON.stringify(out)), 5);
  },
  begin(name, mime) { saved[name] = []; fake.mimes[name] = mime; fake.oldWay = true; return name; },
  mimes: {},
  write(id, b64) { saved[id].push(Buffer.from(b64, "base64")); return true; },
  finish(id) { saved[id] = Buffer.concat(saved[id]); return true; },
  abort() {},
  setDark(d) { fake.dark = d; },
};
w.ClarityAndroid = fake;

Object.assign(globalThis, {
  window: w, document: w.document, localStorage: w.localStorage, HTMLElement: w.HTMLElement,
  matchMedia: () => ({ matches: false, addEventListener() {} }), isSecureContext: true,
  alert: (m) => errors.push("alert " + m),
});
Object.defineProperty(globalThis, "navigator", { value: { userAgent: "Android", platform: "Linux", maxTouchPoints: 5 }, configurable: true });
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.matchMedia = globalThis.matchMedia;
w.eval(readFileSync(W + "android.js", "utf8"));
const { addFiles, cleanAll } = (await import(P + "app.js"), window.__clarity);
const $ = (s) => document.querySelector(s);
const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));

// Tabs: Clean first.
const tabs = [...document.querySelectorAll(".tabs button")];
assert.deepEqual(tabs.map((b) => b.textContent), ["Clean", "Names"]);
assert.equal($("main").hidden, false);
assert.equal($("#names").hidden, true);
assert.equal(fake.dark, false);
// No home-screen help in the app; Names help is there.
assert.doesNotMatch($("#about-sheet").textContent, /Home Screen/i);
assert.match($("#about-sheet").textContent, /Show - S01E02/);

// Names: the folder is remembered, so it scans straight away.
tabs[1].click();
await tick();
assert.equal($("main").hidden, true);
assert.equal($("#names").hidden, false);
assert.equal($("#n-folder").textContent, "Download");
const rows = [...document.querySelectorAll("#n-list .item")];
assert.equal(rows.length, 2);
assert.equal(rows[0].querySelector(".item-name").textContent, "Inception (2010).mkv");
assert.match(rows[0].textContent, /Goes to Movies › Inception \(2010\)/);
assert.match(rows[0].textContent, /Its subtitles move too/);
assert.equal($("#n-left").hidden, false);
assert.equal($("#n-left").open, false);
assert.equal($("#n-left-title").textContent, "Left as they are (1)");
assert.equal($("#n-go").textContent, "Rename 2 videos");
assert.equal($("#n-undo").hidden, true);
console.log("names preview:", rows.map((r) => r.querySelector(".item-name").textContent).join(" | "));

// The switch rescans with sorting off.
$("#n-arrange").checked = false;
$("#n-arrange").dispatchEvent(new w.Event("change"));
await tick();
assert.deepEqual(calls.filter((c) => c[0] === "scan").pop()[1], { arrange: false });

// Rename, then Undo.
$("#n-go").click();
await tick(80);
assert.equal($("#n-status").textContent, "Renamed 2 videos.");
assert.equal($("#n-go").hidden, true);
assert.equal($("#n-undo").hidden, false);
$("#n-undo").click();
await tick(80);
assert.equal($("#n-status").textContent, "Put back 3 files.");
assert.equal($("#n-undo").hidden, true);
assert.equal($("#n-go").hidden, false);

// Theme follows the toggle to the bars.
$("#theme").click(); $("#theme").click();
await tick();
assert.equal(document.documentElement.dataset.theme, "dark");
assert.equal(fake.dark, true);

// Clean and save through the app: the saved bytes match the cleaned copy, and there's no Share button.
tabs[0].click();
const mk = async (n) => { const b = await openAsBlob(P + "test/fixtures/" + n); return new File([b], n, { type: "video/mp4" }); };
await addFiles([await mk("android.mp4")]);
await cleanAll();
const item = document.querySelector(".item");
assert.match(item.textContent, /Cleaned and checked/);
assert.equal(item.querySelectorAll(".item-actions button").length, 1);
item.querySelector(".item-actions .primary").click();
await tick(200);
const out = w.__clarity.state.items[0].out;
assert.equal(saved["android.mp4"].length, out.size);
assert.ok(saved["android.mp4"].equals(Buffer.from(await out.arrayBuffer())));
assert.ok(fake.progressSeen && !fake.oldWay, "saved by the app from the original");
assert.match(document.querySelector(".item").textContent, /Saved to Movies › Clarity/);
assert.equal(document.querySelector(".item-actions .primary").textContent, "Save again");
assert.equal(localStorage.getItem("clarity-tab"), "clean");

// An MKV cleans and saves as an MKV.
$("#clear").click();
await addFiles([new File([await openAsBlob(P + "test/fixtures/phone.mkv")], "phone.mkv", { type: "" })]);
await cleanAll();
const mkvItem = document.querySelector(".item");
assert.match(mkvItem.textContent, /Cleaned and checked/);
mkvItem.querySelector(".item-actions .primary").click();
await tick(200);
assert.equal(fake.mimes["phone.mkv"], "video/x-matroska");
assert.ok(saved["phone.mkv"].equals(Buffer.from(await w.__clarity.state.items[0].out.arrayBuffer())));

// When the app can't read the original, the page sends the copy itself, and it still matches.
fake.noSource = true;
delete saved["phone.mkv"];
document.querySelector(".item-actions .primary").click();
await tick(300);
assert.ok(fake.oldWay);
assert.ok(saved["phone.mkv"].equals(Buffer.from(await w.__clarity.state.items[0].out.arrayBuffer())));
assert.match(document.querySelector(".item").textContent, /Saved to Movies › Clarity/);

// Convert to MP4 adds a second card; saving it copies the picture and sound straight from the original MKV.
fake.noSource = false;
fake.oldWay = false;
const convertBtn = [...document.querySelectorAll(".item-actions button")].find((b) => b.textContent === "Convert to MP4");
assert.ok(convertBtn, "an MKV offers Convert to MP4");
convertBtn.click();
await tick(400);
const cards = document.querySelectorAll("#list .item");
assert.equal(cards.length, 2);
assert.equal(cards[1].querySelector(".item-name").textContent, "phone.mp4");
assert.match(cards[1].textContent, /Converted to MP4/);
assert.ok(![...cards[0].querySelectorAll("button")].some((b) => b.textContent === "Convert to MP4"), "no second conversion");
cards[1].querySelector(".item-actions .primary").click();
await tick(300);
const conv = w.__clarity.state.items[1];
assert.equal(fake.mimes["phone.mp4"], "video/mp4");
assert.ok(saved["phone.mp4"].equals(Buffer.from(await conv.out.arrayBuffer())));
assert.ok(!fake.oldWay, "saved by the app from the original MKV");
assert.match(document.querySelectorAll("#list .item")[1].textContent, /Saved to Movies › Clarity/);

assert.deepEqual(errors, []);
console.log("Android page OK");
