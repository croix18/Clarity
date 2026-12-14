// MKV to MP4, without re-encoding.
//
// The picture and sound frames are copied exactly as they are. An MKV keeps its frames inside "clusters";
// the MP4 made here keeps the clusters' bytes whole in its media section and points at each frame inside
// them, so the copy is the original bytes plus a new index at the front. Nothing is decoded, so it is as fast
// as copying the file and loses nothing. Text subtitles are carried over as MP4 subtitles.
//
// What MP4 can hold this way: H.264, H.265 and AV1 pictures; AAC, Dolby Digital (AC-3), Dolby Digital Plus
// (E-AC-3), Opus and MP3 sound. Anything else (DTS, TrueHD, FLAC, Vorbis, picture-based subtitles) would need
// converting, which a phone can't do here, so it's left out and named.
//
// Runs in the browser and in Node. The result is a Blob made of the original's bytes plus the new index; its
// .plan says the same thing as a recipe ({bytes} and {from, to} parts), so the Android app can write it
// straight from the original.

import { topLevel, header, children, ID, LEVEL1, str, uint, readSize, Reader } from "./mkv.js";

const TEXT = new TextDecoder("utf-8", { fatal: false });
const UTF8 = new TextEncoder();

const MID = {
  Info: 0x1549a966, TimecodeScale: 0x2ad7b1,
  TrackEntry: 0xae, TrackNumber: 0xd7, TrackType: 0x83, CodecID: 0x86, CodecPrivate: 0x63a2, DefaultDuration: 0x23e383,
  Language: 0x22b59c, CodecDelay: 0x56aa, FlagDefault: 0x88, FlagForced: 0x55aa, FlagEnabled: 0xb9, Name: 0x536e,
  Video: 0xe0, PixelWidth: 0xb0, PixelHeight: 0xba, DisplayWidth: 0x54b0, DisplayHeight: 0x54ba, DisplayUnit: 0x54b2,
  Audio: 0xe1, SamplingFrequency: 0xb5, OutputSamplingFrequency: 0x78b5, Channels: 0x9f,
  ContentEncodings: 0x6d80,
  Timecode: 0xe7, SimpleBlock: 0xa3, BlockGroup: 0xa0, Block: 0xa1, BlockDuration: 0x9b, ReferenceBlock: 0xfb,
};

const VIDEO = { "V_MPEG4/ISO/AVC": "avc1", "V_MPEGH/ISO/HEVC": "hvc1", "V_AV1": "av01" };
const AUDIO_NAMES = {
  A_DTS: "DTS", "A_DTS/EXPRESS": "DTS", "A_DTS/LOSSLESS": "DTS-HD", A_TRUEHD: "TrueHD", A_FLAC: "FLAC",
  A_VORBIS: "Vorbis", A_PCM: "PCM", "A_PCM/INT/LIT": "PCM", "A_PCM/INT/BIG": "PCM", "A_MPEG/L2": "MP2", A_ALAC: "ALAC",
};

export class ConvertError extends Error {}

// ------------------------------------------------------------------------------------------------ reading

const float = (b, n) => {
  const v = new DataView(b.buffer, b.byteOffset + n.data, n.end - n.data);
  return n.end - n.data === 4 ? v.getFloat32(0) : n.end - n.data === 8 ? v.getFloat64(0) : 0;
};

function readTracks(bytes, node) {
  const tracks = [];
  for (const t of children(bytes, node.data, node.end)) {
    if (t.id !== MID.TrackEntry) continue;
    const tr = { number: 0, type: 0, codec: "", priv: null, defaultDuration: 0, language: "eng", isDefault: true,
      forced: false, enabled: true, name: "", width: 0, height: 0, dw: 0, dh: 0, displayUnit: 0, rate: 8000, outRate: 0,
      channels: 1, encoded: false, codecDelay: 0 };
    for (const k of children(bytes, t.data, t.end)) {
      switch (k.id) {
        case MID.TrackNumber: tr.number = uint(bytes, k); break;
        case MID.TrackType: tr.type = uint(bytes, k); break;
        case MID.CodecID: tr.codec = str(bytes, k); break;
        case MID.CodecPrivate: tr.priv = bytes.slice(k.data, k.end); break;
        case MID.DefaultDuration: tr.defaultDuration = uint(bytes, k); break;
        case MID.Language: tr.language = str(bytes, k) || "und"; break;
        case MID.FlagDefault: tr.isDefault = uint(bytes, k) === 1; break;
        case MID.FlagForced: tr.forced = uint(bytes, k) === 1; break;
        case MID.FlagEnabled: tr.enabled = uint(bytes, k) !== 0; break;
        case MID.Name: tr.name = str(bytes, k); break;
        case MID.ContentEncodings: tr.encoded = true; break;
        case MID.CodecDelay: tr.codecDelay = uint(bytes, k); break;
        case MID.Video:
          for (const v of children(bytes, k.data, k.end)) {
            if (v.id === MID.PixelWidth) tr.width = uint(bytes, v);
            else if (v.id === MID.PixelHeight) tr.height = uint(bytes, v);
            else if (v.id === MID.DisplayWidth) tr.dw = uint(bytes, v);
            else if (v.id === MID.DisplayHeight) tr.dh = uint(bytes, v);
            else if (v.id === MID.DisplayUnit) tr.displayUnit = uint(bytes, v);
          }
          break;
        case MID.Audio:
          for (const a of children(bytes, k.data, k.end)) {
            if (a.id === MID.SamplingFrequency) tr.rate = Math.round(float(bytes, a));
            else if (a.id === MID.OutputSamplingFrequency) tr.outRate = Math.round(float(bytes, a));
            else if (a.id === MID.Channels) tr.channels = uint(bytes, a);
          }
          break;
      }
    }
    tracks.push(tr);
  }
  return tracks;
}

/** How each track would go into the MP4: {kind, entry} or {skip: reason}. */
function plan(tr) {
  if (tr.type === 1) {
    if (tr.encoded) return { skip: "packed in a way MP4 can't copy" };
    const entry = VIDEO[tr.codec];
    if (!entry || !tr.priv) return { skip: tr.codec.replace(/^V_/, "").split("/")[0] };
    return { kind: "video", entry };
  }
  if (tr.type === 2) {
    if (tr.encoded) return { skip: "packed in a way MP4 can't copy" };
    if (tr.codec.startsWith("A_AAC")) return { kind: "audio", entry: "mp4a", codec: "aac" };
    if (tr.codec === "A_AC3") return { kind: "audio", entry: "ac-3", codec: "ac3" };
    if (tr.codec === "A_EAC3") return { kind: "audio", entry: "ec-3", codec: "eac3" };
    if (tr.codec === "A_OPUS" && tr.priv) return { kind: "audio", entry: "Opus", codec: "opus" };
    if (tr.codec === "A_MPEG/L3") return { kind: "audio", entry: "mp4a", codec: "mp3" };
    return { skip: AUDIO_NAMES[tr.codec] || tr.codec.replace(/^A_/, "") };
  }
  if (tr.type === 17) {
    if (tr.codec === "S_TEXT/UTF8" && !tr.encoded) return { kind: "text", entry: "tx3g" };
    return { skip: tr.codec === "S_HDMV/PGS" || tr.codec === "S_VOBSUB" ? "picture subtitles" : "subtitles" };
  }
  return { skip: null };
}

/** "DTS sound (fre)", "picture subtitles (eng)" and the like, for saying what was left out. */
const describe = (tr, why) => {
  const lang = tr.language && tr.language !== "und" ? ` (${tr.language})` : "";
  if (why === "packed in a way MP4 can't copy") return `${tr.type === 2 ? "sound" : tr.type === 17 ? "subtitles" : "picture"}${lang}`;
  if (tr.type === 17) return `${why === "subtitles" ? "subtitles" : why}${lang}`;
  return `${why} ${tr.type === 2 ? "sound" : "picture"}${lang}`;
};

/**
 * A quick look from the file's index only: can it become an MP4, and what would be left out.
 * Answers {ok, error?, leftOut: [text]}.
 */
export async function checkConvert(blob) {
  try {
    const { tracks } = await readHead(blob);
    return judge(tracks);
  } catch (e) {
    return { ok: false, error: e instanceof ConvertError ? e.message : "This video can't be read, so it can't be converted." };
  }
}

async function readHead(blob) {
  let top;
  try { top = await topLevel(blob); } catch { throw new ConvertError("This video is damaged, so it can't be converted."); }
  if (top.truncated) throw new ConvertError("This video is incomplete, so it can't be converted.");
  const tracksEl = top.elements.find((e) => e.id === ID.Tracks);
  const infoEl = top.elements.find((e) => e.id === ID.Info);
  if (!tracksEl) throw new ConvertError("This video has no tracks.");
  const load = async (el) => new Uint8Array(await blob.slice(el.start, el.end).arrayBuffer());
  const tb = await load(tracksEl);
  const tracks = readTracks(tb, { data: tracksEl.data - tracksEl.start, end: tb.length });
  let scale = 1000000;
  if (infoEl) {
    const ib = await load(infoEl);
    const s = children(ib, infoEl.data - infoEl.start, ib.length).find((k) => k.id === MID.TimecodeScale);
    if (s) scale = uint(ib, s) || 1000000;
  }
  return { top, tracks, scale };
}

function judge(tracks) {
  const leftOut = [];
  let video = null, audioIn = 0, audioAll = 0;
  for (const tr of tracks) {
    const p = plan(tr);
    tr.plan = p;
    if (tr.type === 2) audioAll++;
    if (p.skip !== undefined) {
      if (p.skip !== null && !(tr.type === 1 && video)) leftOut.push(describe(tr, p.skip));
      continue;
    }
    if (p.kind === "video") {
      if (video) { tr.plan = { skip: null }; continue; }   // one picture; extra ones (covers, angles) are left out
      video = tr;
    }
    if (p.kind === "audio") audioIn++;
  }
  if (!video) {
    const v = tracks.find((t) => t.type === 1);
    if (!v) return { ok: false, error: "This file has no picture." };
    if (v.encoded) return { ok: false, error: "This MKV packs its picture in a way that can't be copied into an MP4 on the phone. The Windows app can convert it." };
    return { ok: false, error: `This video's picture is ${v.plan.skip}, which can't go into an MP4 without re-encoding. The Windows app can convert it.` };
  }
  if (audioAll && !audioIn) {
    const names = [...new Set(tracks.filter((t) => t.type === 2).map((t) => t.plan.skip))].join(" and ");
    return { ok: false, error: `This video's sound is ${names}, which the phone can't convert to MP4. The Windows app can.` };
  }
  return { ok: true, leftOut };
}

// ------------------------------------------------------------------------------------------------ walking the frames

/**
 * Reads every cluster once, front to back, and lists each frame of the chosen tracks:
 * where it is, how big, its time, and whether it starts a picture group.
 */
async function walkFrames(blob, top, wanted, onProgress) {
  const r = new Reader(blob, 16 << 20);
  const start = top.firstCluster;
  const end = top.segEnd;
  const out = new Map([...wanted.keys()].map((n) => [n, { pos: [], size: [], time: [], key: [], dur: [], peek: [] }]));
  let lastClusterEnd = start;
  let pos = start;
  let lastReport = 0;

  const block = async (p, size, clusterTime, simple, groupInfo) => {
    const headLen = Math.min(size, 64);
    let b = await r.bytes(p, headLen);
    const tn = readSize(b, 0);
    if (!tn) throw new ConvertError("This video is damaged, so it can't be converted.");
    const track = out.get(tn.size);
    if (!track) return;
    const tr = wanted.get(tn.size);
    let o = tn.len;
    const rel = (b[o] << 8 | b[o + 1]) << 16 >> 16;
    const flags = b[o + 2];
    o += 3;
    const time = clusterTime + rel;
    const key = simple ? (flags & 0x80) !== 0 : !groupInfo.ref;
    const lacing = (flags >> 1) & 3;
    const frames = [];
    if (lacing === 0) frames.push([p + o, size - o]);
    else {
      b = await r.bytes(p, Math.min(size, 8192));
      const n = b[o] + 1;
      o += 1;
      const sizes = [];
      if (lacing === 1) {        // Xiph
        for (let i = 0; i < n - 1; i++) {
          let s = 0, v;
          do { v = b[o++]; s += v; } while (v === 255);
          sizes.push(s);
        }
      } else if (lacing === 3) { // EBML
        const first = readSize(b, o);
        sizes.push(first.size); o += first.len;
        for (let i = 1; i < n - 1; i++) {
          const d = readSize(b, o);
          const signed = d.size - (2 ** (7 * d.len - 1) - 1);
          sizes.push(sizes[i - 1] + signed); o += d.len;
        }
      } else {                   // fixed
        const each = (size - o) / n;
        for (let i = 0; i < n - 1; i++) sizes.push(each);
      }
      const used = sizes.reduce((a, c) => a + c, 0);
      sizes.push(size - o - used);
      let q = p + o;
      for (const s of sizes) { frames.push([q, s]); q += s; }
    }
    for (let i = 0; i < frames.length; i++) {
      const [fp, fs] = frames[i];
      if (fs < 0 || fp + fs > p + size) throw new ConvertError("This video is damaged, so it can't be converted.");
      track.pos.push(fp);
      track.size.push(fs);
      track.time.push(i === 0 ? time : null);
      track.key.push(key);
      track.dur.push(i === 0 ? groupInfo.duration : null);
      // A few first bytes, for codecs whose frame length in time is written in each frame.
      if (tr.needPeek) track.peek.push(fs ? (await r.bytes(fp, Math.min(fs, tr.needPeek))).slice() : new Uint8Array(0));
      if (tr.needText) track.peek.push((await r.bytes(fp, fs)).slice());
    }
  };

  while (pos < end) {
    if (end - pos < 2) break;
    const h = header(await r.bytes(pos, Math.min(12, end - pos)), 0);
    if (!h) throw new ConvertError("This video is damaged, so it can't be converted.");
    if (h.id === ID.EBML) break;
    if (h.id !== ID.Cluster) {
      if (h.unknown) throw new ConvertError("This video is damaged, so it can't be converted.");
      pos += h.hlen + h.size;
      continue;
    }
    const cEnd = h.unknown ? end : pos + h.hlen + h.size;
    if (cEnd > end) throw new ConvertError("This video is incomplete, so it can't be converted.");
    let q = pos + h.hlen;
    let clusterTime = 0;
    while (q < cEnd) {
      if (cEnd - q < 2) { q = cEnd; break; }
      const c = header(await r.bytes(q, Math.min(12, cEnd - q)), 0);
      if (!c || c.unknown) throw new ConvertError("This video is damaged, so it can't be converted.");
      if (h.unknown && LEVEL1.has(c.id) && c.id !== ID.Void && c.id !== ID.CRC) break;
      const d = q + c.hlen, e = d + c.size;
      if (e > cEnd) throw new ConvertError("This video is incomplete, so it can't be converted.");
      if (c.id === MID.Timecode) clusterTime = uint(await r.bytes(d, c.size), { data: 0, end: c.size });
      else if (c.id === MID.SimpleBlock) await block(d, c.size, clusterTime, true, { ref: false, duration: null });
      else if (c.id === MID.BlockGroup) {
        // Read the group's small parts; the Block's frame data isn't loaded.
        let g = d, blk = null, ref = false, duration = null;
        while (g < e) {
          const gh = header(await r.bytes(g, Math.min(12, e - g)), 0);
          if (!gh) throw new ConvertError("This video is damaged, so it can't be converted.");
          const gd = g + gh.hlen;
          if (gh.id === MID.Block) blk = [gd, gh.size];
          else if (gh.id === MID.ReferenceBlock) ref = true;
          else if (gh.id === MID.BlockDuration) duration = uint(await r.bytes(gd, gh.size), { data: 0, end: gh.size });
          g = gd + gh.size;
        }
        if (blk) await block(blk[0], blk[1], clusterTime, false, { ref, duration });
      }
      q = e;
    }
    pos = h.unknown ? q : cEnd;
    lastClusterEnd = pos;
    if (onProgress && pos - lastReport > (32 << 20)) {
      lastReport = pos;
      onProgress(Math.min(0.99, (pos - start) / Math.max(1, end - start)));
      await new Promise((res) => setTimeout(res, 0));
    }
  }
  return { frames: out, mediaStart: start, mediaEnd: lastClusterEnd };
}

// ------------------------------------------------------------------------------------------------ codec details

const AAC_RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350];

function aacConfig(tr) {
  if (tr.priv && tr.priv.length >= 2) {
    const b = tr.priv;
    const idx = ((b[0] & 7) << 1) | (b[1] >> 7);
    const rate = idx === 15 ? tr.rate : AAC_RATES[idx] || tr.rate;
    const ch = (b[1] >> 3) & 15;
    return { asc: b, rate, channels: ch || tr.channels };
  }
  // Old-style IDs (A_AAC/MPEG4/LC and the like) carry no config; build one.
  const sbr = /SBR/.test(tr.codec);
  const objectType = /MAIN/.test(tr.codec) ? 1 : /LTP/.test(tr.codec) ? 4 : /SSR/.test(tr.codec) ? 3 : 2;
  let idx = AAC_RATES.indexOf(tr.rate);
  if (idx < 0) idx = 3;
  const ch = Math.min(tr.channels, 7);
  const asc = new Uint8Array([(objectType << 3) | (idx >> 1), ((idx & 1) << 7) | (ch << 3)]);
  void sbr;
  return { asc, rate: AAC_RATES[idx], channels: tr.channels };
}

const AC3_RATES = [48000, 44100, 32000];
const AC3_KBPS = [32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 448, 512, 576, 640];

class Bits {
  constructor(b) { this.b = b; this.p = 0; }
  read(n) { let v = 0; for (let i = 0; i < n; i++) { v = v * 2 + ((this.b[this.p >> 3] >> (7 - (this.p & 7))) & 1); this.p++; } return v; }
}
class BitWriter {
  constructor() { this.bits = []; }
  put(v, n) { for (let i = n - 1; i >= 0; i--) this.bits.push(Math.floor(v / 2 ** i) & 1); }
  bytes() {
    const out = new Uint8Array(Math.ceil(this.bits.length / 8));
    this.bits.forEach((x, i) => { if (x) out[i >> 3] |= 0x80 >> (i & 7); });
    return out;
  }
}

function ac3Config(frame) {
  if (!frame || frame.length < 8 || frame[0] !== 0x0b || frame[1] !== 0x77) throw new ConvertError("This video's Dolby sound is damaged.");
  const bits = new Bits(frame);
  bits.read(32);
  const fscod = bits.read(2), frmsizecod = bits.read(6), bsid = bits.read(5), bsmod = bits.read(3), acmod = bits.read(3);
  if ((acmod & 1) && acmod !== 1) bits.read(2);
  if (acmod & 4) bits.read(2);
  if (acmod === 2) bits.read(2);
  const lfeon = bits.read(1);
  const w = new BitWriter();
  w.put(fscod, 2); w.put(bsid, 5); w.put(bsmod, 3); w.put(acmod, 3); w.put(lfeon, 1); w.put(frmsizecod >> 1, 5); w.put(0, 5);
  const chans = [2, 1, 2, 3, 3, 4, 4, 5][acmod] + lfeon;
  return { box: w.bytes(), rate: AC3_RATES[fscod] || 48000, channels: chans, kbps: AC3_KBPS[frmsizecod >> 1] || 0 };
}

function eac3Frame(frame) {
  const bits = new Bits(frame);
  bits.read(16);
  const strmtyp = bits.read(2), substreamid = bits.read(3), frmsiz = bits.read(11), fscod = bits.read(2);
  let numblkscod = 3, rate;
  if (fscod === 3) { rate = [24000, 22050, 16000][bits.read(2)] || 24000; }
  else { numblkscod = bits.read(2); rate = AC3_RATES[fscod]; }
  const acmod = bits.read(3), lfeon = bits.read(1), bsid = bits.read(5);
  return { strmtyp, substreamid, bytes: (frmsiz + 1) * 2, blocks: [1, 2, 3, 6][numblkscod], rate, acmod, lfeon, bsid };
}

function eac3Config(frame) {
  if (!frame || frame.length < 6 || frame[0] !== 0x0b || frame[1] !== 0x77) throw new ConvertError("This video's Dolby sound is damaged.");
  const f = eac3Frame(frame);
  const kbps = Math.round(f.bytes * 8 * f.rate / (f.blocks * 256) / 1000);
  const w = new BitWriter();
  w.put(kbps, 13); w.put(0, 3);                          // data rate, one independent substream
  w.put(f.rate === 44100 ? 1 : f.rate === 32000 ? 2 : 0, 2);
  w.put(f.bsid, 5); w.put(0, 1); w.put(0, 1); w.put(0, 3); // bsid, reserved, asvc, bsmod
  w.put(f.acmod, 3); w.put(f.lfeon, 1); w.put(0, 3); w.put(0, 4); w.put(0, 1);
  const chans = [2, 1, 2, 3, 3, 4, 4, 5][f.acmod] + f.lfeon;
  return { box: w.bytes(), rate: f.rate, channels: chans, kbps };
}

/** Samples (at 48 kHz) in one Opus packet, from its first bytes. */
function opusSamples(p) {
  if (!p.length) return 960;
  const config = p[0] >> 3;
  const size = config < 12 ? [480, 960, 1920, 2880][config & 3] : config < 16 ? [480, 960][config & 1] : [120, 240, 480, 960][config & 3];
  const code = p[0] & 3;
  const count = code === 0 ? 1 : code === 3 ? (p[1] & 63) : 2;
  return size * count;
}

function opusConfig(priv) {
  if (!priv || priv.length < 19 || TEXT.decode(priv.subarray(0, 8)) !== "OpusHead") throw new ConvertError("This video's Opus sound setup is damaged.");
  const dv = new DataView(priv.buffer, priv.byteOffset, priv.length);
  const channels = priv[9], preskip = dv.getUint16(10, true), rate = dv.getUint32(12, true), gain = dv.getInt16(16, true), family = priv[18];
  const extra = family ? priv.subarray(19, 21 + channels) : new Uint8Array(0);
  const box = new Uint8Array(11 + extra.length);
  const o = new DataView(box.buffer);
  box[0] = 0; box[1] = channels; o.setUint16(2, preskip); o.setUint32(4, rate); o.setInt16(8, gain); box[10] = family;
  box.set(extra, 11);
  return { box, channels, preskip };
}

function mp3Samples(p) {
  if (p.length < 4 || p[0] !== 0xff || (p[1] & 0xe0) !== 0xe0) return 1152;
  const version = (p[1] >> 3) & 3;   // 3 = MPEG-1
  return version === 3 ? 1152 : 576;
}

// ------------------------------------------------------------------------------------------------ MP4 boxes

const u8 = (...v) => new Uint8Array(v);
function be(n, bytes) {
  const out = new Uint8Array(bytes);
  for (let i = bytes - 1; i >= 0; i--) { out[i] = n % 256; n = Math.floor(n / 256); }
  return out;
}
const u16 = (n) => be(n & 0xffff, 2);
const u32 = (n) => be(n >>> 0, 4);
const u64 = (n) => be(n, 8);
const fourcc = (s) => UTF8.encode(s);
// Whole tables as one array each: a movie has hundreds of thousands of samples, too many for one small array apiece.
function packed(values, width) {
  const out = new Uint8Array(values.length * width);
  const dv = new DataView(out.buffer);
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (width === 8) { dv.setUint32(i * 8, Math.floor(v / 0x100000000)); dv.setUint32(i * 8 + 4, v >>> 0); }
    else dv.setUint32(i * 4, v >>> 0);
  }
  return out;
}
const pairs = (list) => packed(list.flat(), 4);
function lowest(values) {
  let m = Infinity;
  for (const v of values) if (v < m) m = v;
  return m;
}
function cat(parts) {
  const flat = parts.flat(Infinity);
  const len = flat.reduce((a, p) => a + p.length, 0);
  const out = new Uint8Array(len);
  let o = 0;
  for (const p of flat) { out.set(p, o); o += p.length; }
  return out;
}
function box(type, ...content) {
  const body = cat(content);
  return cat([u32(body.length + 8), fourcc(type), body]);
}
const full = (type, version, flags, ...content) => box(type, u8(version), be(flags, 3), ...content);
const MATRIX = [u32(0x10000), u32(0), u32(0), u32(0), u32(0x10000), u32(0), u32(0), u32(0), u32(0x40000000)];

function langCode(l) {
  const s = (l || "und").toLowerCase();
  const code = /^[a-z]{3}$/.test(s) ? s : "und";
  return ((code.charCodeAt(0) - 0x60) << 10) | ((code.charCodeAt(1) - 0x60) << 5) | (code.charCodeAt(2) - 0x60);
}

/** Run-length table of values: [[count, value], ...]. */
function runs(values) {
  const out = [];
  for (const v of values) {
    const last = out[out.length - 1];
    if (last && last[1] === v) last[0]++;
    else out.push([1, v]);
  }
  return out;
}

function descriptor(tag, body) {
  const len = body.length;
  return cat([u8(tag, 0x80 | ((len >> 21) & 0x7f), 0x80 | ((len >> 14) & 0x7f), 0x80 | ((len >> 7) & 0x7f), len & 0x7f), body]);
}
function esds(objectType, dsi, trackId, kbps) {
  const dcd = cat([u8(objectType, 0x15), be(0, 3), u32(kbps * 1000), u32(kbps * 1000), dsi ? descriptor(5, dsi) : []]);
  return full("esds", 0, 0, descriptor(3, cat([u16(trackId), u8(0), descriptor(4, dcd), descriptor(6, u8(2))])));
}

function sampleEntry(t) {
  const tr = t.tr;
  const base = [u8(0, 0, 0, 0, 0, 0), u16(1)];
  if (t.kind === "video") {
    const codecBox = { avc1: "avcC", hvc1: "hvcC", av01: "av1C" }[t.entry];
    const extra = [box(codecBox, tr.priv)];
    if (tr.dw && tr.dh && tr.displayUnit === 0 && (tr.dw * tr.height !== tr.dh * tr.width)) {
      // Pixel shape, so a stretched picture shows at its intended size.
      const h = tr.dw * tr.height, v = tr.dh * tr.width;
      const g = gcd(h, v);
      extra.push(box("pasp", u32(h / g), u32(v / g)));
    }
    return box(t.entry, base, new Uint8Array(16), u16(tr.width), u16(tr.height), u32(0x480000), u32(0x480000), u32(0),
      u16(1), new Uint8Array(32), u16(0x18), u16(0xffff), extra);
  }
  if (t.kind === "audio") {
    const rateField = t.timescale > 65535 ? 0 : t.timescale * 65536;
    const head = [base, new Uint8Array(8), u16(t.channels), u16(16), u16(0), u16(0), u32(rateField)];
    if (t.codec === "aac") return box("mp4a", head, esds(0x40, t.asc, t.id, t.kbps || 0));
    if (t.codec === "mp3") return box("mp4a", head, esds(0x6b, null, t.id, t.kbps || 0));
    if (t.codec === "ac3") return box("ac-3", head, box("dac3", t.config));
    if (t.codec === "eac3") return box("ec-3", head, box("dec3", t.config));
    if (t.codec === "opus") return box("Opus", head, box("dOps", t.config));
  }
  // Text subtitles, as tx3g: white text, centered at the bottom.
  return box("tx3g", base, u32(0), u8(1, 0xff), u8(0, 0, 0, 0), u16(0), u16(0), u16(0), u16(0),
    u16(0), u16(0), u16(1), u8(0), u8(0x12), u8(0xff, 0xff, 0xff, 0xff), box("ftab", u16(1), u16(1), u8(5), fourcc("Serif")));
}

function gcd(a, b) { while (b) [a, b] = [b, a % b]; return a; }

function trak(t, movieScale, offsets) {
  const n = t.sizes.length;
  const durMovie = Math.round(t.presented * movieScale / t.timescale);
  const delayMovie = Math.round(t.startDelay * movieScale);
  const flags = t.enabled ? 3 : 2;
  const isVideo = t.kind === "video", isAudio = t.kind === "audio";
  const tkhd = full("tkhd", 1, flags, u64(0), u64(0), u32(t.id), u32(0), u64(durMovie + delayMovie), new Uint8Array(8),
    u16(0), u16(t.group), u16(isAudio ? 0x100 : 0), u16(0), MATRIX,
    u32(isVideo ? Math.round((t.displayW || t.tr.width) * 65536) : 0), u32(isVideo ? Math.round((t.displayH || t.tr.height) * 65536) : 0));
  const edits = [];
  if (delayMovie > 0) edits.push([u64(delayMovie), new Uint8Array(8).fill(0xff), u16(1), u16(0)]);
  edits.push([u64(durMovie), u64(t.mediaStart), u16(1), u16(0)]);
  const edts = box("edts", full("elst", 1, 0, u32(edits.length), edits));
  const mdhd = full("mdhd", 1, 0, u64(0), u64(0), u32(t.timescale), u64(t.duration), u16(langCode(t.tr.language)), u16(0));
  const handler = isVideo ? "vide" : isAudio ? "soun" : "sbtl";
  const hname = isVideo ? "VideoHandler" : isAudio ? "SoundHandler" : "SubtitleHandler";
  const hdlr = full("hdlr", 0, 0, u32(0), fourcc(handler), new Uint8Array(12), UTF8.encode(hname), u8(0));
  const mhd = isVideo ? full("vmhd", 0, 1, new Uint8Array(8)) : isAudio ? full("smhd", 0, 0, u32(0)) : full("nmhd", 0, 0);
  const dinf = box("dinf", full("dref", 0, 0, u32(1), full("url ", 0, 1)));
  const sttsRuns = runs(t.deltas);
  const tables = [
    full("stsd", 0, 0, u32(1), sampleEntry(t)),
    full("stts", 0, 0, u32(sttsRuns.length), pairs(sttsRuns)),
  ];
  if (t.ctts && t.ctts.some((v) => v !== 0)) {
    const cr = runs(t.ctts);
    tables.push(full("ctts", 0, 0, u32(cr.length), pairs(cr)));
  }
  if (isVideo && t.keys.some((k) => !k)) {
    const list = [];
    t.keys.forEach((k, i) => { if (k) list.push(i + 1); });
    tables.push(full("stss", 0, 0, u32(list.length), packed(list, 4)));
  }
  tables.push(full("stsc", 0, 0, u32(1), u32(1), u32(1), u32(1)));
  const same = t.sizes.every((s) => s === t.sizes[0]);
  tables.push(same ? full("stsz", 0, 0, u32(t.sizes[0] || 0), u32(n)) : full("stsz", 0, 0, u32(0), u32(n), packed(t.sizes, 4)));
  tables.push(full("co64", 0, 0, u32(n), packed(offsets, 8)));
  const minf = box("minf", mhd, dinf, box("stbl", tables));
  return box("trak", tkhd, edts, box("mdia", mdhd, hdlr, minf));
}

// ------------------------------------------------------------------------------------------------ timing

const RATES = [[24000, 1001], [24, 1], [25, 1], [30000, 1001], [30, 1], [48, 1], [50, 1], [60000, 1001], [60, 1], [120, 1]];

function videoTiming(times, defaultDuration, scale) {
  const secs = times.map((t) => t * scale / 1e9);
  if (secs.length > 1 && new Set(secs).size < secs.length * 0.9) throw new ConvertError("This video's frame times are damaged, so it can't be converted.");
  let frameNs = defaultDuration;
  if (!frameNs) {
    const sorted = [...secs].sort((a, b) => a - b);
    const gaps = [];
    for (let i = 1; i < sorted.length && gaps.length < 2000; i++) if (sorted[i] > sorted[i - 1]) gaps.push(sorted[i] - sorted[i - 1]);
    gaps.sort((a, b) => a - b);
    frameNs = gaps.length ? gaps[gaps.length >> 1] * 1e9 : 0;
  }
  let timescale, units;
  const match = frameNs && RATES.find(([num, den]) => Math.abs(frameNs - 1e9 * den / num) < 1e9 * den / num * 0.004);
  // Times are snapped to the frame grid, counted from the first frame (an MKV keeps them to the millisecond).
  const first = lowest(secs);
  if (match) {
    const [num, den] = match;
    timescale = num;
    units = secs.map((s) => Math.round((s - first) * num / den) * den);
  } else {
    timescale = Math.round(1e9 / scale) >= 1000 ? 90000 : Math.round(1e9 / scale);
    units = secs.map((s) => Math.round((s - first) * timescale));
  }
  const sorted = [...units].sort((a, b) => a - b);
  const base = sorted[0];
  let shift = 0;
  for (let i = 0; i < units.length; i++) shift = Math.max(shift, sorted[i] - units[i]);
  const dts = sorted.map((v) => v - base);
  const ctts = units.map((v, i) => v - base - dts[i] + shift);
  const step = match ? match[1] : Math.round(frameNs * timescale / 1e9) || 1;
  const deltas = dts.map((v, i) => (i + 1 < dts.length ? dts[i + 1] - v : step));
  const duration = dts.length ? dts[dts.length - 1] + step : 0;
  return { timescale, deltas, ctts, mediaStart: shift, duration, startSec: secs.length ? first : 0, presented: duration };
}

// ------------------------------------------------------------------------------------------------ converting

const outName = (name) => name.replace(/\.(mkv|webm|mk3d)$/i, "") + ".mp4";

/**
 * Converts an MKV to an MP4 without re-encoding. onProgress gets 0 to 1 while the frames are read.
 * Answers {blob, name, leftOut: [text]}; throws ConvertError with a plain message when it can't.
 */
export async function convertMkv(blob, name = "video.mkv", onProgress = null) {
  const { top, tracks, scale } = await readHead(blob);
  const verdict = judge(tracks);
  if (!verdict.ok) throw new ConvertError(verdict.error);
  if (top.firstCluster == null) throw new ConvertError("This video has no picture frames.");

  const chosen = tracks.filter((t) => t.plan && t.plan.kind);
  const wanted = new Map();
  for (const tr of chosen) {
    if (tr.plan.codec === "eac3") tr.needPeek = 8;
    else if (tr.plan.codec === "opus") tr.needPeek = 2;
    else if (tr.plan.codec === "mp3") tr.needPeek = 4;
    else if (tr.plan.codec === "ac3") tr.needPeek = 8;
    if (tr.plan.kind === "text") tr.needText = true;
    wanted.set(tr.number, tr);
  }
  const { frames, mediaStart, mediaEnd } = await walkFrames(blob, top, wanted, onProgress);

  const out = [];
  const leftOut = [...verdict.leftOut];
  let nextId = 1;
  // The sound track that plays: the one the MKV marks as default, or else the first.
  const audios = chosen.filter((t) => t.plan.kind === "audio");
  const playing = audios.find((t) => t.isDefault) || audios[0];
  const subBytes = [];
  let subLen = 0;
  // Subtitles last, so they can start from where the picture and sound start.
  const ordered = [...chosen].sort((a, b) => (a.plan.kind === "text") - (b.plan.kind === "text"));
  for (const tr of ordered) {
    const f = frames.get(tr.number);
    if (!f.pos.length) continue;
    const t = { tr, kind: tr.plan.kind, entry: tr.plan.entry, codec: tr.plan.codec, id: nextId++, enabled: true, group: 0 };
    if (t.kind === "video") {
      const v = videoTiming(f.time.map((x, i) => x ?? f.time[i - 1]), tr.defaultDuration, scale);
      Object.assign(t, { timescale: v.timescale, deltas: v.deltas, ctts: v.ctts, mediaStart: v.mediaStart, duration: v.duration, presented: v.presented,
        startSec: v.startSec, sizes: f.size, keys: f.key, where: f.pos });
      if (tr.dw && tr.dh && tr.displayUnit === 0) { t.displayW = tr.dw; t.displayH = tr.dh; }
    } else if (t.kind === "audio") {
      let rate = tr.rate, perFrame;
      if (t.codec === "aac") {
        const c = aacConfig(tr);
        Object.assign(t, { asc: c.asc, channels: c.channels });
        rate = c.rate; perFrame = () => 1024;
      } else if (t.codec === "ac3") {
        const c = ac3Config(f.peek[0]);
        Object.assign(t, { config: c.box, channels: c.channels, kbps: c.kbps });
        rate = c.rate; perFrame = () => 1536;
      } else if (t.codec === "eac3") {
        const c = eac3Config(f.peek[0]);
        Object.assign(t, { config: c.box, channels: c.channels, kbps: c.kbps });
        rate = c.rate; perFrame = (i) => (f.peek[i].length >= 6 ? eac3Frame(f.peek[i]).blocks * 256 : 1536);
      } else if (t.codec === "opus") {
        const c = opusConfig(tr.priv);
        Object.assign(t, { config: c.box, channels: c.channels, preskip: c.preskip });
        rate = 48000; perFrame = (i) => opusSamples(f.peek[i]);
      } else {
        rate = tr.rate; t.channels = tr.channels; perFrame = (i) => mp3Samples(f.peek[i]);
      }
      t.timescale = rate;
      t.deltas = f.size.map((_, i) => perFrame(i));
      t.duration = t.deltas.reduce((a, c) => a + c, 0);
      // The encoder's warm-up samples at the start are skipped when played, as the MKV says.
      t.mediaStart = tr.codecDelay ? Math.round(tr.codecDelay * rate / 1e9) : t.preskip || 0;
      t.presented = Math.max(0, t.duration - t.mediaStart);
      t.sizes = f.size; t.keys = f.key; t.where = f.pos;
      t.startSec = (f.time[0] ?? 0) * scale / 1e9;
      t.group = 1;
      t.enabled = tr === playing;
    } else {
      // Subtitles: each cue becomes a sample, with empty samples filling the gaps between cues.
      t.timescale = 1000;
      const ms = (x) => Math.round(x * scale / 1e6);
      const cues = f.pos.map((_, i) => {
        const start = ms(f.time[i] ?? 0);
        const len = f.dur[i] != null ? ms(f.dur[i]) : null;
        const text = TEXT.decode(f.peek[i]).replace(/<[^>]*>/g, "").replace(/\{\\[^}]*\}/g, "").replace(/\r\n?/g, "\n").trim();
        return { start, len, text };
      }).sort((a, b) => a.start - b.start);
      cues.forEach((c, i) => { if (c.len == null) c.len = i + 1 < cues.length ? Math.max(1, cues[i + 1].start - c.start) : 3000; });
      const sizes = [], deltas = [], where = [];
      const avStart = Math.min(...out.map((o) => o.startSec));
      let clock = Math.round(avStart * 1000);
      const startSec = clock / 1000;
      const add = (bytes, dur) => {
        where.push({ sub: subLen });
        subBytes.push(bytes); subLen += bytes.length;
        sizes.push(bytes.length); deltas.push(Math.max(1, dur));
      };
      for (let i = 0; i < cues.length; i++) {
        const c = cues[i];
        if (c.start > clock) add(u16(0), c.start - clock);
        const body = UTF8.encode(c.text);
        const end = i + 1 < cues.length ? Math.min(c.start + c.len, Math.max(c.start + 1, cues[i + 1].start)) : c.start + c.len;
        add(cat([u16(body.length), body]), end - Math.max(c.start, clock));
        clock = end;
      }
      Object.assign(t, { sizes, deltas, where, mediaStart: 0, keys: sizes.map(() => true), startSec,
        duration: deltas.reduce((a, c) => a + c, 0), group: 2, enabled: tr.forced });
      t.presented = t.duration;
    }
    out.push(t);
  }
  if (!out.some((t) => t.kind === "video")) throw new ConvertError("This video has no picture frames.");

  // Line the tracks up: a track that starts later than the first gets an empty edit before it.
  const t0 = Math.min(...out.map((t) => t.startSec));
  const movieScale = 1000;
  for (const t of out) t.startDelay = t.startSec - t0 > 0.0005 ? t.startSec - t0 : 0;
  const movieDur = Math.max(...out.map((t) => Math.round(t.presented * movieScale / t.timescale) + Math.round(t.startDelay * movieScale)));

  const ftyp = box("ftyp", fourcc("isom"), u32(512), fourcc("isom"), fourcc("iso2"), fourcc("iso6"), fourcc("mp41"));
  const build = (offsetOf) => {
    const mvhd = full("mvhd", 1, 0, u64(0), u64(0), u32(movieScale), u64(movieDur), u32(0x10000), u16(0x100), new Uint8Array(10),
      MATRIX, new Uint8Array(24), u32(out.length + 1));
    return box("moov", mvhd, out.map((t) => trak(t, movieScale, t.where.map(offsetOf))));
  };
  const sizing = build(() => 0);
  const mdatHead = 16;
  const dataStart = ftyp.length + sizing.length + mdatHead;
  const subStart = dataStart + (mediaEnd - mediaStart);
  const moov = build((w) => (typeof w === "number" ? dataStart + (w - mediaStart) : subStart + w.sub));
  if (moov.length !== sizing.length) throw new Error("internal: index size changed");
  const subs = cat(subBytes);
  const mdatSize = mdatHead + (mediaEnd - mediaStart) + subs.length;
  const head = cat([ftyp, moov, u32(1), fourcc("mdat"), u64(mdatSize)]);

  const parts = [head, blob.slice(mediaStart, mediaEnd)];
  const recipe = [{ bytes: head }, { from: mediaStart, to: mediaEnd }];
  if (subs.length) { parts.push(subs); recipe.push({ bytes: subs }); }
  const result = new Blob(parts, { type: "video/mp4" });
  result.plan = recipe;
  if (onProgress) onProgress(1);
  return { blob: result, name: outName(name), leftOut };
}
