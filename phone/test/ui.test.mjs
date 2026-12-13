// The phone screen, driven end to end in a simulated browser (jsdom): pick, profile, clean, save.
// Run after make-fixtures.sh: npm install && npm test
import { JSDOM } from "jsdom";
import { readFileSync, openAsBlob } from "node:fs";
import assert from "node:assert/strict";
const P = new URL("../", import.meta.url).pathname;
const html = readFileSync(P + "index.html", "utf8").replace(/<script[^>]*><\/script>/, "");
const dom = new JSDOM(html, { url: "https://example.test/", pretendToBeVisual: true });
const w = dom.window;
const errors = [];
w.addEventListener("error", (e) => errors.push(e.message));
Object.assign(globalThis, {
  window: w, document: w.document, localStorage: w.localStorage, HTMLElement: w.HTMLElement,
  matchMedia: () => ({ matches: false, addEventListener() {} }), isSecureContext: false,
  alert: (m) => errors.push("alert " + m),
});
Object.defineProperty(globalThis, "navigator", { value: { userAgent: "iPhone", platform: "iPhone", maxTouchPoints: 5,
  canShare: () => true, share: async (d) => { globalThis.shared = d; } }, configurable: true });
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
const { state, addFiles, cleanAll } = (await import(P + "app.js"), window.__clarity);
const $ = (s) => document.querySelector(s);

assert.equal($("#start").hidden, false);
assert.equal($("#work").hidden, true);

const mk = async (n) => { const b = await openAsBlob(P + "test/fixtures/" + n); return new File([b], n, { type: n.endsWith(".mov") ? "video/quicktime" : "video/mp4" }); };
await addFiles([await mk("iphone.mov"), await mk("android.mp4"), await mk("notes.txt")]);
assert.equal($("#start").hidden, true);
const items = [...document.querySelectorAll(".item")];
assert.equal(items.length, 3);
console.log("chips:", [...items[0].querySelectorAll(".chip")].map((c) => c.textContent + (c.classList.contains("kept") ? "(kept)" : "")).join(", "));
assert.match(items[2].textContent, /can clean/);
assert.equal($("#go").textContent, "Clean 2 videos");

// Switch to No location: chips other than Location become kept.
[...document.querySelectorAll(".profiles button")].find((b) => b.dataset.profile === "location").click();
const chips = [...document.querySelectorAll(".item")[0].querySelectorAll(".chip")];
assert.ok(chips.find((c) => c.textContent.startsWith("Location") && !c.classList.contains("kept")));
assert.ok(chips.find((c) => c.textContent.startsWith("Device") && c.classList.contains("kept")));
console.log("profile says:", $("#profile-says").textContent);

// Back to Private and clean.
[...document.querySelectorAll(".profiles button")].find((b) => b.dataset.profile === "private").click();
await cleanAll();
const after = [...document.querySelectorAll(".item")];
assert.match(after[0].textContent, /Cleaned and checked/);
assert.match(after[1].textContent, /Cleaned and checked/);
assert.equal($("#save-all").hidden, false);
assert.equal($("#save-all").textContent, "Save all 2");
assert.equal($("#go").hidden, true);
after[0].querySelector(".item-actions .primary").click();
await new Promise((r) => setTimeout(r, 10));
assert.equal(globalThis.shared.files[0].name, "iphone.mov");
assert.equal(globalThis.shared.files[0].size, (await mk("iphone.mov")).size);
// Theme toggle cycles.
$("#theme").click(); assert.equal(document.documentElement.dataset.theme, "light");
$("#theme").click(); assert.equal(document.documentElement.dataset.theme, "dark");
$("#theme").click(); assert.equal(document.documentElement.dataset.theme, "light");
$("#about").click(); assert.equal($("#about-sheet").open, true);
$("#clear").click(); assert.equal($("#start").hidden, false);
assert.deepEqual(errors, []);
console.log("UI flow OK");
