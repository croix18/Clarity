// Clarity for phones: the MKV and WebM part of the cleaning engine.
//
// Matroska files keep their details in a few small sections near the start or end of the file:
// the segment info (title, date, the programs that wrote it), track names, tags and attachments.
// A detail is removed by turning its element into an EBML "Void" element of exactly the same
// length, with its bytes zeroed. Nothing moves, so every pointer in the file (the seek index, the
// cues, the clusters) stays correct, and the picture and sound bytes are never touched.
//
// No DOM, no network: this module runs the same in the browser and in Node (for the tests).

const TEXT = new TextDecoder("utf-8", { fatal: false });
const LIMIT = 64 * 1024 * 1024;

// Element IDs, with their length marker, as numbers.
export const ID = {
  EBML: 0x1a45dfa3, DocType: 0x4282, Segment: 0x18538067,
  SeekHead: 0x114d9b74, Info: 0x1549a966, Tracks: 0x1654ae6b, Cluster: 0x1f43b675, Cues: 0x1c53bb6b,
  Attachments: 0x1941a469, Chapters: 0x1043a770, Tags: 0x1254c367, Void: 0xec, CRC: 0xbf,
  Title: 0x7ba9, DateUTC: 0x4461, MuxingApp: 0x4d80, WritingApp: 0x5741,
  SegmentFilename: 0x7384, PrevFilename: 0x3c83b9, NextFilename: 0x3e83bb,
  TrackEntry: 0xae, TrackNumber: 0xd7, Name: 0x536e, CodecID: 0x86, CodecPrivate: 0x63a2,
  Tag: 0x7373, Targets: 0x63c0, SimpleTag: 0x67c8, TagName: 0x45a3, TagString: 0x4487, TagBinary: 0x4485,
  AttachedFile: 0x61a7, FileName: 0x466e, FileMediaType: 0x4660, FileData: 0x465c,
};
export const LEVEL1 = new Set([ID.SeekHead, ID.Info, ID.Tracks, ID.Cluster, ID.Cues, ID.Attachments, ID.Chapters, ID.Tags,
  ID.Void, ID.CRC, ID.EBML, ID.Segment]);
// Master elements whose CRC-32, if they have one, is worked out again after a change.
const MASTERS = new Set([ID.Info, ID.Tracks, ID.Tags, ID.Attachments, ID.AttachedFile, ID.TrackEntry, ID.Tag, ID.Targets, ID.SimpleTag,
  0xe0, 0xe1, 0x6d80, 0x6240, 0x5034, 0x5035, 0x6624, 0xe2, 0xe3, 0xe4, 0xe9, 0x55b0, 0x55d0, 0x7670, 0x41e4,
  0x47e7, 0x6924]);

class FormatError extends Error {}

// ------------------------------------------------------------------------------------------------
// EBML numbers

/** An element ID at o: {id, len} or null. IDs keep their length marker, as the spec writes them. */
function readId(b, o) {
  const first = b[o];
  if (first === undefined || first === 0) return null;
  const len = Math.clz32(first) - 23;   // 1 to 4
  if (len > 4 || o + len > b.length) return null;
  let id = 0;
  for (let i = 0; i < len; i++) id = id * 256 + b[o + i];
  return { id, len };
}

/** A size at o: {size, len, unknown} or null. */
export function readSize(b, o) {
  const first = b[o];
  if (first === undefined || first === 0) return null;
  const len = Math.clz32(first) - 23;   // 1 to 8
  if (o + len > b.length) return null;
  let v = first & (0xff >> len);
  let allOnes = v === (0xff >> len);
  for (let i = 1; i < len; i++) {
    v = v * 256 + b[o + i];
    if (b[o + i] !== 0xff) allOnes = false;
  }
  return { size: v, len, unknown: allOnes };
}

export function header(b, o) {
  const id = readId(b, o);
  if (!id) return null;
  const sz = readSize(b, o + id.len);
  if (!sz) return null;
  return { id: id.id, hlen: id.len + sz.len, size: sz.size, unknown: sz.unknown };
}

/** The children of an in-memory element's data, from start to end. */
export function children(b, start, end) {
  const out = [];
  let o = start;
  while (o < end) {
    const h = header(b, o);
    if (!h || h.unknown) throw new FormatError("damaged");
    const e = o + h.hlen + h.size;
    if (e > end) throw new FormatError("damaged");
    out.push({ id: h.id, start: o, data: o + h.hlen, end: e });
    o = e;
  }
  return out;
}

export const str = (b, n) => TEXT.decode(b.subarray(n.data, n.end)).replace(/\0+$/, "").trim();
export const uint = (b, n) => { let v = 0; for (let i = n.data; i < n.end; i++) v = v * 256 + b[i]; return v; };

/** A Void element exactly len bytes long, its data zeroed. */
export function voidElement(len) {
  if (len < 2) throw new Error("internal: element too short to void");
  for (let n = 1; n <= 8; n++) {
    const data = len - 1 - n;
    if (data < 0) break;
    if (data <= 2 ** (7 * n) - 2) {
      const out = new Uint8Array(len);
      out[0] = 0xec;
      let v = data;
      for (let i = n; i >= 1; i--) { out[i] = v & 0xff; v = Math.floor(v / 256); }
      out[1] |= 0x80 >> (n - 1);
      return out;
    }
  }
  throw new Error("internal: can't make a Void element that long");
}

let CRC_TABLE;
function crc32(b, start, end) {
  if (!CRC_TABLE) {
    CRC_TABLE = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
      CRC_TABLE[n] = c >>> 0;
    }
  }
  let c = 0xffffffff;
  for (let i = start; i < end; i++) c = CRC_TABLE[(c ^ b[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** Work out every CRC-32 inside an in-memory element again, deepest first. */
function fixCrcs(b, node) {
  if (!MASTERS.has(node.id)) return;
  let kids;
  try { kids = children(b, node.data, node.end); } catch { return; }
  for (const k of kids) fixCrcs(b, k);
  const first = kids[0];
  if (first && first.id === ID.CRC && first.end - first.data === 4) {
    const c = crc32(b, first.end, node.end);
    b[first.data] = c & 0xff; b[first.data + 1] = (c >>> 8) & 0xff;
    b[first.data + 2] = (c >>> 16) & 0xff; b[first.data + 3] = c >>> 24;
  }
}

// ------------------------------------------------------------------------------------------------
// Reading a large file a window at a time

const WINDOW = 1 << 20;

/**
 * Reads parts of the file. A movie can be gigabytes, so it is never read whole: the start comes in one
 * 1 MB read, and a jump elsewhere reads only the few bytes it needs.
 */
export class Reader {
  constructor(blob, windowSize = WINDOW) { this.blob = blob; this.at = 0; this.buf = new Uint8Array(0); this.reads = 0; this.window = windowSize; }
  async load(pos, len) {
    this.reads++;
    return new Uint8Array(await this.blob.slice(pos, Math.min(this.blob.size, pos + len)).arrayBuffer());
  }
  has(pos, len) { return pos >= this.at && pos + len <= this.at + this.buf.length; }
  /** len bytes at pos, kept in the 1 MB window (for reading forward through one area). */
  async bytes(pos, len) {
    if (!this.has(pos, len)) {
      this.at = pos;
      this.buf = await this.load(pos, Math.max(len, this.window));
    }
    return this.buf.subarray(pos - this.at, pos - this.at + len);
  }
  /** len bytes at pos, read on their own when they aren't in the window already. */
  async peek(pos, len) {
    if (this.has(pos, len)) return this.buf.subarray(pos - this.at, pos - this.at + len);
    return this.load(pos, len);
  }
  /** The element header at pos. wide moves the window there, for walking through a run of small elements. */
  async header(pos, wide = false) {
    const len = Math.min(12, this.blob.size - pos);
    if (len <= 0) return null;
    const b = wide ? await this.bytes(pos, len) : await this.peek(pos, len);
    return header(b, 0);
  }
}

/** Where a SeekHead says each section is, as positions in the file. */
function seekEntries(b, node, segStart) {
  const out = [];
  for (const seek of children(b, node.data, node.end)) {
    if (seek.id !== 0x4dbb) continue;
    const parts = children(b, seek.data, seek.end);
    const idNode = parts.find((p) => p.id === 0x53ab);
    const posNode = parts.find((p) => p.id === 0x53ac);
    if (!idNode || !posNode) continue;
    out.push({ id: uint(b, idNode), pos: segStart + uint(b, posNode) });
  }
  return out;
}

/**
 * The top of the file: the EBML header and the segment's own elements, without loading clusters.
 * The details sit before the first cluster, or after the last one, where the file's own index (its SeekHead)
 * points to them. So the reader walks up to the first cluster, follows the index past the clusters, and
 * walks only the short stretch after the last section the index names. Files without an index, and live
 * recordings whose lengths aren't written, are walked from end to end.
 */
export async function topLevel(blob) {
  const r = new Reader(blob);
  if (blob.size < 16) throw new FormatError("not mkv");
  await r.bytes(0, Math.min(blob.size, WINDOW));
  const h0 = await r.header(0, true);
  if (!h0 || h0.id !== ID.EBML || h0.unknown) throw new FormatError("not mkv");
  const ebml = await r.bytes(0, h0.hlen + h0.size);
  const doc = children(ebml, h0.hlen, ebml.length).find((n) => n.id === ID.DocType);
  const docType = doc ? str(ebml, doc) : "";
  if (docType !== "matroska" && docType !== "webm") throw new FormatError("not mkv");

  let pos = h0.hlen + h0.size;
  const seg = await r.header(pos, true);
  if (!seg || seg.id !== ID.Segment) throw new FormatError("not mkv");
  const segStart = pos + seg.hlen;
  const segEnd = seg.unknown ? blob.size : segStart + seg.size;
  if (segEnd > blob.size) return { docType, truncated: true, elements: [] };

  const elements = [];
  const seeks = [];
  let firstCluster = null;
  const done = (truncated) => {
    elements.sort((a, b) => a.start - b.start);
    if (firstCluster === null) firstCluster = elements.find((e) => e.id === ID.Cluster)?.start ?? null;
    return { docType, truncated, elements, reader: r, segStart, segEnd, firstCluster };
  };
  const readSeekHead = async (el) => {
    if (el.end - el.start > LIMIT) return;
    const b = await r.peek(el.start, el.end - el.start);
    try { seeks.push(...seekEntries(b, { start: 0, data: el.data - el.start, end: b.length }, segStart)); } catch { /* an unreadable index is ignored; the walk still works */ }
  };

  // Walk forward from pos. With stopAtCluster, stop at the first cluster and return its position.
  const walk = async (from, stopAtCluster) => {
    let p = from;
    while (p < segEnd) {
      if (segEnd - p < 2) break;
      const h = await r.header(p, p < WINDOW);
      if (!h) throw new FormatError("damaged");
      if (h.id === ID.EBML) break;          // a second segment follows; only the first is read
      if (h.id === ID.Cluster && stopAtCluster) return { cluster: p };
      if (h.unknown) {
        if (h.id !== ID.Cluster) throw new FormatError("damaged");
        // A live recording: the cluster's length isn't written, so walk its blocks to find its end.
        let q = p + h.hlen;
        while (q < segEnd) {
          const c = await r.header(q, true);
          if (!c || c.unknown) throw new FormatError("damaged");
          if (LEVEL1.has(c.id) && c.id !== ID.Void && c.id !== ID.CRC) break;
          q += c.hlen + c.size;
        }
        if (q > segEnd) return { truncated: true };
        elements.push({ id: h.id, start: p, data: p + h.hlen, end: q });
        p = q;
        continue;
      }
      const end = p + h.hlen + h.size;
      if (end > segEnd) return { truncated: true };
      const el = { id: h.id, start: p, data: p + h.hlen, end };
      elements.push(el);
      if (h.id === ID.SeekHead) await readSeekHead(el);
      p = end;
    }
    return {};
  };

  const front = await walk(segStart, !seg.unknown);
  if (front.truncated) return done(true);
  if (front.cluster === undefined) return done(false);
  firstCluster = front.cluster;

  // Follow the index to the sections after the clusters.
  let furthest = -1;
  const visited = new Set();
  for (let i = 0; i < seeks.length; i++) {
    const p = seeks[i].pos;
    if (p <= firstCluster || visited.has(p) || p >= segEnd) continue;
    visited.add(p);
    const h = await r.header(p);
    // An index entry that doesn't point at what it says is ignored.
    if (!h || h.unknown || h.id !== seeks[i].id || h.id === ID.Cluster || !LEVEL1.has(h.id)) continue;
    const end = p + h.hlen + h.size;
    if (end > segEnd) return done(true);
    const el = { id: h.id, start: p, data: p + h.hlen, end };
    elements.push(el);
    if (h.id === ID.SeekHead) await readSeekHead(el);
    furthest = Math.max(furthest, end);
  }
  // With nothing indexed past the clusters, walk the clusters themselves (header reads only).
  const tail = await walk(furthest > firstCluster ? furthest : firstCluster, false);
  return done(!!tail.truncated);
}

// ------------------------------------------------------------------------------------------------
// What each kind of detail is

const TECHNICAL = new Set(["BPS", "DURATION", "NUMBER_OF_FRAMES", "NUMBER_OF_BYTES", "_STATISTICS_TAGS",
  "LANGUAGE", "ENCODER_OPTIONS", "MAJOR_BRAND", "MINOR_VERSION", "COMPATIBLE_BRANDS"]);

function tagLabel(name) {
  const tail = name.replace(/^(COM\.APPLE\.QUICKTIME\.|COM\.ANDROID\.|_STATISTICS_)/i, "");
  const nice = { CREATIONDATE: "Recorded", CREATION_TIME: "Recorded", ISO6709: "Location", WRITING_APP: "Software",
    WRITING_DATE_UTC: "Written", ENCODER: "Software", ENCODED_BY: "Encoded by", DATE_RECORDED: "Recorded" };
  const t = tail.replace(/^LOCATION\./, "");
  if (nice[t]) return nice[t];
  const words = t.toLowerCase().replace(/[_.]+/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : "Tag";
}

export function tagCategory(name) {
  const n = name.toUpperCase();
  if (TECHNICAL.has(n)) return null;
  const tail = n.replace(/^(COM\.APPLE\.QUICKTIME\.|COM\.APPLE\.PHOTOS\.|COM\.ANDROID\.|_STATISTICS_)/, "");
  if (/LOCATION|GPS|ISO6709|LATITUDE|LONGITUDE|COORDINATES/.test(n)) return "location";
  if (/^(MAKE|MODEL|SOFTWARE|MANUFACTURER|FIRMWARE|SERIAL|LENS|CAMERA|DEVICE|ENCODER|ENCODED_BY|ENCODER_SETTINGS|WRITING_APP|VENDOR_ID|CAPTURE)/.test(tail)
      || n.startsWith("COM.ANDROID.")) return "device";
  if (/^(ARTIST|AUTHOR|COPYRIGHT|OWNER|PUBLISHER|PRODUCER|DIRECTOR|COMPOSER|ACTOR|WRITTEN_BY|LEAD_PERFORMER|PERFORMER|USER|LICENSE|TERMS_OF_USE|PRODUCTION_STUDIO|DISTRIBUTED_BY|ARRANGER|CONDUCTOR|LYRICIST|EMAIL|URL|ACCOMPANIMENT|CHARACTER|EDITED_BY|COPRODUCER|EXECUTIVE_PRODUCER|SOUND_ENGINEER|ART_DIRECTOR|COSTUME_DESIGNER|CHOREGRAPHER|MASTERED_BY|REMIXED_BY|PRODUCTION_DESIGNER|THANKS_TO)/.test(tail)) return "owner";
  if (/DATE|CREATION_TIME|^YEAR/.test(tail)) return "dates";
  if (/^(TITLE|SUBTITLE|DISPLAYNAME|COMMENT|DESCRIPTION|SYNOPSIS|SUMMARY|KEYWORDS|LYRICS|INFORMATION|GENRE|ALBUM|RATING|COLLECTION|MOOD|SUBJECT|PART_NUMBER|TOTAL_PARTS|ORIGINAL|SORT_WITH|CONTENT_TYPE|LAW_RATING|PURPOSE|PLAY_COUNTER|INITIAL_KEY|PERIOD|INSTRUMENTS|RECORDING_LOCATION)/.test(tail)) return "titles";
  return "other";
}

function niceDate(b, n) {
  if (n.end - n.data !== 8) return null;
  let v = 0n;
  for (let i = n.data; i < n.end; i++) v = (v << 8n) | BigInt(b[i]);
  if (v >= 1n << 63n) v -= 1n << 64n;
  const ms = Date.UTC(2001, 0, 1) + Number(v / 1000000n);
  const d = new Date(ms);
  return isNaN(d) ? null : d.toISOString();
}

// ------------------------------------------------------------------------------------------------
// Looking

/**
 * Look inside an MKV or WebM video. Returns {ok, error?, findings, ...internal} like analyze() in mp4.js.
 * Each finding has the element it lives in, so cleaning can void exactly that element.
 */
export async function analyzeMkv(blob) {
  let top;
  try {
    top = await topLevel(blob);
  } catch (e) {
    if (e instanceof FormatError && e.message === "not mkv") return { ok: false, error: "Not a video this can clean." };
    return { ok: false, error: "This video is damaged, so it can't be cleaned safely." };
  }
  if (top.truncated) return { ok: false, error: "This video is incomplete or damaged, so it can't be cleaned safely." };
  if (!top.elements.some((e) => e.id === ID.Tracks)) return { ok: false, error: "This video has no tracks, so it can't be cleaned." };

  const findings = [];
  const ops = [];          // {category, start, end, how: "void" | "zero", data}
  const loaded = [];       // level-1 elements read into memory: {node, bytes}
  const add = (category, label, value, op) => {
    findings.push({ category, label, value });
    ops.push({ category, ...op });
  };
  let tracksKey = "";
  const tagGroups = [];

  for (const el of top.elements) {
    if (el.id === ID.Info || el.id === ID.Tracks || el.id === ID.Tags) {
      if (el.end - el.start > LIMIT) return { ok: false, error: "This video's details section is too large." };
      const bytes = new Uint8Array(await blob.slice(el.start, el.end).arrayBuffer());
      const node = { id: el.id, start: 0, data: el.data - el.start, end: bytes.length };
      loaded.push({ el, bytes });
      const abs = (n) => ({ start: el.start + n.start, end: el.start + n.end, data: el.start + n.data });
      let kids;
      try { kids = children(bytes, node.data, node.end); } catch { return { ok: false, error: "This video's details are damaged, so it can't be cleaned safely." }; }

      if (el.id === ID.Info) {
        for (const k of kids) {
          if (k.id === ID.Title) add("titles", "Title", str(bytes, k), { how: "void", ...abs(k) });
          else if (k.id === ID.DateUTC) add("dates", "Recorded", niceDate(bytes, k), { how: "void", ...abs(k) });
          else if (k.id === ID.MuxingApp || k.id === ID.WritingApp) {
            const v = str(bytes, k);
            if (v) add("device", "Software", v, { how: "zero", ...abs(k) });
          } else if (k.id === ID.SegmentFilename || k.id === ID.PrevFilename || k.id === ID.NextFilename) {
            add("other", "Original file name", str(bytes, k), { how: "void", ...abs(k) });
          }
        }
      } else if (el.id === ID.Tracks) {
        for (const t of kids.filter((k) => k.id === ID.TrackEntry)) {
          const tk = children(bytes, t.data, t.end);
          for (const k of tk) {
            if (k.id === ID.Name) add("titles", "Track name", str(bytes, k), { how: "void", ...abs(k) });
            if (k.id === ID.CodecID) tracksKey += str(bytes, k) + "|";
            if (k.id === ID.CodecPrivate) tracksKey += crc32(bytes, k.data, k.end) + "|";
            if (k.id === ID.TrackNumber) tracksKey += "#" + uint(bytes, k) + "|";
          }
        }
      } else {
        const scanSimple = (s) => {
          const parts = children(bytes, s.data, s.end);
          const nameNode = parts.find((p) => p.id === ID.TagName);
          const name = nameNode ? str(bytes, nameNode) : "";
          const cat = tagCategory(name);
          if (cat) {
            const valNode = parts.find((p) => p.id === ID.TagString);
            const value = valNode ? str(bytes, valNode) : parts.some((p) => p.id === ID.TagBinary) ? "(data)" : null;
            add(cat, tagLabel(name), value, { how: "void", ...abs(s) });
          }
          for (const p of parts) if (p.id === ID.SimpleTag) scanSimple(p);
        };
        for (const tag of kids.filter((k) => k.id === ID.Tag)) {
          const simple = children(bytes, tag.data, tag.end).filter((s) => s.id === ID.SimpleTag);
          const before = ops.length;
          for (const s of simple) scanSimple(s);
          // When every tag in a group goes, the whole group goes, so no empty group is left behind.
          const tops = new Set(simple.map((s) => el.start + s.start));
          tagGroups.push({ ...abs(tag), tops, ops: ops.slice(before).filter((o) => tops.has(o.start)), allTagged: tops.size });
        }
      }
    } else if (el.id === ID.Attachments) {
      // Read the small parts of each attached file; skip over the file data itself.
      const r = top.reader;
      let p = el.data;
      while (p < el.end) {
        const h = await r.header(p);
        if (!h || h.unknown) return { ok: false, error: "This video's attachments are damaged, so it can't be cleaned safely." };
        const fileEnd = p + h.hlen + h.size;
        if (h.id === ID.AttachedFile) {
          let q = p + h.hlen, mime = "", fname = "";
          while (q < fileEnd) {
            const c = await r.header(q);
            if (!c || c.unknown) break;
            if ((c.id === ID.FileMediaType || c.id === ID.FileName) && c.size < 4096) {
              const v = TEXT.decode(await r.bytes(q + c.hlen, c.size)).replace(/\0+$/, "");
              if (c.id === ID.FileMediaType) mime = v; else fname = v;
            }
            q += c.hlen + c.size;
          }
          if (/^image\//i.test(mime)) {
            add("other", "Attached picture", fname || null, { how: "zero-void", start: p, end: fileEnd, data: p + h.hlen,
              attachments: el });
          }
        }
        p = fileEnd;
      }
    }
  }
  return { ok: true, kind: "mkv", findings: dedupe(findings), ops, loaded, top, tracksKey, tagGroups, size: blob.size };
}

function dedupe(findings) {
  const seen = new Set();
  return findings.filter((f) => {
    const k = `${f.category}|${f.label}|${f.value ?? ""}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

// ------------------------------------------------------------------------------------------------
// Cleaning

export async function cleanMkv(blob, drop, info) {
  // The changes, outermost first; a change inside one already made is covered by it.
  const chosen = info.ops.filter((o) => drop.has(o.category));
  for (const g of info.tagGroups) {
    const gone = new Set(g.ops.filter((o) => drop.has(o.category)).map((o) => o.start));
    if (g.allTagged && gone.size === g.allTagged) chosen.push({ category: "group", how: "void", start: g.start, end: g.end, data: g.data });
  }
  chosen.sort((a, b) => a.start - b.start || b.end - a.end);
  const ops = [];
  for (const o of chosen) {
    const last = ops[ops.length - 1];
    if (last && o.start < last.end) continue;
    ops.push(o);
  }

  const patches = [];
  // Info, Tracks and Tags are changed in memory as a whole, so their CRC-32s can be worked out again.
  for (const { el, bytes } of info.loaded) {
    const mine = ops.filter((o) => o.start >= el.start && o.end <= el.end);
    if (!mine.length) continue;
    const copy = new Uint8Array(bytes);
    for (const o of mine) {
      const s = o.start - el.start, e = o.end - el.start;
      if (o.how === "zero") copy.fill(0, o.data - el.start, e);
      else copy.set(voidElement(e - s), s);
    }
    fixCrcs(copy, { id: el.id, start: 0, data: el.data - el.start, end: copy.length });
    patches.push({ start: el.start, bytes: copy });
  }
  // Attached pictures are voided, and the attachments section's CRC-32, if it has one, worked out again.
  const pics = ops.filter((x) => x.how === "zero-void");
  if (pics.length) {
    const att = pics[0].attachments;
    if (att.end - att.start <= LIMIT) {
      const copy = new Uint8Array(await blob.slice(att.start, att.end).arrayBuffer());
      for (const o of pics) copy.set(voidElement(o.end - o.start), o.start - att.start);
      fixCrcs(copy, { id: ID.Attachments, start: 0, data: att.data - att.start, end: copy.length });
      patches.push({ start: att.start, bytes: copy });
    } else {
      const first = await info.top.reader.header(att.data);
      if (first && first.id === ID.CRC) throw new Error("This video's attachments are too large to change safely.");
      for (const o of pics) {
        if (o.end - o.start > LIMIT) throw new Error("An attached picture is too large to remove.");
        patches.push({ start: o.start, bytes: voidElement(o.end - o.start) });
      }
    }
  }

  const out = applyPatches(blob, patches, "video/x-matroska");
  const after = await analyzeMkv(out);
  if (!after.ok) throw new Error("The cleaned copy didn't read back correctly, so it wasn't kept.");
  if (out.size !== blob.size) throw new Error("The cleaned copy came out the wrong size.");
  const left = after.findings.filter((f) => drop.has(f.category));
  if (left.length) throw new Error(`Couldn't remove: ${left.map((f) => f.label).join(", ")}.`);
  if (after.tracksKey !== info.tracksKey) throw new Error("The picture or sound settings changed, so the copy wasn't kept.");
  const layout = (i) => i.top.elements.map((e) => `${e.id}@${e.start}-${e.end}`).join(",");
  if (layout(after) !== layout(info)) throw new Error("The copy's layout changed.");
  return { blob: out, removed: info.findings.filter((f) => drop.has(f.category)), kept: after.findings, notes: [] };
}

function applyPatches(blob, patches, type) {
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
  const out = new Blob(parts, { type: blob.type || type });
  out.plan = plan;
  return out;
}

/** True when the first bytes are an EBML header (MKV or WebM). */
export async function isMatroska(blob) {
  if (blob.size < 4) return false;
  const b = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
  return b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3;
}
