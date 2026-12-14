// Clarity for phones: the screen. All work happens in this page; nothing is uploaded.
import { analyze, clean, summarize, PROFILES, CATEGORY_LABEL } from "./mp4.js";
import { convertMkv } from "./convert.js";

const $ = (s) => document.querySelector(s);
const state = { items: [], profile: localStorage.getItem("clarity-profile") || "private", busy: false };
if (!PROFILES[state.profile]) state.profile = "private";
let nextId = 1;

const SAYS = {
  private: "Removes location, device, owner, dates, titles and every other detail.",
  clean: "Removes the device and owner. Keeps location, date and titles.",
  location: "Removes only where it was filmed.",
};

// ---------------------------------------------------------------- appearance

const THEMES = ["system", "light", "dark"];
const THEME_ICON = {
  system: "M12 2.75a9.25 9.25 0 1 0 0 18.5 9.25 9.25 0 0 0 0-18.5Zm0 1.6v15.3a7.65 7.65 0 0 1 0-15.3Z",
  light: "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10Zm0-5.25a.9.9 0 0 1 .9.9v1.7a.9.9 0 1 1-1.8 0v-1.7a.9.9 0 0 1 .9-.9Zm0 17.9a.9.9 0 0 1 .9.9v1.7a.9.9 0 1 1-1.8 0v-1.7a.9.9 0 0 1 .9-.9ZM22.25 12a.9.9 0 0 1-.9.9h-1.7a.9.9 0 1 1 0-1.8h1.7a.9.9 0 0 1 .9.9ZM4.35 12a.9.9 0 0 1-.9.9h-1.7a.9.9 0 1 1 0-1.8h1.7a.9.9 0 0 1 .9.9Zm14.9-7.25a.9.9 0 0 1 0 1.27l-1.2 1.2a.9.9 0 1 1-1.27-1.27l1.2-1.2a.9.9 0 0 1 1.27 0ZM7.22 16.78a.9.9 0 0 1 0 1.27l-1.2 1.2a.9.9 0 1 1-1.27-1.27l1.2-1.2a.9.9 0 0 1 1.27 0Zm12.03 2.47a.9.9 0 0 1-1.27 0l-1.2-1.2a.9.9 0 1 1 1.27-1.27l1.2 1.2a.9.9 0 0 1 0 1.27ZM7.22 7.22a.9.9 0 0 1-1.27 0l-1.2-1.2a.9.9 0 0 1 1.27-1.27l1.2 1.2a.9.9 0 0 1 0 1.27Z",
  dark: "M20.6 14.6A8.6 8.6 0 0 1 9.4 3.4a.75.75 0 0 0-.98-.9A9.75 9.75 0 1 0 21.5 15.58a.75.75 0 0 0-.9-.98Z",
};
const THEME_NAME = { system: "follow the phone", light: "light", dark: "dark" };
const darkQuery = matchMedia("(prefers-color-scheme: dark)");

function applyTheme() {
  const pref = localStorage.getItem("clarity-theme") || "system";
  const dark = pref === "dark" || (pref === "system" && darkQuery.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("#theme-icon").setAttribute("d", THEME_ICON[pref]);
  $("#theme").setAttribute("aria-label", `Appearance: ${THEME_NAME[pref]}`);
  for (const m of document.querySelectorAll('meta[name="theme-color"]')) m.content = dark ? "#000000" : "#FBF7EE";
}

// ---------------------------------------------------------------- helpers

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k);
  return e;
}

function size(n) {
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function niceValue(f) {
  const v = f.value;
  if (v == null || v === "") return "";
  if (f.category === "location") {
    const m = /^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)/.exec(v.trim());
    if (m) return `${(+m[1]).toFixed(4)}, ${(+m[2]).toFixed(4)}`;
  }
  if (f.category === "dates") {
    const d = new Date(v.replace(/([+-]\d\d)(\d\d)$/, "$1:$2"));
    if (!isNaN(d) && d.getUTCFullYear() > 1904) return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }
  return v.length > 80 ? `${v.slice(0, 77)}…` : v;
}

const drops = () => new Set(PROFILES[state.profile].remove);
const toRemove = (item) => item.info.findings.filter((f) => drops().has(f.category));

function mimeFor(file) {
  if (file.type) return file.type;
  if (/\.mkv$/i.test(file.name)) return "video/x-matroska";
  if (/\.webm$/i.test(file.name)) return "video/webm";
  return /\.mov$/i.test(file.name) ? "video/quicktime" : /\.3gp$/i.test(file.name) ? "video/3gpp" : "video/mp4";
}

const isApple = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const canShareFiles = (files) => !!(navigator.canShare && navigator.canShare({ files }));

// ---------------------------------------------------------------- files in

async function addFiles(fileList) {
  const added = [...fileList].map((file) => ({ id: nextId++, file, status: "reading" }));
  state.items.push(...added);
  render();
  for (const item of added) {
    try {
      item.info = await analyze(item.file);
      item.status = item.info.ok ? "ready" : "unsupported";
    } catch (e) {
      item.info = { ok: false, error: "Couldn't read this video." };
      item.status = "unsupported";
    }
    render();
  }
}

// ---------------------------------------------------------------- cleaning

async function cleanAll() {
  if (state.busy) return;
  state.busy = true;
  const todo = state.items.filter((i) => i.status === "ready" && toRemove(i).length);
  for (const item of todo) {
    item.status = "cleaning";
    render();
    await new Promise((r) => setTimeout(r, 30)); // let the screen update
    try {
      const res = await clean(item.file, state.profile, item.info);
      item.result = res;
      item.out = new File([res.blob], item.file.name, { type: mimeFor(item.file), lastModified: Date.now() });
      item.plan = res.blob.plan;
      item.status = "done";
    } catch (e) {
      item.status = "error";
      item.error = e.message || "Something went wrong.";
    }
    render();
  }
  state.busy = false;
  render();
  if (todo.length) $("#list").lastElementChild?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
}

// ---------------------------------------------------------------- MKV to MP4

const canConvert = (item) => item.info?.ok && item.info.kind === "mkv" && !item.converted && !item.convertedTo;

function showConverting(item) {
  const pct = `${Math.round((item.converting || 0) * 100)}%`;
  const li = document.querySelector(`.item[data-id="${item.id}"]`);
  const bar = li?.querySelector(".converting > div");
  if (bar) bar.style.width = pct;
  const label = li?.querySelector(".converting-label");
  if (label) label.textContent = `Converting to MP4… ${pct}`;
}

async function convertItem(item) {
  if (item.converting != null || !canConvert(item)) return;
  item.converting = 0;
  item.convertError = null;
  render();
  await new Promise((r) => setTimeout(r, 30)); // let the screen update
  try {
    const res = await convertMkv(item.file, item.file.name, (f) => { item.converting = f; showConverting(item); });
    const out = new File([res.blob], res.name, { type: "video/mp4", lastModified: Date.now() });
    const made = {
      id: nextId++, file: item.file, name: res.name, size: out.size, status: "done", converted: true,
      out, plan: res.blob.plan, leftOut: res.leftOut, info: { ok: true, findings: [] }, result: { notes: [] },
    };
    item.convertedTo = made.id;
    state.items.splice(state.items.indexOf(item) + 1, 0, made);
  } catch (e) {
    item.convertError = e.message || "Couldn't convert it. Your original is unchanged.";
  }
  item.converting = null;
  render();
}

async function convertAll() {
  for (const item of state.items.filter(canConvert)) await convertItem(item);
}

function download(file) {
  const url = URL.createObjectURL(file);
  const a = el("a", { href: url, download: file.name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

// In the Android app, saving goes straight to Movies › Clarity on the phone.
const androidApp = () => typeof window.ClarityAndroid === "object" && window.ClarityAndroid !== null;

function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

// Saving in the Android app. The app copies the cleaned video itself, straight from your original, following the
// cleaner's recipe (which parts of the original to keep, and the few new bytes in between), so a whole movie
// never has to pass through the page. Older builds without that get the copy in pieces from the page.
function showSaving(item) {
  const bar = document.querySelector(`.item[data-id="${item.id}"] .saving > div`);
  if (bar) bar.style.width = `${Math.round((item.saving || 0) * 100)}%`;
  const label = document.querySelector(`.item[data-id="${item.id}"] .saving-label`);
  if (label) label.textContent = `Saving… ${Math.round((item.saving || 0) * 100)}%`;
}

async function saveOneOnAndroid(item) {
  const A = window.ClarityAndroid;
  const f = item.out;
  if (item.plan && typeof window.__clarityCall === "function") {
    const plan = item.plan.map((p) => (p.bytes ? { bytes: toBase64(p.bytes) } : { from: p.from, to: p.to }));
    const res = await window.__clarityCall("saveCopy", {
      name: f.name, mime: f.type || "video/mp4", size: f.size,
      source: { name: item.file.name, size: item.file.size }, plan,
    }, (fraction) => { item.saving = fraction; showSaving(item); });
    if (res.ok) return { ok: true, where: res.where };
    if (!res.fallback) return { ok: false, error: res.error };
  }
  const id = A.begin(f.name, f.type || "video/mp4");
  let ok = !!id;
  const CHUNK = 3 * 1024 * 1024;   // a multiple of 3, so each piece is whole in base64
  for (let at = 0; ok && at < f.size; at += CHUNK) {
    ok = A.write(id, toBase64(new Uint8Array(await f.slice(at, at + CHUNK).arrayBuffer())));
    item.saving = Math.min(1, (at + CHUNK) / f.size);
    showSaving(item);
  }
  if (ok) ok = A.finish(id);
  else if (id) A.abort(id);
  return ok ? { ok: true, where: "Movies › Clarity" } : { ok: false };
}

async function saveOnAndroid(items) {
  for (const item of items) {
    if (item.saving != null) continue;   // already saving
    item.saving = 0; item.saved = null; item.saveError = null;
    render();
    let res;
    try { res = await saveOneOnAndroid(item); } catch (e) { res = { ok: false }; }
    item.saving = null;
    if (res.ok) item.saved = res.where || "Movies › Clarity";
    else item.saveError = res.error || "Couldn't save it. Your original is unchanged.";
    render();
  }
}

async function save(items) {
  if (androidApp()) return saveOnAndroid(items);
  const files = items.map((i) => i.out);
  if (isApple() && canShareFiles(files)) {
    try {
      await navigator.share({ files });
    } catch (e) {
      if (e.name !== "AbortError") alert("Couldn't open the share sheet. Try saving one video at a time.");
    }
    return;
  }
  for (const f of files) {
    download(f);
    await new Promise((r) => setTimeout(r, 400));
  }
}

async function share(file) {
  try { await navigator.share({ files: [file] }); } catch (e) { /* closed */ }
}

function resetResults() {
  for (const i of state.items) {
    if (i.converted) continue;
    if (i.status === "done" || i.status === "error") {
      i.status = "ready"; i.result = null; i.out = null; i.error = null;
    }
  }
}

// ---------------------------------------------------------------- screen

const CHEVRON = () => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "chev"); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", "M6 9l6 6 6-6"); s.append(p);
  return s;
};

function findingsBlock(findings, removing, done) {
  const groups = summarize(findings);
  const chips = groups.map((g) => {
    const gone = removing.has(g.category);
    return el("span", { class: `chip ${gone ? (done ? "gone" : "") : "kept"}` },
      g.label, g.items.length > 1 ? el("span", { class: "n" }, String(g.items.length)) : null);
  });
  const rows = findings.map((f) => el("li", { class: removing.has(f.category) ? "" : "kept" },
    el("span", { class: "k" }, f.label), el("span", { class: "v" }, niceValue(f))));
  return el("details", { class: "found" }, el("summary", {}, chips, CHEVRON()), el("ul", { class: "details" }, rows));
}

function saveActions(item, li) {
  const actions = el("div", { class: "item-actions" },
    el("button", { class: "primary", type: "button", onclick: () => save([item]), disabled: item.saving != null }, item.saved ? "Save again" : "Save"));
  if (!androidApp() && !isApple() && canShareFiles([item.out])) {
    actions.append(el("button", { class: "secondary", type: "button", onclick: () => share(item.out) }, "Share"));
  }
  li.append(actions);
  if (item.saving != null) {
    li.append(el("div", { class: "item-state saving-label" }, `Saving… ${Math.round(item.saving * 100)}%`));
    const bar = el("div", { class: "progress saving" }, el("div"));
    bar.firstChild.style.width = `${Math.round(item.saving * 100)}%`;
    li.append(bar);
  } else if (item.saved) {
    li.append(el("div", { class: "item-state ok" }, `Saved to ${item.saved}`));
  } else if (item.saveError) {
    li.append(el("div", { class: "item-state error" }, item.saveError));
  }
}

function itemView(item) {
  const top = el("div", { class: "item-top" },
    el("span", { class: "item-name" }, item.name ?? item.file.name), el("span", { class: "item-size" }, size(item.size ?? item.file.size)));
  const li = el("li", { class: "item", "data-id": item.id }, top);
  const removing = drops();

  if (item.status === "reading") {
    li.append(el("div", { class: "progress" }, el("div")));
  } else if (item.status === "unsupported") {
    li.append(el("div", { class: "item-state error" }, item.info.error));
  } else if (item.status === "ready" || item.status === "cleaning") {
    const n = toRemove(item).length;
    if (!item.info.findings.length) li.append(el("div", { class: "item-state" }, "Nothing hidden in this video."));
    else if (!n) li.append(el("div", { class: "item-state" }, "Nothing to remove with this choice."));
    if (item.info.findings.length) li.append(findingsBlock(item.info.findings, removing, false));
    if (item.status === "cleaning") li.append(el("div", { class: "progress" }, el("div")));
  } else if (item.status === "done" && item.converted) {
    li.append(el("div", { class: "item-state ok" }, "Converted to MP4"));
    li.append(el("div", { class: "item-state" }, "Same picture and sound, copied as they are. None of the hidden details came along."));
    if (item.leftOut.length) li.append(el("div", { class: "item-state" }, `Left out: ${item.leftOut.join(", ")}.`));
  } else if (item.status === "done") {
    li.append(el("div", { class: "item-state ok" }, "Cleaned and checked"));
    li.append(findingsBlock(item.info.findings, removing, true));
    for (const note of item.result.notes) li.append(el("div", { class: "item-state" }, note));
  } else if (item.status === "error") {
    li.append(el("div", { class: "item-state error" }, `Not cleaned. ${item.error}`));
    li.append(el("div", { class: "item-state" }, "Your original is unchanged."));
  }
  if (item.status === "done") saveActions(item, li);
  if (item.converting != null) {
    li.append(el("div", { class: "item-state converting-label" }, `Converting to MP4… ${Math.round(item.converting * 100)}%`));
    const bar = el("div", { class: "progress saving converting" }, el("div"));
    bar.firstChild.style.width = `${Math.round(item.converting * 100)}%`;
    li.append(bar);
  } else if (item.convertError) {
    li.append(el("div", { class: "item-state error" }, `Not converted. ${item.convertError}`));
  } else if (canConvert(item) && (item.status === "ready" || item.status === "done")) {
    const btn = el("button", { class: "secondary", type: "button", onclick: () => convertItem(item), disabled: state.busy }, "Convert to MP4");
    const row = li.querySelector(".item-actions");
    if (row) row.append(btn); else li.append(el("div", { class: "item-actions" }, btn));
  }
  return li;
}

function render() {
  const has = state.items.length > 0;
  $("#start").hidden = has;
  $("#work").hidden = !has;
  for (const b of document.querySelectorAll(".profiles button")) {
    b.setAttribute("aria-checked", String(b.dataset.profile === state.profile));
    b.disabled = state.busy;
  }
  $("#profile-says").textContent = SAYS[state.profile];

  // Keep open/closed detail panels as they were.
  const open = new Set([...document.querySelectorAll(".item")].filter((li) => li.querySelector("details[open]")).map((li) => li.dataset.id));
  $("#list").replaceChildren(...state.items.map(itemView));
  for (const li of document.querySelectorAll(".item")) if (open.has(li.dataset.id)) li.querySelector("details")?.setAttribute("open", "");

  const ready = state.items.filter((i) => i.status === "ready" && toRemove(i).length).length;
  const done = state.items.filter((i) => i.status === "done");
  const go = $("#go");
  go.hidden = !ready && done.length > 0 && !state.busy;
  go.disabled = !ready || state.busy || state.items.some((i) => i.status === "reading");
  go.textContent = state.busy ? "Cleaning…" : ready === 1 ? "Clean 1 video" : ready ? `Clean ${ready} videos` : "Clean";
  const saveAll = $("#save-all");
  saveAll.hidden = done.length < 2 || state.busy;
  saveAll.textContent = `Save all ${done.length}`;
  $("#clear").disabled = state.busy;
  const convertible = state.items.filter((i) => canConvert(i) && i.convertError == null).length;
  const convAll = $("#convert-all");
  const converting = state.items.some((i) => i.converting != null);
  convAll.hidden = convertible < 2 && !converting;
  convAll.disabled = state.busy || converting;
  convAll.textContent = converting ? "Converting…" : `Convert all ${convertible} to MP4`;
}

// ---------------------------------------------------------------- wiring

$("#pick").addEventListener("change", (e) => {
  if (e.target.files.length) addFiles(e.target.files);
  e.target.value = "";
});
for (const b of document.querySelectorAll(".profiles button")) {
  b.addEventListener("click", () => {
    if (state.busy || state.profile === b.dataset.profile) return;
    state.profile = b.dataset.profile;
    localStorage.setItem("clarity-profile", state.profile);
    resetResults();
    render();
  });
}
$("#go").addEventListener("click", cleanAll);
$("#convert-all").addEventListener("click", convertAll);
$("#save-all").addEventListener("click", () => save(state.items.filter((i) => i.status === "done")));
$("#clear").addEventListener("click", () => { state.items = []; render(); });
$("#theme").addEventListener("click", () => {
  const cur = localStorage.getItem("clarity-theme") || "system";
  localStorage.setItem("clarity-theme", THEMES[(THEMES.indexOf(cur) + 1) % THEMES.length]);
  applyTheme();
});
darkQuery.addEventListener?.("change", applyTheme);
$("#about").addEventListener("click", () => $("#about-sheet").showModal());

applyTheme();
render();

if ("serviceWorker" in navigator && isSecureContext && !androidApp()) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}

// For the tests.
window.__clarity = { state, addFiles, cleanAll, render };
