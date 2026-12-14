// The MKV and WebM part of the engine, checked against ffmpeg and ffprobe on sample files.
// Run after make-fixtures.sh (npm test runs it if the samples are missing).
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, writeFileSync, readFileSync, openAsBlob } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { analyze, clean } from "../mp4.js";
import { voidElement, tagCategory } from "../mkv.js";

const here = dirname(fileURLToPath(import.meta.url));
const fx = join(here, "fixtures");
const work = mkdtempSync(join(tmpdir(), "clarity-mkv-"));

before(() => {
  if (!existsSync(join(fx, "long.mkv"))) execFileSync(join(here, "make-fixtures.sh"), { stdio: "ignore" });
});

const open = (name) => openAsBlob(join(fx, name));
async function cleanTo(name, profile) {
  const blob = await open(name);
  const res = await clean(blob, profile);
  const out = join(work, `${profile}-${name}`);
  writeFileSync(out, Buffer.from(await res.blob.arrayBuffer()));
  return { res, out, inSize: blob.size };
}
const probe = (file) => JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_format", "-show_streams", "-of", "json", file]).toString());
const allTags = (file) => {
  const j = probe(file);
  return [j.format.tags || {}, ...j.streams.map((s) => s.tags || {})].flatMap((t) => Object.entries(t))
    .filter(([, v]) => v !== "").map(([k, v]) => `${k.toUpperCase()}=${v}`);
};
const frames = (file, maps) => execFileSync("ffmpeg", ["-v", "error", "-i", file, ...maps.flatMap((m) => ["-map", m]),
  "-c", "copy", "-f", "framemd5", "-"]).toString().split("\n").filter((l) => l && !l.startsWith("#")).join("\n");

// Every CRC-32 in the file's sections must still match what it covers.
function crcs(file) {
  const b = readFileSync(file);
  const vint = (o, id) => {
    const f = b[o]; const n = Math.clz32(f) - 23;
    let v = id ? f : f & (0xff >> n);
    for (let i = 1; i < n; i++) v = v * 256 + b[o + i];
    return [v, n];
  };
  const hdr = (o) => { const [i, n] = vint(o, true); const [s, m] = vint(o + n, false); return [i, n + m, s]; };
  const table = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = (a, z) => { let c = 0xffffffff; for (let i = a; i < z; i++) c = table[(c ^ b[i]) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const masters = new Set([0x1549a966, 0x1654ae6b, 0x1254c367, 0x1941a469, 0xae, 0x7373, 0x63c0, 0x67c8, 0x61a7, 0x114d9b74, 0x1c53bb6b, 0x1043a770]);
  let seen = 0, bad = 0;
  const visit = (d, e) => {
    const kids = [];
    for (let o = d; o < e;) { const [i, h, s] = hdr(o); if (o + h + s > e) return; kids.push([i, o + h, o + h + s]); o += h + s; }
    if (kids[0] && kids[0][0] === 0xbf) { seen++; if (crc(kids[0][2], e) !== b.readUInt32LE(kids[0][1])) bad++; }
    for (const [i, kd, ke] of kids) if (masters.has(i)) visit(kd, ke);
  };
  let [, h0, s0] = hdr(0); let o = h0 + s0;
  const [, hs] = hdr(o); o += hs;
  while (o < b.length) {
    const [i, h, s] = hdr(o);
    if (s >= 2 ** 56 - 1) break;
    if (masters.has(i)) visit(o + h, o + h + s);
    o += h + s;
  }
  return { seen, bad };
}

test("finds the details inside MKV and WebM files", async () => {
  const cats = async (n) => new Set((await analyze(await open(n))).findings.map((f) => f.category));
  const phone = await cats("phone.mkv");
  for (const c of ["location", "device", "owner", "dates", "titles", "other"]) assert.ok(phone.has(c), `phone.mkv ${c}`);
  const cover = (await analyze(await open("cover.mkv"))).findings;
  assert.ok(cover.some((f) => f.label === "Attached picture" && f.value === "cover.jpg"));
  const live = await cats("live.webm");
  for (const c of ["location", "titles"]) assert.ok(live.has(c), `live.webm ${c}`);
});

test("Private leaves no details, and the picture and sound are untouched", async () => {
  for (const [name, maps] of [["phone.mkv", ["0:v", "0:a"]], ["cover.mkv", ["0:v:0", "0:a"]], ["live.webm", ["0:v"]]]) {
    const { res, out, inSize } = await cleanTo(name, "private");
    assert.equal(res.blob.size, inSize, `${name} same size`);
    assert.deepEqual(res.kept, [], `${name} nothing found afterwards`);
    const left = allTags(out).filter((t) => !/^(DURATION|MAJOR_BRAND|MINOR_VERSION|COMPATIBLE_BRANDS)=/.test(t));
    assert.deepEqual(left, [], `${name} ffprobe sees no details`);
    assert.equal(frames(out, maps), frames(join(fx, name), maps), `${name} same frames`);
    const raw = readFileSync(out);
    for (const s of ["Sam Rivera", "40.7484", "samsung", "SM-S918B", "Pixel camera", "first try", "Lavf"]) {
      assert.equal(raw.indexOf(s), -1, `${name} still holds ${s}`);
    }
    const c = crcs(out);
    assert.equal(c.bad, 0, `${name} checksums`);
    if (name !== "live.webm") assert.ok(c.seen > 0, `${name} has checksums to check`);
  }
  const cover = readFileSync(join(fx, "cover.jpg")).subarray(0, 64);
  assert.equal(readFileSync(join(work, "private-cover.mkv")).indexOf(cover), -1, "cover picture gone");
  assert.equal(probe(join(work, "private-cover.mkv")).streams.length, 2, "cover picture no longer a stream");
});

test("Clean and No location keep what they say they keep", async () => {
  const clean1 = await cleanTo("phone.mkv", "clean");
  const t = allTags(clean1.out).join("\n");
  assert.match(t, /TITLE=Park/);
  assert.match(t, /LOCATION=\+40\.7484/);
  assert.match(t, /DATE_RECORDED=2024-08-12/);
  assert.doesNotMatch(t, /samsung|SM-S918B|Sam Rivera|Google Pixel/);
  const loc = await cleanTo("phone.mkv", "location");
  const u = allTags(loc.out).join("\n");
  assert.doesNotMatch(u, /40\.7484/);
  assert.match(u, /MAKE=samsung/);
  assert.match(u, /ARTIST=Sam Rivera/);
  for (const r of [clean1, loc]) assert.equal(crcs(r.out).bad, 0);
});

test("Void elements fill exactly the space they replace", () => {
  for (const len of [2, 3, 9, 126, 127, 128, 129, 130, 16383, 16384, 16385, 1 << 21, (1 << 21) + 3]) {
    const v = voidElement(len);
    assert.equal(v.length, len);
    assert.equal(v[0], 0xec);
    const n = Math.clz32(v[1]) - 23;
    let size = v[1] & (0xff >> n);
    for (let i = 2; i <= n; i++) size = size * 256 + v[i];
    assert.equal(1 + n + size, len, `length ${len}`);
    assert.ok(v.subarray(1 + n).every((x) => x === 0));
  }
});

test("tag names sort into the right kinds", () => {
  assert.equal(tagCategory("COM.APPLE.QUICKTIME.LOCATION.ISO6709"), "location");
  assert.equal(tagCategory("COM.APPLE.QUICKTIME.MODEL"), "device");
  assert.equal(tagCategory("_STATISTICS_WRITING_APP"), "device");
  assert.equal(tagCategory("_STATISTICS_WRITING_DATE_UTC"), "dates");
  assert.equal(tagCategory("CREATION_TIME"), "dates");
  assert.equal(tagCategory("ARTIST"), "owner");
  assert.equal(tagCategory("TITLE"), "titles");
  assert.equal(tagCategory("DURATION"), null);
  assert.equal(tagCategory("BPS"), null);
});

test("a damaged MKV is refused, not cleaned", async () => {
  const b = readFileSync(join(fx, "phone.mkv"));
  const cut = new Blob([b.subarray(0, Math.floor(b.length / 2))]);
  const info = await analyze(cut);
  assert.equal(info.ok, false);
});

test("a long MKV loads by reading only its details, not the whole movie", async () => {
  const real = await open("long.mkv");
  let reads = 0, bytes = 0;
  const counted = {
    size: real.size, type: real.type,
    slice(a, b) { const s = real.slice(a, b); reads++; bytes += s.size; return s; },
  };
  const info = await analyze(counted);
  assert.equal(info.ok, true);
  const packets = execFileSync("ffprobe", ["-v", "error", "-select_streams", "v", "-count_packets",
    "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", join(fx, "long.mkv")]).toString().trim();
  assert.ok(Number(packets) > 1000, "the sample should be long");
  assert.ok(reads < 30, `${reads} reads`);
  assert.ok(bytes < 3 * 1024 * 1024, `${bytes} bytes read of ${real.size}`);
  const labels = info.findings.map((f) => `${f.label}=${f.value}`);
  assert.ok(labels.some((l) => l.includes("Sam Rivera")), "finds the tag at the end of the file");
  assert.ok(labels.some((l) => l.includes("Long one")), "finds the title");

  const { res, out, inSize } = await cleanTo("long.mkv", "private");
  assert.equal(res.blob.size, inSize);
  assert.equal(crcs(out).bad, 0);
  const text = readFileSync(out).toString("latin1");
  for (const s of ["Sam Rivera", "Long one", "Pixel camera", "Lavf"]) assert.ok(!text.includes(s), `${s} left in`);
  assert.equal(frames(out, ["0:v"]), frames(join(fx, "long.mkv"), ["0:v"]));
});
