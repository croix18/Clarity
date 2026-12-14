# Clarity for phones

A small web app that removes hidden details from phone videos, on the phone itself. It works on iPhone and Android, installs to the home screen, and keeps working with no connection. Videos are never uploaded: the page has no server side, and its content security policy blocks it from sending anything anywhere.

## What it removes

| Profile | Removes | Keeps |
|---|---|---|
| Private (default) | Location, device, owner, dates, titles, every other detail | Picture and sound |
| Clean | Device (make, model, software) and owner | Location, date, titles |
| No location | Where it was filmed, including location tracks and XMP GPS | Everything else |

These match the Windows app's profiles of the same names. Compatibility and Space Saver stay on Windows, because they need re-encoding.

## How it works

`mp4.js` reads the MP4 / MOV / 3GP structure directly. It rebuilds the index (`moov`) without the removed details and pads it back to its original length, so the picture and sound bytes keep their exact positions and are never touched. Details stored outside the index (XMP packets, the samples of a location or motion track) are overwritten with zeros. The copy is built from slices of the original file, so even a long video isn't loaded into memory.

`mkv.js` does the same for MKV and WebM. Each detail (the title, the date, the programs that wrote the file, track names, tags, attached pictures) is turned into an EBML Void element of exactly the same length with its bytes zeroed, so nothing moves and the clusters, cues and seek index stay correct. Any CRC-32 in a changed section is worked out again.

`convert.js` turns an MKV into an MP4 without re-encoding. It reads the frame positions from the clusters and writes an MP4 index around them: the MP4 is a new header followed by one untouched stretch of the original file, so converting takes about as long as reading the MKV's index. H.264, HEVC and AV1 picture, and AAC, AC-3, E-AC-3, Opus and MP3 sound go in as they are; text subtitles become MP4 text subtitles. Sound MP4 can't hold (DTS, TrueHD, FLAC, Vorbis, PCM) and picture subtitles are left out and named on the card; if the only sound or the picture can't go in, the phone says so and the Windows app, which can re-encode, is the way to convert it. Titles, tags and other hidden details don't come along.

Before a copy is offered, the app reads it back and checks that it is the same size, that nothing the profile removes is left, and that every picture and sound table is byte-for-byte unchanged. If any check fails, no copy is offered and the original is untouched either way.

Saving: on iPhone, Save opens the share sheet (choose Save Video). In a phone browser on Android, Save downloads the file, and Share is there too. In the Android app, the app copies straight from the original file into Movies › Clarity and shows progress.

## Run and test

Any static web server works; installing to the home screen and offline use need HTTPS (or localhost).

```
cd phone
python3 -m http.server 8080        # then open http://localhost:8080
```

Tests need Node 22, ffmpeg, ffprobe and exiftool:

```
cd phone
npm run fixtures     # makes sample iPhone, Android, fast-start and GPS-track videos
npm install          # jsdom, for the screen test
npm test
```

The converter tests make MKVs with ffmpeg (and mkvmerge, if installed) and check that every picture and sound frame comes through byte for byte at the same time, that the MP4 plays without errors, and that what MP4 can't hold is left out or refused with a reason.

The engine tests check each cleaned copy with exiftool (nothing left), ffmpeg's streamhash (picture and sound identical), a full decode (plays without errors) and ffprobe's packet positions (the sample maths is right).

## Files

- `index.html`, `styles.css`, `app.js`: the screen
- `mp4.js`, `mkv.js`: the cleaning engines (no DOM, also run in Node)
- `convert.js`: MKV to MP4 without re-encoding
- `sw.js`: offline cache of the app's own files
- `manifest.webmanifest`, `icons/`: home-screen install (icons drawn by `tools/make_phone_icons.py`)
- `fonts/`: DM Sans and DM Serif Display (SIL Open Font License, see `fonts/OFL.txt`)
