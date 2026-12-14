// Android app only: adds the Names screen beside Clean, and keeps the phone's bars matching the theme.
// The Clean screen is the phone web app itself.
(() => {
  const A = window.ClarityAndroid;
  if (!A) return;
  const $ = (s) => document.querySelector(s);
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else if (v === true) n.setAttribute(k, "");
      else if (v !== false && v != null) n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  };

  // ------------------------------------------------------------ talking to the app
  let seq = 0;
  const waiting = new Map();
  window.__clarityNative = (id, json) => {
    const done = waiting.get(id);
    waiting.delete(id);
    if (done) done(JSON.parse(json));
  };
  const progress = new Map();
  window.__clarityProgress = (id, fraction) => progress.get(id)?.(fraction);
  const call = (method, arg = {}, onProgress = null) => new Promise((resolve) => {
    const id = String(++seq);
    waiting.set(id, (r) => { progress.delete(id); resolve(r); });
    if (onProgress) progress.set(id, onProgress);
    A.run(method, JSON.stringify(arg), id);
  });
  // The Clean screen saves through the app with this.
  window.__clarityCall = call;

  // ------------------------------------------------------------ theme and bars
  const syncBars = () => A.setDark(document.documentElement.dataset.theme === "dark");
  new MutationObserver(syncBars).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // ------------------------------------------------------------ screens
  document.body.classList.add("android");
  const cleanMain = document.querySelector("main");
  const tabs = el("div", { class: "tabs", role: "tablist", "aria-label": "Screens" },
    el("button", { type: "button", role: "tab", "data-tab": "clean" }, "Clean"),
    el("button", { type: "button", role: "tab", "data-tab": "names" }, "Names"));
  $(".bar").after(tabs);

  const names = el("main", { id: "names", hidden: true },
    el("section", { id: "n-start", class: "start" },
      el("button", { id: "n-pick", class: "primary big", type: "button" }, "Choose a folder")),
    el("section", { id: "n-work", hidden: true },
      el("div", { class: "folder-row" },
        el("div", { id: "n-folder", class: "folder-name" }),
        el("button", { id: "n-change", class: "secondary small", type: "button" }, "Change")),
      el("label", { class: "switch-row" },
        el("span", {}, "Sort into Movies and Shows folders"),
        el("input", { id: "n-arrange", type: "checkbox", role: "switch" })),
      el("div", { id: "n-status", class: "n-status", "aria-live": "polite" }),
      el("ul", { id: "n-list", class: "list" }),
      el("details", { id: "n-left", class: "left", hidden: true },
        el("summary", {}, el("span", { id: "n-left-title" }), chevron()),
        el("ul", { id: "n-left-list", class: "left-list" })),
      el("div", { class: "actions" },
        el("button", { id: "n-go", class: "primary", type: "button" }, "Rename"),
        el("button", { id: "n-undo", class: "secondary", type: "button", hidden: true }, "Undo"))));
  cleanMain.after(names);

  function chevron() {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", "chev");
    svg.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", "M6 9l6 6 6-6");
    svg.append(p);
    return svg;
  }

  function showTab(tab) {
    localStorage.setItem("clarity-tab", tab);
    for (const b of tabs.querySelectorAll("button")) b.setAttribute("aria-selected", String(b.dataset.tab === tab));
    cleanMain.hidden = tab !== "clean";
    names.hidden = tab !== "names";
    if (tab === "names" && !n.loaded) refresh();
  }
  for (const b of tabs.querySelectorAll("button")) b.addEventListener("click", () => showTab(b.dataset.tab));

  // ------------------------------------------------------------ about sheet
  const sheet = $("#about-sheet form");
  for (const h of sheet.querySelectorAll("h3")) {
    if (/home screen/i.test(h.textContent)) { h.nextElementSibling?.remove(); h.remove(); }
  }
  const good = [...sheet.querySelectorAll("h3")].find((h) => /good to know/i.test(h.textContent));
  const namesHelp = [
    el("h3", {}, "Names"),
    el("p", {}, "Names movies as Title (Year) and episodes as Show - S01E02, using what the file and folder names already say. Nothing is looked up online."),
    el("p", {}, "You see every new name before anything changes. Undo puts the last renaming back, folders and all."),
    el("h3", {}, "Saving"),
    el("p", {}, "Cleaned videos are saved to Movies › Clarity on this phone."),
  ];
  if (good) good.before(...namesHelp); else sheet.querySelector("button.primary").before(...namesHelp);

  // ------------------------------------------------------------ the Names screen
  const n = { loaded: false, busy: false, folder: null, scan: null, canUndo: false, note: "", failed: [] };
  const arrange = $("#n-arrange");
  arrange.checked = localStorage.getItem("clarity-arrange") !== "false";

  const plural = (k, one, many) => (k === 1 ? `1 ${one}` : `${k} ${many}`);

  function render() {
    $("#n-start").hidden = !!n.folder;
    $("#n-work").hidden = !n.folder;
    $("#n-folder").textContent = n.folder || "";
    for (const b of [$("#n-change"), $("#n-pick"), arrange]) b.disabled = n.busy;

    const items = n.scan?.items || [];
    const left = n.scan?.skipped || [];
    let status = n.note;
    if (!status && n.busy) status = "Looking through the folder…";
    if (!status && n.scan && !items.length) status = left.length ? "Nothing here needs a new name." : "There are no videos in this folder.";
    $("#n-status").textContent = status;
    $("#n-status").classList.toggle("error", n.failed.length > 0 || !!n.scan?.error);

    const rows = [];
    for (const f of n.failed) rows.push(el("li", { class: "item" },
      el("div", { class: "item-name" }, f.from.split("/").pop()),
      el("div", { class: "item-state error" }, `Not renamed. ${f.why}`)));
    for (const it of items) {
      const to = it.to.split("/");
      const from = it.from.split("/");
      const moves = to.slice(0, -1).join("/") !== from.slice(0, -1).join("/");
      rows.push(el("li", { class: "item" },
        el("div", { class: "item-name" }, to[to.length - 1]),
        el("div", { class: "item-state" }, `Now ${from[from.length - 1]}`),
        moves ? el("div", { class: "item-state" }, `Goes to ${to.slice(0, -1).join(" › ") || n.folder}`) : null,
        it.subs ? el("div", { class: "item-state" }, it.subs === 1 ? "Its subtitles move too" : `Its ${it.subs} subtitle files move too`) : null));
    }
    $("#n-list").replaceChildren(...rows);

    $("#n-left").hidden = !left.length;
    $("#n-left-title").textContent = `Left as they are (${left.length})`;
    $("#n-left-list").replaceChildren(...left.map((s) => el("li", {},
      el("span", { class: "k" }, s.from.split("/").pop()), el("span", { class: "v" }, s.why))));

    const go = $("#n-go");
    go.hidden = !items.length;
    go.disabled = n.busy;
    go.textContent = n.busy && n.applying ? "Renaming…" : `Rename ${plural(items.length, "video", "videos")}`;
    const undo = $("#n-undo");
    undo.hidden = !n.canUndo;
    undo.disabled = n.busy;
    undo.textContent = n.busy && n.undoing ? "Putting back…" : "Undo last renaming";
  }

  async function refresh() {
    n.loaded = true;
    const st = await call("state");
    n.folder = st.folder || null;
    n.canUndo = !!st.canUndo;
    render();
    if (n.folder) await scan();
  }

  async function scan() {
    n.busy = true;
    n.scan = null;
    render();
    const r = await call("scan", { arrange: arrange.checked });
    n.busy = false;
    if (r.error) {
      n.note = r.error;
      n.scan = { error: true };
      const st = await call("state");
      n.folder = st.folder || null;
    } else {
      n.scan = r;
      n.folder = r.folder;
    }
    render();
  }

  async function pick() {
    const r = await call("pickFolder");
    if (r.cancelled) return;
    if (r.error) { n.note = r.error; render(); return; }
    n.folder = r.folder;
    n.note = "";
    n.failed = [];
    await scan();
  }

  async function work(method, flag, says) {
    n.busy = true;
    n[flag] = true;
    n.failed = [];
    n.note = "";
    render();
    const r = await call(method);
    n.busy = false;
    n[flag] = false;
    if (r.error) n.note = r.error;
    else {
      n.failed = r.failed || [];
      n.note = says(r.done) + (n.failed.length ? ` ${plural(n.failed.length, "video wasn't", "videos weren't")}.` : "");
    }
    n.canUndo = !!(await call("state")).canUndo;
    const note = n.note;
    await scan();
    n.note = note;
    render();
  }

  $("#n-pick").addEventListener("click", pick);
  $("#n-change").addEventListener("click", pick);
  arrange.addEventListener("change", () => {
    localStorage.setItem("clarity-arrange", String(arrange.checked));
    n.note = "";
    n.failed = [];
    scan();
  });
  $("#n-go").addEventListener("click", () => work("apply", "applying", (k) => `Renamed ${plural(k, "video", "videos")}.`));
  $("#n-undo").addEventListener("click", () => work("undo", "undoing", (k) => `Put back ${plural(k, "file", "files")}.`));

  showTab(localStorage.getItem("clarity-tab") === "names" ? "names" : "clean");
  syncBars();
})();
