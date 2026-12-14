#!/usr/bin/env bash
# Makes small sample phone videos with planted location, device, owner, date and title details.
# Needs ffmpeg and exiftool. Output: phone/test/fixtures/
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$here/fixtures"
rm -rf "$out"; mkdir -p "$out"
cd "$out"

src=(-f lavfi -i "testsrc2=size=320x240:rate=30:duration=3" -f lavfi -i "sine=frequency=440:duration=3")
enc=(-c:v libx264 -preset veryfast -pix_fmt yuv420p -g 30 -c:a aac -b:a 64k -shortest)

# 1. iPhone-style MOV: Apple keys (location, make, model, software, date) plus XMP GPS.
ffmpeg -loglevel error -y "${src[@]}" "${enc[@]}" -movflags use_metadata_tags \
  -metadata "com.apple.quicktime.location.ISO6709=+40.7484-073.9857+010.000/" \
  -metadata "com.apple.quicktime.make=Apple" \
  -metadata "com.apple.quicktime.model=iPhone 15 Pro" \
  -metadata "com.apple.quicktime.software=17.5.1" \
  -metadata "com.apple.quicktime.creationdate=2024-07-04T21:15:00-0400" \
  -metadata "com.apple.quicktime.title=Fireworks" \
  -metadata creation_time=2024-07-05T01:15:00Z \
  iphone.mov
exiftool -q -overwrite_original -XMP-exif:GPSLatitude=40.7484 -XMP-exif:GPSLatitudeRef=N \
  -XMP-exif:GPSLongitude=73.9857 -XMP-exif:GPSLongitudeRef=W iphone.mov

# 2. Android-style MP4: QuickTime udta strings (©xyz location, make, model, author, title, comment).
ffmpeg -loglevel error -y "${src[@]}" "${enc[@]}" \
  -metadata location="+40.7484-073.9857/" -metadata make=samsung -metadata model=SM-S918B \
  -metadata author="Sam Rivera" -metadata title="Park" -metadata comment="first try" \
  -metadata creation_time=2024-08-12T14:15:00Z \
  -f mov android.mp4

# 3. Same as 2, index at the front (how apps write "fast start" files), as a real .mp4 muxer file.
ffmpeg -loglevel error -y "${src[@]}" "${enc[@]}" -movflags +faststart \
  -metadata title="Park" -metadata artist="Sam Rivera" -metadata creation_time=2024-08-12T14:15:00Z \
  faststart.mp4
exiftool -q -overwrite_original -Keys:Make=Google -Keys:Model="Pixel 8" \
  -UserData:GPSCoordinates="40.7484 N, 73.9857 W" faststart.mp4 || true

# 4. A video with a timed-metadata track (like Apple's location track or GoPro GPS).
#    Built as a text track, then its handler is relabeled 'meta' so the cleaner treats it as one.
printf '1\n00:00:00,000 --> 00:00:01,000\nLAT 40.7484 LON -73.9857\n\n2\n00:00:01,000 --> 00:00:02,000\nLAT 40.7485 LON -73.9856\n\n3\n00:00:02,000 --> 00:00:03,000\nLAT 40.7486 LON -73.9855\n' > track.srt
ffmpeg -loglevel error -y "${src[@]}" -i track.srt -map 0:v -map 1:a -map 2:s "${enc[@]}" -c:s mov_text \
  -metadata creation_time=2024-09-01T12:00:00Z gpstrack.mp4
rm track.srt
python3 - gpstrack.mp4 <<'PY'
import sys
p = sys.argv[1]
b = bytearray(open(p, 'rb').read())
i = 0; n = 0
while True:
    i = b.find(b'hdlr', i + 1)
    if i < 0: break
    if b[i+12:i+16] == b'sbtl' or b[i+12:i+16] == b'text':
        b[i+12:i+16] = b'meta'; n += 1
open(p, 'wb').write(b)
assert n, 'no text handler found'
PY

# 6. MKV made from the Android-style video: tags, a title, track names, a date, the program that wrote it.
ffmpeg -loglevel error -y -i android.mp4 -c copy -map_metadata 0 \
  -metadata title="Park" -metadata DATE_RECORDED="2024-08-12" -metadata ARTIST="Sam Rivera" -metadata COMMENT="first try" \
  -metadata:s:v:0 title="Pixel camera" -metadata:s:a:0 title="Mic" -metadata:s:v:0 ENCODER="Google Pixel 8" \
  phone.mkv

# 7. The same with a cover picture attached (each section carries a CRC-32, as ffmpeg writes them).
ffmpeg -loglevel error -y -f lavfi -i color=red:s=64x64 -frames:v 1 cover.jpg
ffmpeg -loglevel error -y -i phone.mkv -c copy -attach cover.jpg \
  -metadata:s:t:0 mimetype=image/jpeg -metadata:s:t:0 filename=cover.jpg cover.mkv

# 8. A live WebM recording: clusters with no length written.
ffmpeg -loglevel error -y -f lavfi -i "testsrc2=size=160x120:rate=15:duration=2" -c:v libvpx -b:v 200k \
  -metadata title="Live" -metadata location="+40.7484-073.9857/" -live 1 -f webm live.webm

# 9. A long MKV with thousands of clusters and its tags at the end, as ffmpeg writes a movie.
#    Reading its details must not mean reading the whole file.
ffmpeg -loglevel error -y -f lavfi -i "testsrc2=size=160x120:rate=5:duration=300" -c:v libx264 -preset ultrafast -b:v 400k \
  -metadata title="Long one" -metadata ARTIST="Sam Rivera" -metadata:s:v:0 title="Pixel camera" \
  -cluster_time_limit 100 long.mkv

# 5. Not a video at all.
printf 'hello, not a video' > notes.txt
ls -l
