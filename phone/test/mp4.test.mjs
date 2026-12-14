// Tests for the phone cleaning engine, run with: node --test phone/test/
// Needs ffmpeg, ffprobe and exiftool (to make sample videos and to check the results independently).
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, writeFileSync, readFileSync, openAsBlob } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { analyze, clean, summarize, sampleRanges } from "../mp4.js";

const here = dirname(fileURLToPath(import.meta.url));
const fx = join(here, "fixtures");
const work = mkdtempSync(join(tmpdir(), "clarity-phone-"));

before(() => {
  if (!existsSync(join(fx, "live.webm"))) execFileSync(join(here, "make-fixtures.sh"), { stdio: "ignore" });
});

const open = (name) => openAsBlob(join(fx, name));

async function cleanTo(name, profile) {
  const blob = await open(name);
  const res = await clean(blob, profile);
  const out = join(work, `${profile}-${name}`);
  writeFileSync(out, Buffer.from(await res.blob.arrayBuffer()));
  return { res, out, inSize: blob.size };
}

function tags(file) {
  const j = JSON.parse(execFileSync("exiftool", ["-j", "-a", "-G1", "-n", file]).toString())[0];
  return j;
}
const has = (t, re) => Object.keys(t).some((k) => re.test(k) && t[k] !== "" && t[k] !== "0000:00:00 00:00:00");

function streamhash(file, map) {
  return execFileSync("ffmpeg", ["-v", "error", "-i", file, ...map.flatMap((m) => ["-map", m]), "-c", "copy",
    "-f", "streamhash", "-hash", "sha256", "-"]).toString();
}
function decodes(file) {
  const err = execFileSync("ffmpeg", ["-v", "error", "-xerror", "-i", file, "-f", "null", "-"], { stdio: ["ignore", "pipe", "pipe"] });
  return err.toString() === "";
}
const streams = (file) => JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_streams", "-of", "json", file]).toString()).streams;

const LOCATION = /GPS|Location/i;
const DEVICE = /:(Make|Model|Software|SoftwareVersion|Encoder)$/;
const OWNER = /:(Author|Artist|Copyright)$/;
const TITLES = /:(Title|Comment|Description)$/;
const KEYDATE = /Keys:CreationDate|UserData:(ContentCreateDate|DateTimeOriginal)/;
const HEADER_DATES = /(QuickTime:(Create|Modify)Date|Track\d+:(Track|Media)(Create|Modify)Date)$/;

const VIDEOS = ["iphone.mov", "android.mp4", "faststart.mp4", "gpstrack.mp4"];

test("finds the planted details", async () => {
  const cats = async (n) => new Set((await analyze(await open(n))).findings.map((f) => f.category));
  const iphone = await cats("iphone.mov");
  for (const c of ["location", "device", "dates", "titles"]) assert.ok(iphone.has(c), `iphone ${c}`);
  const android = await cats("android.mp4");
  for (const c of ["location", "device", "owner", "dates", "titles"]) assert.ok(android.has(c), `android ${c}`);
  const fast = await cats("faststart.mp4");
  for (const c of ["location", "device", "owner", "titles"]) assert.ok(fast.has(c), `faststart ${c}`);
  assert.ok((await cats("gpstrack.mp4")).has("location"));
  const info = await analyze(await open("android.mp4"));
  const model = info.findings.find((f) => f.label === "Model");
  assert.equal(model.value, "SM-S918B");
  assert.ok(summarize(info.findings)[0].category === "location");
});

test("turns away files it can't clean", async () => {
  const info = await analyze(await open("notes.txt"));
  assert.equal(info.ok, false);
  assert.match(info.error, /MP4, MOV, 3GP, MKV or WebM/);
  const half = (await open("android.mp4")).slice(0, 60000);
  const cut = await analyze(half);
  assert.equal(cut.ok, false);
});

for (const name of VIDEOS) {
  test(`Private removes everything identifying from ${name}, picture and sound untouched`, async () => {
    const { out, inSize } = await cleanTo(name, "private");
    const src = join(fx, name);
    const t = tags(out);
    assert.equal(readFileSync(out).length, inSize, "same size");
    for (const re of [LOCATION, DEVICE, OWNER, TITLES, KEYDATE, HEADER_DATES]) {
      const left = Object.keys(t).filter((k) => re.test(k) && t[k] && t[k] !== "0000:00:00 00:00:00" && t[k] !== 0);
      assert.deepEqual(left, [], `${re} left: ${left.map((k) => `${k}=${t[k]}`).join(", ")}`);
    }
    assert.equal(streamhash(out, ["0:v", "0:a"]), streamhash(src, ["0:v", "0:a"]), "same picture and sound");
    assert.ok(decodes(out), "plays without errors");
    const again = await analyze(await openAsBlob(out));
    assert.deepEqual(again.findings, [], "nothing left to find");
  });
}

test("the metadata track is removed and its data wiped", async () => {
  const before = readFileSync(join(fx, "gpstrack.mp4"));
  assert.ok(before.includes("LAT 40.7484"));
  const { out } = await cleanTo("gpstrack.mp4", "location");
  const after = readFileSync(out);
  assert.ok(!after.includes("LAT 40.7"), "GPS text gone from the file");
  assert.deepEqual(streams(out).map((s) => s.codec_type), ["video", "audio"]);
});

test("No location keeps the device and title", async () => {
  const { out } = await cleanTo("iphone.mov", "location");
  const t = tags(out);
  assert.ok(!has(t, LOCATION), "no GPS");
  assert.equal(t["Keys:Make"], "Apple");
  assert.equal(t["Keys:Title"], "Fireworks");
  assert.ok(has(t, HEADER_DATES), "dates kept");
  const { out: out2 } = await cleanTo("android.mp4", "location");
  const t2 = tags(out2);
  assert.ok(!has(t2, LOCATION));
  assert.equal(t2["UserData:Model"], "SM-S918B");
});

test("Clean removes device and owner, keeps location, dates and titles", async () => {
  const { out } = await cleanTo("android.mp4", "clean");
  const t = tags(out);
  assert.ok(!has(t, DEVICE) && !has(t, OWNER), "no device or owner");
  assert.ok(has(t, LOCATION), "location kept");
  assert.equal(t["UserData:Title"], "Park");
  assert.ok(has(t, HEADER_DATES));
  const { out: out2 } = await cleanTo("iphone.mov", "clean");
  const t2 = tags(out2);
  assert.ok(!has(t2, DEVICE));
  assert.ok(t2["Keys:GPSCoordinates"], "Apple location key kept");
  assert.equal(t2["Keys:Title"], "Fireworks");
});

test("the original is never changed", async () => {
  const before = readFileSync(join(fx, "iphone.mov"));
  await cleanTo("iphone.mov", "private");
  assert.ok(readFileSync(join(fx, "iphone.mov")).equals(before));
});

test("sample positions match ffprobe's packet positions", async () => {
  for (const name of ["android.mp4", "faststart.mp4", "iphone.mov"]) {
    const info = await analyze(await open(name));
    const traks = info.moov.kids.filter((k) => k.type === "trak");
    const pk = JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_packets", "-show_entries",
      "packet=stream_index,pos,size", "-of", "json", join(fx, name)]).toString()).packets;
    traks.forEach((t, i) => {
      const want = pk.filter((p) => p.stream_index === i).map((p) => [+p.pos, +p.pos + +p.size])
        .sort((a, b) => a[0] - b[0]);
      const merged = [];
      for (const r of want) {
        const l = merged[merged.length - 1];
        if (l && r[0] <= l[1]) l[1] = Math.max(l[1], r[1]); else merged.push([...r]);
      }
      assert.deepEqual(sampleRanges(t), merged, `${name} track ${i}`);
    });
  }
});

const real = process.env.CLARITY_SAMPLE_MOV || "";
test("a sample video of your own (set CLARITY_SAMPLE_MOV)", { skip: !real || !existsSync(real) }, async () => {
  const blob = await openAsBlob(real);
  const res = await clean(blob, "private");
  const out = join(work, "real.mov");
  writeFileSync(out, Buffer.from(await res.blob.arrayBuffer()));
  const t = tags(out);
  assert.ok(!has(t, LOCATION) && !has(t, DEVICE));
  assert.equal(streamhash(out, ["0:v", "0:a?"]), streamhash(real, ["0:v", "0:a?"]));
});
