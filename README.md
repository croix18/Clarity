# Clarity

A local video library cleaner for Windows. Pick a folder and Clarity:

1. **Scans** every video and reports what it finds: the real format whatever the extension, codecs,
   resolution, frame rate, HDR, rotation, dates, location data, device details, audio and subtitle
   tracks, and damaged, empty or mislabeled files. Scanning never changes anything.
2. **Cleans** with a choice of profiles (Preservation, Clean, Private, Compatibility, Space Saver, Fix
   names only). Lossless unless you choose otherwise; every result is checked against the original
   before the original is set aside.
3. **Names movies and shows** from what file and folder names already say:
   `Movies/Inception (2010)/Inception (2010).mkv` and
   `Shows/The Office (US)/Season 02/The Office (US) - S02E03 - The Fire.mkv`. Subtitles move with
   their video. Nothing is looked up online, and home videos (IMG_, VID_, dated names) are left alone.
4. **Converts to MP4**: puts MKV and other videos into MP4 without touching the picture. Sound MP4 can't hold
   (DTS, TrueHD) becomes AAC, text subtitles come along, and picture subtitles are left out and named.
5. **Finds duplicates**, exact and look-alike, shows them side by side and suggests which copy to keep.
   Extra copies go to a Quarantine folder, not the bin.

Everything is journaled and can be undone. Nothing is deleted until you choose **Delete for good**.
Clarity never uses the network.

- First run: [docs/FIRST_RUN.md](docs/FIRST_RUN.md)
- Windows build: [packaging/README.md](packaging/README.md)
- Phone app: [phone/README.md](phone/README.md). A web app that removes location, device and other
  details from videos on an iPhone or Android phone, with the same Private, Clean and No location
  rules, without uploading anything, and converts MKV to MP4 without re-encoding.
- Android app: [android/README.md](android/README.md). The phone cleaner plus naming and sorting of
  movies and shows in a folder you choose, with Undo. GitHub builds the APK.

## Running from source

Needs Python 3.11+, FFmpeg, FFprobe and ExifTool on the PATH (or in a `bin` folder next to the repo).

```
pip install PySide6
python -m clarity            # or: python -m clarity "D:\Videos"
python -m pytest tests       # 26 tests, about a minute
python tools/make_library.py /tmp/lib --big   # a synthetic test library
```
