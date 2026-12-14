// Clarity for phones: the cleaning engine.
//
// Reads an MP4 / MOV / 3GP video (the formats phones record; MKV and WebM are handled in mkv.js), finds the details stored inside it
// (location, device, owner, dates, titles) and writes a copy without the ones the chosen profile
// removes. The picture and sound are never decoded or re-encoded: the new file is the original's
// bytes with the metadata rewritten, so it plays exactly as before.
//
// How the copy is made, and why it is safe:
// - The index ("moov") is rebuilt without the removed details, then padded back to its original
//   length with an empty "free" box. Every other byte of the file keeps its position, so the
//   pointers from the index into the picture and sound stay correct without being touched.
// - Details stored outside the index (an XMP packet, a timed-metadata track's samples) are
//   overwritten with zeros in place, so they are gone, not just hidden.
// - The copy is assembled from slices of the original File, so even a large video isn't loaded
//   into memory. The original is never changed.
//
// No DOM, no network: this module runs the same in the browser and in Node (for the tests).

import { analyzeMkv, cleanMkv, isMatroska } from "./mkv.js";

export const PROFILES = {
  private: {
    title: "Private",
    remove: ["location", "device", "owner", "dates", "titles", "other"],
  },
  clean: {
    title: "Clean",
    remove: ["device", "owner", "other"],
  },
  location: {
    title: "No location",
    remove: ["location"],
  },
};

export const CATEGORY_LABEL = {
  location: "Location",
  device: "Device",
  owner: "Owner",
  dates: "Dates",
  titles: "Titles and notes",
  other: "Other details",
};

const XMP_UUID = "be7acfcb97a942e89c71999491e3afac";
const TEXT = new TextDecoder("utf-8", { fatal: false });

// ------------------------------------------------------------------------------------------------
// Byte helpers

const u32 = (b, o) => ((b[o] << 24) >>> 0) + (b[o + 1] << 16) + (b[o + 2] << 8) + b[o + 3];
const u64 = (b, o) => u32(b, o) * 4294967296 + u32(b, o + 4);
const fourcc = (b, o) => String.fromCharCode(b[o], b[o + 1], b[o + 2], b[o + 3]);
const isFourcc = (b, o) => {
  for (let i = 0; i < 4; i++) {
    const c = b[o + i];
    if (c === undefined || (c < 0x20 && c !== 0) || (c > 0x7e && c !== 0xa9)) return false;
  }
  return true;
};

function put32(b, o, v) {
  b[o] = (v >>> 24) & 255; b[o + 1] = (v >>> 16) & 255; b[o + 2] = (v >>> 8) & 255; b[o + 3] = v & 255;
}

function box(type, ...parts) {
  const len = 8 + parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(len);
  put32(out, 0, len);
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i) & 255;
  let o = 8;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

export function freeBox(len) {
  if (len === 0) return new Uint8Array(0);
  if (len < 8) throw new Error("internal: padding smaller than a box");
  const out = new Uint8Array(len);
  put32(out, 0, len);
  out.set([0x66, 0x72, 0x65, 0x65], 4); // "free"
  return out;
}

function concat(parts) {
  const len = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(len);
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

async function read(blob, start, len) {
  return new Uint8Array(await blob.slice(start, start + len).arrayBuffer());
}

// ------------------------------------------------------------------------------------------------
// Parsing

class FormatError extends Error {}

/** Top-level boxes of the file, read header by header so the video data is never loaded. */
async function topLevel(blob) {
  const boxes = [];
  let pos = 0;
  const size = blob.size;
  while (pos + 8 <= size) {
    const h = await read(blob, pos, 16);
    let len = u32(h, 0);
    const type = fourcc(h, 4);
    let hdr = 8;
    if (len === 1) { len = u64(h, 8); hdr = 16; }
    else if (len === 0) len = size - pos;
    if (!isFourcc(h, 4) || len < hdr) throw new FormatError("not an MP4 or MOV file");
    if (pos + len > size) {
      boxes.push({ type, start: pos, end: size, hdr, truncated: true });
      break;
    }
    boxes.push({ type, start: pos, end: pos + len, hdr });
    pos += len;
  }
  if (!boxes.length || !["ftyp", "moov", "mdat", "wide", "free", "skip", "uuid"].includes(boxes[0].type)) {
    throw new FormatError("not an MP4 or MOV file");
  }
  return boxes;
}

const CONTAINERS = new Set(["moov", "trak", "mdia", "minf", "edts", "udta", "dinf", "stbl", "tref", "ilst"]);

/** Parse the boxes inside buf[start, end) into a tree. */
function children(buf, start, end, parent) {
  const out = [];
  let pos = start;
  while (pos + 8 <= end) {
    let len = u32(buf, pos);
    let hdr = 8;
    if (len === 1) { len = u64(buf, pos + 8); hdr = 16; }
    else if (len === 0) len = end - pos;
    // QuickTime allows a 32-bit zero terminator at the end of a udta.
    // Items in an Apple 'ilst' are named by a 4-byte key number, not letters.
    if (len < hdr || pos + len > end || (parent !== "ilst" && !isFourcc(buf, pos + 4))) {
      if (parent === "udta" || parent === "ilst") break;
      throw new FormatError("the video's index is damaged");
    }
    const node = { type: fourcc(buf, pos + 4), start: pos, end: pos + len, hdr, raw: buf.subarray(pos, pos + len) };
    let body = pos + hdr;
    if (node.type === "meta") {
      // Apple writes meta as a plain container; ISO files add 4 bytes of version and flags.
      const plain = body + 8 <= pos + len && fourcc(buf, body + 4) === "hdlr";
      node.prefix = plain ? 0 : 4;
      body += node.prefix;
      node.kids = children(buf, body, pos + len, "meta");
    } else if (parent === "ilst") {
      node.kids = children(buf, body, pos + len, "item");
    } else if (CONTAINERS.has(node.type)) {
      node.kids = children(buf, body, pos + len, node.type);
    }
    out.push(node);
    pos += len;
  }
  return out;
}

const find = (nodes, type) => nodes && nodes.find((n) => n.type === type);
const path = (node, ...types) => types.reduce((n, t) => n && find(n.kids, t), node);

// ------------------------------------------------------------------------------------------------
// What each kind of detail is

const UDTA_CATEGORY = {
  "©xyz": "location", loci: "location", "xyz ": "location",
  "©mak": "device", "©mod": "device", "©swr": "device", "©too": "device", "©enc": "device", manu: "device",
  modl: "device", smta: "device", SDLN: "device", smrd: "device", svss: "device", FIRM: "device", LENS: "device",
  CAME: "device", SETT: "device", MUID: "device", HMMT: "device", BCID: "device", GUMI: "device", "©fmt": "device",
  "©aut": "owner", "©ART": "owner", auth: "owner", "©cpy": "owner", cprt: "owner", perf: "owner", "©com": "owner",
  "©prd": "owner", "©dir": "owner", "©wrt": "owner", "©src": "owner", "©prf": "owner", aART: "owner",
  "©day": "dates", date: "dates", yrrc: "dates",
  "©nam": "titles", titl: "titles", "©cmt": "titles", dscp: "titles", "©des": "titles", desc: "titles",
  "©inf": "titles", kywd: "titles", "©key": "titles", gnre: "titles", "©gen": "titles", "©alb": "titles",
  albm: "titles", rtng: "titles", clsf: "titles", ldes: "titles",
};

// Apple and Android write "keys" like com.apple.quicktime.model; judge them by what follows the prefix.
function keyTail(name) {
  return name.replace(/^(com\.apple\.quicktime\.|com\.apple\.photos\.|com\.android\.|mdta\.)/i, "");
}

function keyCategory(name) {
  const n = keyTail(name).toLowerCase();
  if (n.includes("location") || n.includes("gps") || n.includes("iso6709")) return "location";
  if (/^(make|model|software|manufacturer|version|firmware|serial|lens|camera|device|encoder|capture)/.test(n)
      || name.toLowerCase().startsWith("com.android.")) return "device";
  if (/^(author|artist|copyright|owner|publisher|producer|director|user)/.test(n)) return "owner";
  if (/(date|creation_time|^year)/.test(n)) return "dates";
  if (/^(title|displayname|description|comment|keywords|information|genre|album|rating|collection)/.test(n)) return "titles";
  return "other";
}

const KEY_LABEL = {
  make: "Make", model: "Model", software: "Software", creationdate: "Recorded", title: "Title",
  displayname: "Title", description: "Description", comment: "Comment", keywords: "Keywords", author: "Author",
  artist: "Artist", copyright: "Copyright", encoder: "Software",
};

const LABEL_FOR_KEY = (name) => {
  if (keyCategory(name) === "location") return "Location";
  const tail = keyTail(name);
  return KEY_LABEL[tail.toLowerCase()] || tail.replace(/[._]/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2").replace(/^./, (c) => c.toUpperCase());
};

/** Text value of a udta child, where it's a simple QuickTime string. */
function udtaText(node) {
  const b = node.raw;
  const body = node.hdr;
  if (node.type.startsWith("©") && b.length >= body + 4) {
    const len = (b[body] << 8) | b[body + 1];
    if (len > 0 && body + 4 + len <= b.length) return TEXT.decode(b.subarray(body + 4, body + 4 + len));
  }
  // iTunes-style item: a 'data' box inside.
  const data = node.kids && find(node.kids, "data");
  if (data && data.raw.length > 16) return TEXT.decode(data.raw.subarray(16));
  return null;
}

function itemValue(item) {
  const data = find(item.kids, "data");
  if (!data || data.raw.length < 16) return null;
  const kind = u32(data.raw, 8) & 0xffffff;
  const v = data.raw.subarray(16);
  if (kind === 1 || kind === 2) return TEXT.decode(v);
  return null;
}

/** Parse the Apple 'keys' box: [{name, start, end}] in index order (1-based in ilst). */
function parseKeys(keys) {
  const b = keys.raw;
  let pos = keys.hdr + 4;
  const count = u32(b, pos);
  pos += 4;
  const out = [];
  for (let i = 0; i < count && pos + 8 <= b.length; i++) {
    const len = u32(b, pos);
    if (len < 8 || pos + len > b.length) break;
    out.push({ name: TEXT.decode(b.subarray(pos + 8, pos + len)), raw: b.subarray(pos, pos + len) });
    pos += len;
  }
  return out;
}

const MAC_EPOCH = Date.UTC(1904, 0, 1);

function headerDates(node) {
  const b = node.raw;
  const o = node.hdr;
  const v = b[o];
  const created = v === 1 ? u64(b, o + 4) : u32(b, o + 4);
  const modified = v === 1 ? u64(b, o + 12) : u32(b, o + 8);
  return { created, modified, version: v };
}

function zeroHeaderDates(raw, hdr) {
  const b = new Uint8Array(raw);
  const v = b[hdr];
  b.fill(0, hdr + 4, hdr + 4 + (v === 1 ? 16 : 8));
  return b;
}

function handlerType(trak) {
  const hdlr = path(trak, "mdia", "hdlr");
  return hdlr ? fourcc(hdlr.raw, hdlr.hdr + 8) : "";
}

function trackId(trak) {
  const tkhd = find(trak.kids, "tkhd");
  if (!tkhd) return 0;
  const v = tkhd.raw[tkhd.hdr];
  return u32(tkhd.raw, tkhd.hdr + (v === 1 ? 20 : 12));
}

// Timed metadata tracks: Apple location/motion ('mebx'), Android motion ('camm'),
// GoPro telemetry ('gpmd'). They can hold a GPS trail.
const METADATA_HANDLERS = new Set(["meta", "camm", "gpmd"]);

// ------------------------------------------------------------------------------------------------
// Analysis

/**
 * Look inside a video. Returns {ok, error?, findings: [{category, label, value}], ...internal}.
 * findings is what the app shows: one line per detail found.
 */
export async function analyze(blob) {
  if (await isMatroska(blob)) return analyzeMkv(blob);
  let top;
  try {
    top = await topLevel(blob);
  } catch (e) {
    return { ok: false, error: e instanceof FormatError ? "Not a video this can clean (MP4, MOV, 3GP, MKV or WebM only)." : String(e) };
  }
  const moovBox = top.find((b) => b.type === "moov");
  if (!moovBox || moovBox.truncated) {
    return { ok: false, error: "This video is incomplete or damaged, so it can't be cleaned safely." };
  }
  if (moovBox.end - moovBox.start > 256 * 1024 * 1024) return { ok: false, error: "This video's index is too large." };
  const buf = await read(blob, moovBox.start, moovBox.end - moovBox.start);
  let moov;
  try {
    moov = { type: "moov", start: 0, end: buf.length, hdr: moovBox.hdr, raw: buf, kids: children(buf, moovBox.hdr, buf.length, "moov") };
  } catch (e) {
    return { ok: false, error: "This video's index is damaged, so it can't be cleaned safely." };
  }

  const findings = [];
  const add = (category, label, value = null) => findings.push({ category, label, value });

  // Dates in the headers
  const mvhd = find(moov.kids, "mvhd");
  let created = 0;
  if (mvhd) {
    created = headerDates(mvhd).created;
  }
  const traks = moov.kids.filter((n) => n.type === "trak");
  const anyDate = created || traks.some((t) => {
    const tk = find(t.kids, "tkhd");
    const md = path(t, "mdia", "mdhd");
    return (tk && headerDates(tk).created) || (md && headerDates(md).created);
  });
  if (anyDate) {
    const when = created ? new Date(MAC_EPOCH + created * 1000) : null;
    add("dates", "Recorded", when && !isNaN(when) ? when.toISOString() : null);
  }

  // udta / meta (Apple keys, iTunes-style ilst) at movie and track level
  const scanUdta = (udta, where) => {
    for (const c of udta.kids || []) {
      if (c.type === "meta") { scanMeta(c, where); continue; }
      if (c.type === "XMP_") { scanXmp(c.raw.subarray(c.hdr)); continue; }
      if (c.type === "free" || c.type === "skip") continue;
      const cat = UDTA_CATEGORY[c.type] || "other";
      add(cat, UDTA_LABEL[c.type] || CATEGORY_LABEL[cat], udtaText(c));
    }
  };
  const scanMeta = (meta) => {
    const keys = find(meta.kids, "keys");
    const ilst = find(meta.kids, "ilst");
    const names = keys ? parseKeys(keys).map((k) => k.name) : null;
    for (const item of (ilst && ilst.kids) || []) {
      if (names) {
        const idx = u32(item.raw, 4);
        const name = names[idx - 1] || "";
        const cat = keyCategory(name);
        add(cat, LABEL_FOR_KEY(name), itemValue(item));
      } else {
        const cat = UDTA_CATEGORY[item.type] || "other";
        add(cat, UDTA_LABEL[item.type] || CATEGORY_LABEL[cat], itemValue(item));
      }
    }
    const xml = find(meta.kids, "xml ");
    if (xml) scanXmp(xml.raw.subarray(xml.hdr + 4));
  };
  const scanXmp = (bytes) => {
    const text = TEXT.decode(bytes);
    if (/GPS(Latitude|Longitude|Altitude)|exif:GPS/.test(text)) add("location", "Location (XMP)");
    add("other", "XMP details");
  };

  const udta = find(moov.kids, "udta");
  if (udta) scanUdta(udta, "movie");
  const meta = find(moov.kids, "meta");
  if (meta) scanMeta(meta, "movie");
  for (const t of traks) {
    const tu = find(t.kids, "udta");
    if (tu) scanUdta(tu, "track");
    const tm = find(t.kids, "meta");
    if (tm) scanMeta(tm, "track");
    if (METADATA_HANDLERS.has(handlerType(t))) add("location", "Location or motion track");
  }
  for (const b of top) {
    if (b.type === "uuid") {
      const h = await read(blob, b.start + b.hdr, 16);
      if ([...h].map((x) => x.toString(16).padStart(2, "0")).join("") === XMP_UUID) {
        scanXmp(await read(blob, b.start + b.hdr + 16, Math.min(b.end - b.start - b.hdr - 16, 1 << 20)));
      }
    } else if (b.type === "udta" || b.type === "meta") {
      add("other", "Other details");
    }
  }

  return { ok: true, findings: dedupe(findings), top, moovBox, moov, size: blob.size };
}

const UDTA_LABEL = {
  "©xyz": "Location", loci: "Location", "©mak": "Make", "©mod": "Model", "©swr": "Software", "©too": "Software",
  "©enc": "Software", manu: "Make", modl: "Model", smta: "Samsung camera details", FIRM: "Firmware",
  LENS: "Lens", CAME: "Camera serial", "©aut": "Author", "©ART": "Artist", auth: "Author", "©cpy": "Copyright",
  cprt: "Copyright", "©day": "Date", date: "Date", "©nam": "Title", titl: "Title", "©cmt": "Comment",
  dscp: "Description", "©des": "Description", kywd: "Keywords", "©key": "Keywords",
};

function dedupe(findings) {
  const seen = new Set();
  return findings.filter((f) => {
    const k = `${f.category}|${f.label}|${f.value ?? ""}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/** Group findings by category, in a fixed order, for display. */
export function summarize(findings) {
  const order = ["location", "device", "owner", "dates", "titles", "other"];
  return order
    .map((c) => ({ category: c, label: CATEGORY_LABEL[c], items: findings.filter((f) => f.category === c) }))
    .filter((g) => g.items.length);
}

// ------------------------------------------------------------------------------------------------
// Cleaning

function serialize(node) {
  // Rebuild a node whose children may have changed. Leaves are copied verbatim.
  if (!node.kids || node.untouched) return node.raw;
  const prefix = node.type === "meta" ? node.raw.subarray(node.hdr, node.hdr + (node.prefix || 0)) : new Uint8Array(0);
  return box(node.type, prefix, ...node.kids.map(serialize));
}

/** Byte ranges of every sample of a track, from its sample tables. */
export function sampleRanges(trak) {
  const stbl = path(trak, "mdia", "minf", "stbl");
  if (!stbl) return [];
  const stco = find(stbl.kids, "stco");
  const co64 = find(stbl.kids, "co64");
  const stsc = find(stbl.kids, "stsc");
  const stsz = find(stbl.kids, "stsz");
  const stz2 = find(stbl.kids, "stz2");
  if (!(stco || co64) || !stsc || !(stsz || stz2)) return [];

  const offsets = [];
  if (stco) {
    const b = stco.raw, n = u32(b, stco.hdr + 4);
    for (let i = 0; i < n; i++) offsets.push(u32(b, stco.hdr + 8 + i * 4));
  } else {
    const b = co64.raw, n = u32(b, co64.hdr + 4);
    for (let i = 0; i < n; i++) offsets.push(u64(b, co64.hdr + 8 + i * 8));
  }
  let sizeOf;
  if (stsz) {
    const b = stsz.raw, fixed = u32(b, stsz.hdr + 4);
    sizeOf = fixed ? () => fixed : (i) => u32(b, stsz.hdr + 12 + i * 4);
  } else {
    const b = stz2.raw, bits = b[stz2.hdr + 7], base = stz2.hdr + 12;
    sizeOf = (i) => bits === 16 ? (b[base + i * 2] << 8) | b[base + i * 2 + 1]
      : bits === 8 ? b[base + i] : (i % 2 ? b[base + (i >> 1)] & 15 : b[base + (i >> 1)] >> 4);
  }
  const sb = stsc.raw, entries = u32(sb, stsc.hdr + 4);
  const runs = [];
  for (let i = 0; i < entries; i++) {
    runs.push({ first: u32(sb, stsc.hdr + 8 + i * 12), per: u32(sb, stsc.hdr + 12 + i * 12) });
  }
  const ranges = [];
  let sample = 0;
  for (let r = 0; r < runs.length; r++) {
    const last = r + 1 < runs.length ? runs[r + 1].first - 1 : offsets.length;
    for (let c = runs[r].first; c <= last; c++) {
      let len = 0;
      for (let k = 0; k < runs[r].per; k++) len += sizeOf(sample++);
      if (len) ranges.push([offsets[c - 1], offsets[c - 1] + len]);
    }
  }
  return mergeRanges(ranges);
}

function mergeRanges(ranges) {
  ranges.sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const r of ranges) {
    const last = out[out.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else out.push([r[0], r[1]]);
  }
  return out;
}

const overlaps = (a, b) => {
  let i = 0, j = 0;
  while (i < a.length && j < b.length) {
    if (a[i][1] <= b[j][0]) i++;
    else if (b[j][1] <= a[i][0]) j++;
    else return true;
  }
  return false;
};

/**
 * Make a cleaned copy. Returns {blob, removed: [findings], kept: [findings], notes: []}.
 * `profile` is a key of PROFILES. Throws if the video can't be cleaned safely.
 */
export async function clean(blob, profile, info = null) {
  info = info || (await analyze(blob));
  if (!info.ok) throw new Error(info.error);
  const drop = new Set(PROFILES[profile].remove);
  if (info.kind === "mkv") return cleanMkv(blob, drop, info);
  const { moov, moovBox, top } = info;
  const notes = [];
  const zeroRanges = [];

  const cleanUdta = (udta) => {
    udta.kids = (udta.kids || []).filter((c) => {
      if (c.type === "meta") { cleanMeta(c); return c.kids.some((k) => k.type === "ilst" && k.kids.length); }
      if (c.type === "XMP_") return !(drop.has("other") || (drop.has("location") && hasGps(c.raw)));
      if (c.type === "free" || c.type === "skip") return false;
      return !drop.has(UDTA_CATEGORY[c.type] || "other");
    });
  };
  const cleanMeta = (meta) => {
    const keys = find(meta.kids, "keys");
    const ilst = find(meta.kids, "ilst");
    if (ilst && keys) {
      const entries = parseKeys(keys);
      const keepIdx = new Set();
      ilst.kids = ilst.kids.filter((item) => {
        const idx = u32(item.raw, 4);
        const name = entries[idx - 1] ? entries[idx - 1].name : "";
        const keep = !drop.has(keyCategory(name));
        if (keep) keepIdx.add(idx);
        return keep;
      });
      // Rebuild 'keys' with only the keys still used, and renumber the items to match.
      const used = [...keepIdx].sort((a, b) => a - b);
      const renumber = new Map(used.map((old, i) => [old, i + 1]));
      const head = new Uint8Array(8);
      head.set(keys.raw.subarray(keys.hdr, keys.hdr + 4), 0);
      put32(head, 4, used.length);
      keys.kids = null;
      keys.raw = box("keys", head, ...used.map((i) => entries[i - 1].raw));
      ilst.kids = ilst.kids.map((item) => {
        const copy = new Uint8Array(item.raw);
        put32(copy, 4, renumber.get(u32(item.raw, 4)));
        return { ...item, raw: copy, untouched: true };
      });
    } else if (ilst) {
      ilst.kids = ilst.kids.filter((item) => !drop.has(UDTA_CATEGORY[item.type] || "other"));
    }
    meta.kids = meta.kids.filter((k) => {
      if (k.type === "xml ") return !(drop.has("other") || (drop.has("location") && hasGps(k.raw)));
      return true;
    });
  };
  const hasGps = (raw) => /GPS(Latitude|Longitude|Altitude)|exif:GPS/.test(TEXT.decode(raw));
  const emptyMeta = (m) => !m.kids.some((k) => (k.type === "ilst" && k.kids.length) || k.type === "xml ");

  // Movie and track headers: dates
  const touchDates = (node) => {
    if (!node) return;
    node.raw = zeroHeaderDates(node.raw, node.hdr);
  };

  const traks = moov.kids.filter((n) => n.type === "trak");
  const removedTracks = [];
  if (drop.has("location")) {
    for (const t of traks) {
      if (METADATA_HANDLERS.has(handlerType(t))) removedTracks.push(t);
    }
  }
  if (removedTracks.length) {
    const keptRanges = mergeRanges(traks.filter((t) => !removedTracks.includes(t)).flatMap(sampleRanges));
    for (const t of removedTracks) {
      const r = sampleRanges(t);
      if (overlaps(r, keptRanges)) {
        notes.push("A metadata track shares space with the picture, so its index entry was removed but its data left in place.");
      } else {
        zeroRanges.push(...r.map(([a, b]) => [moovBox.start <= a && a < moovBox.end ? -1 : a, b]).filter((x) => x[0] >= 0));
      }
    }
    const gone = new Set(removedTracks.map(trackId));
    moov.kids = moov.kids.filter((n) => !removedTracks.includes(n));
    // Drop references to the removed tracks from the tracks that stay.
    for (const t of moov.kids.filter((n) => n.type === "trak")) {
      const tref = find(t.kids, "tref");
      if (!tref) continue;
      tref.kids = tref.kids.map((ref) => {
        const ids = [];
        for (let o = ref.hdr; o + 4 <= ref.raw.length; o += 4) ids.push(u32(ref.raw, o));
        const keep = ids.filter((id) => !gone.has(id));
        if (keep.length === ids.length) return ref;
        const body = new Uint8Array(keep.length * 4);
        keep.forEach((id, i) => put32(body, i * 4, id));
        return { ...ref, raw: box(ref.type, body), kids: null };
      }).filter((ref) => ref.raw.length > 8);
      if (!tref.kids.length) t.kids = t.kids.filter((k) => k !== tref);
    }
  }

  for (const n of [moov, ...moov.kids.filter((x) => x.type === "trak")]) {
    const udta = find(n.kids, "udta");
    if (udta) {
      cleanUdta(udta);
      if (!udta.kids.length) n.kids = n.kids.filter((k) => k !== udta);
    }
    const meta = find(n.kids, "meta");
    if (meta) {
      cleanMeta(meta);
      if (emptyMeta(meta)) n.kids = n.kids.filter((k) => k !== meta);
    }
    if (drop.has("dates")) {
      touchDates(find(n.kids, "mvhd"));
      touchDates(find(n.kids, "tkhd"));
      touchDates(path(n, "mdia", "mdhd"));
    }
  }

  const newMoov = serialize(moov);
  const oldLen = moovBox.end - moovBox.start;
  if (newMoov.length > oldLen) throw new Error("internal: the cleaned index grew");
  const patches = [{ start: moovBox.start, bytes: concat([newMoov, freeBox(oldLen - newMoov.length)]) }];

  // Top-level boxes outside the index: XMP packets and stray metadata
  for (const b of top) {
    let remove = false;
    if (b.type === "uuid") {
      const h = await read(blob, b.start + b.hdr, 16);
      if ([...h].map((x) => x.toString(16).padStart(2, "0")).join("") === XMP_UUID) {
        const body = await read(blob, b.start + b.hdr + 16, Math.min(b.end - b.start - b.hdr - 16, 1 << 20));
        remove = drop.has("other") || (drop.has("location") && hasGps(body));
      }
    } else if (b.type === "udta" || b.type === "meta") {
      remove = drop.has("other");
    }
    if (remove) {
      if (b.end - b.start > 64 * 1024 * 1024) throw new Error("internal: unexpectedly large metadata box");
      const len = b.end - b.start;
      const bytes = b.hdr === 16 ? freeBox16(len) : freeBox(len);
      patches.push({ start: b.start, bytes });
    }
  }
  for (const [a, z] of mergeRanges(zeroRanges)) {
    if (z - a > 256 * 1024 * 1024) throw new Error("internal: unexpectedly large metadata track");
    patches.push({ start: a, bytes: new Uint8Array(z - a) });
  }

  const out = applyPatches(blob, patches);
  const after = await analyze(out);
  const verdict = verify(info, after, drop, out, blob);
  if (!verdict.ok) throw new Error(verdict.reason);
  const removed = info.findings.filter((f) => drop.has(f.category));
  return { blob: out, removed, kept: after.findings, notes };
}

function freeBox16(len) {
  const out = new Uint8Array(len);
  put32(out, 0, 1);
  out.set([0x66, 0x72, 0x65, 0x65], 4);
  put32(out, 8, Math.floor(len / 4294967296));
  put32(out, 12, len >>> 0);
  return out;
}

function applyPatches(blob, patches) {
  patches.sort((a, b) => a.start - b.start);
  const parts = [];
  const plan = [];   // the same copy as a recipe: ranges of the original and new bytes, for saving on the phone
  let pos = 0;
  for (const p of patches) {
    if (p.start < pos) throw new Error("internal: overlapping changes");
    if (p.start > pos) { parts.push(blob.slice(pos, p.start)); plan.push({ from: pos, to: p.start }); }
    parts.push(p.bytes);
    plan.push({ bytes: p.bytes });
    pos = p.start + p.bytes.length;
  }
  if (pos < blob.size) { parts.push(blob.slice(pos)); plan.push({ from: pos, to: blob.size }); }
  const out = new Blob(parts, { type: blob.type || "video/mp4" });
  out.plan = plan;
  return out;
}

/** Check the copy before anyone sees it: same size, same picture and sound tables, nothing left. */
function verify(before, after, drop, out, orig) {
  if (!after.ok) return { ok: false, reason: "The cleaned copy didn't read back correctly, so it wasn't kept." };
  if (out.size !== orig.size) return { ok: false, reason: "The cleaned copy came out the wrong size." };
  const left = after.findings.filter((f) => drop.has(f.category));
  if (left.length) return { ok: false, reason: `Couldn't remove: ${left.map((f) => f.label).join(", ")}.` };
  const tables = (info) => info.moov.kids
    .filter((t) => t.type === "trak" && !METADATA_HANDLERS.has(handlerType(t)))
    .map((t) => path(t, "mdia", "minf", "stbl"));
  const a = tables(before), b = tables(after);
  const same = (x, y) => {
    if (!x || !y) return x === y;
    if (x.raw.length !== y.raw.length) return false;
    for (let i = 0; i < x.raw.length; i++) if (x.raw[i] !== y.raw[i]) return false;
    return true;
  };
  if (a.length !== b.length || a.some((x, i) => !same(x, b[i]))) {
    return { ok: false, reason: "The picture or sound index changed, so the copy wasn't kept." };
  }
  if (before.moovBox.start !== after.moovBox.start) return { ok: false, reason: "The copy's layout changed." };
  return { ok: true };
}

/** A file name for the copy: the original name, unchanged, so it reads the same wherever it goes. */
export function outputName(name) {
  return name;
}
