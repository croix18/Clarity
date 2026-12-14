// MKV to MP4, checked against ffmpeg and ffprobe: every picture and sound frame must come through byte for
// byte at the same time, and the MP4 must play without errors.
import { test, before } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync, readFileSync, openAsBlob } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { convertMkv, checkConvert } from "../convert.js";

const work = mkdtempSync(join(tmpdir(), "clarity-convert-"));
const at = (n) => join(work, n);
const ff = (...args) => execFileSync("ffmpeg", ["-v", "error", "-y", ...args], { cwd: work });
const has = (cmd) => { try { execFileSync(cmd, ["--version"], { stdio: "ignore" }); return true; } catch { return false; } };

before(() => {
  ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24000/1001:duration=12", "-f", "lavfi", "-i", "sine=f=440:duration=12:sample_rate=48000",
    "-ac", "2", "-c:v", "libx264", "-bf", "3", "-g", "48", "-b:v", "300k", "-c:a", "aac", "-b:a", "96k", "base.mkv");
  writeFileSync(at("s.srt"), "1\n00:00:01,000 --> 00:00:03,000\n<i>Hello</i> there\n\n2\n00:00:05,000 --> 00:00:07,500\nSecond line\nand more\n");
  ff("-i", "base.mkv", "-i", "s.srt", "-map", "0", "-map", "1", "-c", "copy", "-c:s", "srt", "-metadata:s:s:0", "language=eng", "subs.mkv");
  ff("-i", "base.mkv", "-c:v", "copy", "-c:a", "ac3", "-b:a", "192k", "ac3.mkv");
  ff("-i", "base.mkv", "-c:v", "libx265", "-x265-params", "log-level=none", "-c:a", "eac3", "-b:a", "192k", "hevc.mkv");
  ff("-i", "base.mkv", "-c:v", "copy", "-c:a", "libopus", "-b:a", "96k", "opus.mkv");
  ff("-i", "base.mkv", "-c:v", "copy", "-c:a", "libmp3lame", "mp3.mkv");
  ff("-i", "base.mkv", "-map", "0:v", "-map", "0:a", "-map", "0:a", "-c:v", "copy", "-c:a:0", "copy", "-c:a:1", "dca", "-strict", "-2",
    "-metadata:s:a:1", "language=fre", "dts.mkv");
  ff("-i", "base.mkv", "-map", "0:v", "-map", "0:a", "-c:v", "copy", "-c:a", "dca", "-strict", "-2", "dtsonly.mkv");
  ff("-i", "base.mkv", "-map", "0:v", "-map", "0:a", "-map", "0:a", "-c", "copy", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=spa",
    "-disposition:a:0", "0", "-disposition:a:1", "default", "multi.mkv");
  ff("-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15:duration=2", "-c:v", "libvpx", "-b:v", "200k", "vp8.webm");
  // A movie's worth of frames (an hour at 30 fps, plus its sound), kept tiny so it's quick to make.
  ff("-f", "lavfi", "-i", "testsrc2=size=32x32:rate=30", "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000", "-t", "3600",
    "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "8k", "-c:a", "aac", "-ac", "1", "-b:a", "16k", "hour.mkv");
  if (has("mkvmerge")) execFileSync("mkvmerge", ["-q", "-o", at("laced.mkv"), at("ac3.mkv")]);
});

async function convert(name) {
  const res = await convertMkv(await openAsBlob(at(name)), name);
  const out = at(res.name);
  writeFileSync(out, Buffer.from(await res.blob.arrayBuffer()));
  return { res, out };
}
// Each frame's size and checksum, in order.
const packets = (file, map) => execFileSync("ffmpeg", ["-v", "error", "-i", file, "-map", map, "-c", "copy", "-f", "framemd5", "-"], { maxBuffer: 1 << 30 }).toString()
  .split("\n").filter((l) => l && !l.startsWith("#")).map((l) => l.split(",").slice(4, 6).join(",").trim()); // size and checksum; side data (like priming to skip) may differ
const times = (file, sel) => execFileSync("ffprobe", ["-v", "error", "-select_streams", sel, "-show_entries", "packet=pts_time", "-of", "csv=p=0", file])
  .toString().split("\n").map((x) => parseFloat(x)).filter((x) => !Number.isNaN(x)).sort((a, b) => a - b);
const streams = (file) => JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_streams", "-of", "json", file]).toString()).streams;
const decodeErrors = (file) => execFileSync("ffmpeg", ["-v", "error", "-i", file, "-map", "0:v", "-map", "0:a?", "-f", "null", "-"], { stdio: ["ignore", "pipe", "pipe"] }).toString();

function sameFrames(src, out, maps) {
  for (const m of maps) {
    const a = packets(src, m), b = packets(out, m);
    assert.equal(b.length, a.length, `${m} frame count`);
    assert.deepEqual(b, a, `${m} frames`);
  }
}
function sameTimes(src, out, sels) {
  for (const s of sels) {
    const a = times(src, s), b = times(out, s);
    assert.equal(b.length, a.length);
    // The MKV keeps times to the millisecond; the MP4 keeps them exact.
    const worst = Math.max(...a.map((x, i) => Math.abs(x - b[i] - (a[0] - b[0]))));
    assert.ok(worst < 0.0011, `${s} times off by ${worst}`);
  }
}

for (const [name, codecs] of [["base.mkv", ["h264", "aac"]], ["ac3.mkv", ["h264", "ac3"]], ["hevc.mkv", ["hevc", "eac3"]],
  ["opus.mkv", ["h264", "opus"]], ["mp3.mkv", ["h264", "mp3"]]]) {
  test(`${name} becomes an MP4 with every frame the same`, async () => {
    const { res, out } = await convert(name);
    assert.equal(res.name, name.replace(".mkv", ".mp4"));
    assert.deepEqual(res.leftOut, []);
    assert.deepEqual(streams(out).map((s) => s.codec_name), codecs);
    assert.equal(decodeErrors(out), "");
    sameFrames(at(name), out, ["0:v", "0:a"]);
    sameTimes(at(name), out, ["v", "a"]);
  });
}

test("the recipe makes exactly the same file", async () => {
  const src = readFileSync(at("hevc.mkv"));
  const { res } = await convert("hevc.mkv");
  const built = Buffer.concat(res.blob.plan.map((p) => (p.bytes ? Buffer.from(p.bytes) : src.subarray(p.from, p.to))));
  assert.ok(built.equals(Buffer.from(await res.blob.arrayBuffer())));
});

test("text subtitles come along, at the right times, without styling tags", async () => {
  const { out } = await convert("subs.mkv");
  const s = streams(out);
  assert.deepEqual(s.map((x) => x.codec_name), ["h264", "aac", "mov_text"]);
  assert.equal(s[2].tags.language, "eng");
  const srt = execFileSync("ffmpeg", ["-v", "error", "-i", out, "-map", "0:s", "-f", "srt", "-"]).toString();
  assert.match(srt, /Hello there/);
  assert.doesNotMatch(srt, /<i>/);
  assert.match(srt, /Second line\r?\nand more/);
  // The picture starts slightly after zero in this MKV; the subtitles keep their place relative to it.
  const v0 = times(at("subs.mkv"), "v")[0];
  const cue = srt.match(/(\d\d):(\d\d):(\d\d),(\d\d\d) -->/);
  const cueAt = +cue[3] + cue[4] / 1000;
  assert.ok(Math.abs(cueAt - (1 - v0)) < 0.002, `first cue at ${cueAt}`);
  sameFrames(at("subs.mkv"), out, ["0:v", "0:a"]);
});

test("sound MP4 can't hold is left out and named; the rest comes along", async () => {
  const { res, out } = await convert("dts.mkv");
  assert.deepEqual(res.leftOut, ["DTS sound (fre)"]);
  assert.deepEqual(streams(out).map((s) => s.codec_name), ["h264", "aac"]);
  sameFrames(at("dts.mkv"), out, ["0:v", "0:a:0"]);
});

test("a video whose only sound is DTS is refused, with a reason", async () => {
  const check = await checkConvert(await openAsBlob(at("dtsonly.mkv")));
  assert.equal(check.ok, false);
  assert.match(check.error, /DTS/);
  await assert.rejects(convert("dtsonly.mkv"), /DTS/);
});

test("a picture MP4 can't hold is refused", async () => {
  await assert.rejects(convert("vp8.webm"), /VP8/);
});

test("the default sound track stays the default, with its language", async () => {
  const { out } = await convert("multi.mkv");
  const a = streams(out).filter((s) => s.codec_type === "audio");
  assert.deepEqual(a.map((s) => [s.tags.language, s.disposition.default]), [["eng", 0], ["spa", 1]]);
});

test("laced sound, as mkvmerge writes it", { skip: !has("mkvmerge") && "mkvmerge isn't installed" }, async () => {
  const { out } = await convert("laced.mkv");
  assert.equal(decodeErrors(out), "");
  sameFrames(at("laced.mkv"), out, ["0:v", "0:a"]);
  sameTimes(at("laced.mkv"), out, ["v", "a"]);
});

test("a movie with hundreds of thousands of frames converts, even with a phone browser's small stack", () => {
  // Phone browsers give a page far less stack than Node; this runs the converter with a small one.
  const script = `import { convertMkv } from ${JSON.stringify(new URL("../convert.js", import.meta.url).href)};
    import { openAsBlob, writeFileSync } from "node:fs";
    const r = await convertMkv(await openAsBlob(${JSON.stringify(at("hour.mkv"))}), "hour.mkv");
    writeFileSync(${JSON.stringify(at("hour.mp4"))}, Buffer.from(await r.blob.arrayBuffer()));`;
  const run = spawnSync(process.execPath, ["--stack-size=64", "--input-type=module", "-e", script], { encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  sameFrames(at("hour.mkv"), at("hour.mp4"), ["0:v", "0:a"]);
});

test("a long movie converts in a few reads", async () => {
  const real = await openAsBlob(join(import.meta.dirname, "fixtures", "long.mkv"));
  let reads = 0;
  const counted = { size: real.size, type: "", slice(a, b) { reads++; return real.slice(a, b); } };
  const res = await convertMkv(counted, "long.mkv");
  assert.ok(reads < 12, `${reads} reads`);
  assert.equal(res.blob.plan.length, 2);
});
