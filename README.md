# StickerForge

Build WhatsApp sticker packs from **images, GIFs, and videos** — on your computer,
with a live WhatsApp preview and a video timeline trimmer — then export a
`.wastickers` file you can import on Android **or iPhone**.

## Why this exists

WhatsApp's "copy a link → import pack" flow is **Android only**. iOS has no pack
import inside WhatsApp itself. StickerForge produces a `.wastickers` archive — the
open format that apps like **Sticker Maker** and **Wemoji** import and push into
WhatsApp on iPhone.

StickerForge handles the fiddly parts:

- Fits every sticker to **512×512** with transparent padding
- Encodes to **animated WebP** under the **500 KB** cap (static: 100 KB)
- Caps animated stickers to **~10 seconds** and re-encodes with a **bisection quality
  search** (the same approach sticker-convert uses) so you keep the most quality that fits
- **Trims video/MP4** to the segment you want, at the frame rate you choose
- **Crops video** to a square with zoom and horizontal/vertical positioning
- **Edits sound for MP4 clips**: original audio, replacement sound, or mute, with
  a sound start offset and volume control
- Caps frame counts, merges durations, and flattens to static only as a last resort
- Shows an **in-browser phone mockup** of your pack before exporting

## Limits it enforces

| | Value |
|---|---|
| Size | 512×512 px, transparent |
| Animated | ≤ 500 KB, ≤ 10 s, 5–30 fps |
| Static | ≤ 100 KB |
| Max stickers / pack | 30 |
| Padding | 8 px |

These mirror WhatsApp's own bounds (as encoded in `sticker-convert`'s WhatsApp
preset). Tune them in `stickerforge/config.py`.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`imageio-ffmpeg` ships a static **ffmpeg** binary, so video support works without
Homebrew. To use your own ffmpeg instead, set `STICKERFORGE_FFMPEG=/path/to/ffmpeg`
(or just have `ffmpeg` on `PATH`; it takes priority).

Verify WebP support:

```bash
python -c "from PIL import features; print(features.check('webp'), features.check('webp_anim'))"
```

## Web app (paste links → trim → preview → export)

```bash
python -m stickerforge.web
```

Open <http://127.0.0.1:5000>:

1. Paste image/GIF/video URLs, public YouTube/platform links **or** upload files,
   then **Add sources** (50 MB per source).
2. For each video, scrub the timeline and set **start** / **end** (or use the
   playhead buttons), choose a target **fps**, and watch the clip length stay under
   the 10 s badge. You can also enter exact seconds. The selection stays within
   10 seconds; moving its end forward shifts its start when needed.
3. Optionally select **Crop to square** and adjust zoom/position. Choose the
   video’s sound, **Add my own sound**, or **Mute**. Custom sound can come from an
   uploaded audio/video file or a public platform/direct-media link. Select its
   starting second and volume, then **Render clip preview** → **Download MP4**.
4. Set a title/author (and optionally padding / max frames), then **Build silent sticker pack**.
5. The phone mockup fills with your stickers — click one to "send" it, drag to
   reorder, star one to make the pack cover.
6. **Download selected pack**.

### Sound and WhatsApp compatibility

The editor produces two distinct outputs:

- **`.wastickers`** contains silent WebP stickers, including the selected video
  trim and crop. WebP has no audio track. Sound settings apply to MP4 only.
- **MP4** contains the trimmed/cropped 512×512 video with original or replacement
  sound (or mute). MP4 is a video download, **not a native WhatsApp sound sticker**.
  Its padding is black because this MP4 format does not preserve transparency.

WhatsApp’s [published third-party sticker requirements](https://github.com/WhatsApp/stickers/blob/main/Android/README.md#sticker-art-and-app-requirements)
specify WebP and a maximum animation duration of 10 seconds. Native sound-sticker
import is not implemented: a published audio-capable import specification is
needed before the app can promise compatibility with that feature.

Source playback shows the original video with a crop guide. The rendered preview
applies the actual crop, padding, volume, and sound replacement. Replacement sound
starts at the beginning of the selected clip, from your chosen sound offset;
shorter audio is padded with silence and longer audio is cut to the clip length.
Changing settings invalidates the rendered preview until you render again.

### Platform links

`yt-dlp` resolves public single-video links from YouTube, Vimeo, TikTok, Instagram,
X/Twitter, Reddit, and Facebook. Video imports prefer direct HTTP media up to 720p;
separate video/audio streams are downloaded and combined locally. Sound links
prefer an audio-only stream. Extractor requests and downloaded streams use capped,
host-checked HTTP requests, including checks on redirects.

Platform availability depends on the site and server IP. Private, login-gated,
bot-protected, live, playlist, DRM, and manifest-only sources are not supported.
If a site rejects a link, upload the media file instead. YouTube may require a
sign-in/bot check on hosting-provider IPs. Keep `yt-dlp` current when a platform
changes its extraction flow (`pip install -U yt-dlp`).

Environment variables: `STICKERFORGE_HOST`, `STICKERFORGE_PORT`, `STICKERFORGE_DEBUG`,
`STICKERFORGE_FFMPEG`, `STICKERFORGE_ALLOW_PRIVATE_HOSTS` (`1` to fetch from localhost/LAN).

## Command line

```bash
python -m stickerforge.cli -t "Cats" -a "you" -o cats.wastickers \
  https://example.com/cat1.gif https://example.com/cat2.png

python -m stickerforge.cli -t "Clips" -o clips.wastickers \
  --trim-start 2.0 --trim-end 5.0 --fps 12 movie.mp4

python -m stickerforge.cli -l sources.txt -t "Mix" -o mix.wastickers
```

Options: `--padding`, `--max-frames`, `--static`, `--trim-start`, `--trim-end`, `--fps`.

## Importing on iPhone

1. AirDrop the `.wastickers` file to your iPhone (or iCloud/Files).
2. Install **Sticker Maker** (sticker.ly) or **Wemoji**.
3. Share the file into that app, then **Add to WhatsApp**.

Android works the same way; WhatsApp's own link-import is Android-only and not required.

## What's inside a `.wastickers` file

```
author.txt      plain-text author name
title.txt       plain-text pack title
cover.png       96×96 pack cover
000.webp        first sticker (512×512)
001.webp        second sticker
...
```

## Tests

```bash
python -m unittest discover -s tests -v
```

Video tests are skipped automatically when ffmpeg is unavailable.

## Project layout

```
stickerforge/
  config.py       limits and defaults
  converter.py    image/GIF/video -> WebP, bisection quality search, frame capping
  video.py        ffmpeg probe / frame extraction / thumbnails
  platforms.py    guarded public-platform media resolution via yt-dlp
  fetcher.py      URL and local-file retrieval with guards
  pack.py         .wastickers archive + cover generation
  cli.py          command-line interface
  web.py          Flask API + app factory
  templates/      index.html
  static/         app.js, styles.css
tests/            unittest suite
```

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/analyze` | multipart (`urls`, `files`) → probe each source, store it, return metadata + thumbnails |
| `POST` | `/api/build` | JSON `{title, author, padding, max_frames, sources:[{sid, trim_start, trim_end, fps, keep_animation}]}` → pack JSON (also accepts a legacy multipart form) |
| `GET` | `/api/source/<sid>/thumb.png` | source thumbnail |
| `GET` | `/api/source/<sid>/media` | stored source playback, with byte-range support |
| `POST` | `/api/audio` | multipart `file` or `url` → sound ID, duration, playback URL |
| `POST` | `/api/clip` | JSON `{sid, trim_start, trim_end, fps, crop, audio_mode, audio_sid, audio_start, volume, padding}` → MP4 preview/download URLs |
| `GET` | `/api/clip/<id>` | rendered MP4; `?download=1` downloads it |
| `GET` | `/api/pack/<id>/sticker/<sid>.webp` | sticker preview |
| `GET` | `/api/pack/<id>/cover.png` | pack cover |
| `POST` | `/api/pack/<id>/order` | `{"order": [sid...], "cover": sid}` |
| `GET` | `/api/pack/<id>/download` | download `.wastickers` |
| `GET` | `/api/health` | ffmpeg/webp availability |

Build source entries also accept `crop: {x, y, width, height}` in normalized
0–1 coordinates; omit it to fit the whole video. `audio_mode` is `original`,
`custom`, or `mute`; custom mode needs an `audio_sid` from `/api/audio`.
`audio_start` is in seconds and `volume` ranges from 0 to 2 (100% = 1).
The clip endpoint validates edits and caps their duration to 10 seconds.

Sources, packs, and rendered clips are held in bounded in-memory stores and expire
after one hour (or earlier if their store fills). Re-add an expired source or sound;
render an expired clip again. Python 3.10+ is required.

## Credits

Limits and the bisection compression approach are informed by
[laggykiller/sticker-convert](https://github.com/laggykiller/sticker-convert) (GPL-2.0).
StickerForge is an independent, MIT-licensed implementation and shares no code with it.

## License

MIT
