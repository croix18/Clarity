Clarity
=======

Double-click Clarity.exe to start. Everything it needs (Python, Qt, FFmpeg, ExifTool) is in this
folder, so nothing else has to be installed, and it never goes online.

Keep the folder together: Clarity.exe won't run if it's moved out on its own. To put Clarity in
the Start menu, run the Clarity setup file instead.

Windows may show "Windows protected your PC" the first time, because this build isn't signed.
Click "More info", then "Run anyway".

Where things go
- Originals replaced by a clean-up wait in "_Clarity Holding" inside the folder you chose.
- Duplicates you set aside wait in "_Clarity Quarantine" in the same folder.
- Nothing in either folder is deleted until you choose "Delete for good" in Set aside.
- Settings, history and the log are in %LOCALAPPDATA%\Clarity.

Third-party licenses are in the licenses folder. FFmpeg is LGPL/GPL software from ffmpeg.org,
ExifTool is by Phil Harvey, and the DM Sans and DM Serif Display fonts are under the SIL Open
Font License.
