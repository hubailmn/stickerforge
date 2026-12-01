"""Video handling (mp4/mov/webm) built on a bundled ffmpeg binary."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from typing import List, Optional

from PIL import Image

from . import config

_fmpeg_cache: Optional[str] = None


class VideoError(Exception):
    """Raised when a video cannot be probed or decoded."""


def ffmpeg_exe() -> str:
    """Locate ffmpeg: env override, then PATH, then the bundled imageio-ffmpeg."""
    global _fmpeg_cache
    if _fmpeg_cache:
        return _fmpeg_cache
    if config.FFMPEG_PATH and os.path.exists(config.FFMPEG_PATH):
        _fmpeg_cache = config.FFMPEG_PATH
        return _fmpeg_cache
    system = shutil.which("ffmpeg")
    if system:
        _fmpeg_cache = system
        return _fmpeg_cache
    try:
        import imageio_ffmpeg

        _fmpeg_cache = imageio_ffmpeg.get_ffmpeg_exe()
        return _fmpeg_cache
    except Exception as exc:  # pragma: no cover - environment dependent
        raise VideoError(
            "ffmpeg not found. Install it with `pip install imageio-ffmpeg` "
            "or `brew install ffmpeg`."
        ) from exc


def ffmpeg_available() -> bool:
    try:
        ffmpeg_exe()
        return True
    except VideoError:
        return False


def write_temp(data: bytes, suffix: str = ".mp4") -> str:
    handle = tempfile.NamedTemporaryFile(prefix="sf-src-", suffix=suffix, delete=False)
    try:
        handle.write(data)
    finally:
        handle.close()
    return handle.name


def _probe_with_ffmpeg(path: str):
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-protocol_whitelist", "file,pipe", "-i", path],
        capture_output=True,
        text=True,
        timeout=30,
    )
    text = proc.stderr or ""
    duration = 0.0
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if match:
        duration = (
            int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
        )
    fps = config.DEFAULT_TARGET_FPS
    match = re.search(r"(\d+(?:\.\d+)?)\s*fps", text)
    if match:
        try:
            fps = float(match.group(1))
        except ValueError:
            pass
    width = height = 0
    match = re.search(r"(\d{2,5})x(\d{2,5})", text)
    if match:
        width, height = int(match.group(1)), int(match.group(2))
    return duration, fps, width, height, bool(re.search(r"Stream .*Audio:", text))


def probe(path: str) -> dict:
    """Return width, height, fps and duration (seconds) for a video file."""
    # One ffmpeg process reports everything we need (ffmpeg_exe() already falls
    # back to the bundled imageio-ffmpeg binary).
    meta = probe_media(path)

    if not meta["width"] or not meta["height"]:
        raise VideoError("could not read video metadata")
    return meta


def probe_media(path: str) -> dict:
    duration, fps, width, height, has_audio = _probe_with_ffmpeg(path)
    if not width and not has_audio:
        raise VideoError("could not read media metadata")
    return dict(width=width, height=height, fps=fps, duration=duration, has_audio=has_audio)


def number(value, name: str, minimum: float, maximum: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum:g} and {maximum:g}")
    return value


def clip_bounds(meta: dict, start=None, end=None):
    duration = meta["duration"]
    if duration <= 0:
        raise ValueError("Media duration is unknown; upload a different file.")
    start = number(start if start is not None else 0, "Start", 0, max(0, duration - 0.05))
    end = number(end if end is not None else min(duration, start + 10), "End", 0, duration)
    if end - start < 0.05 - 1e-6:
        raise ValueError("End must be at least 0.05 seconds after start.")
    return start, min(end, start + config.WHATSAPP_MAX_DURATION_MS / 1000)


def crop_filter(crop, width: int, height: int) -> str:
    """Normalized crop coordinates, shared by sticker and MP4 encoders."""
    if crop is None:
        return ""
    if not isinstance(crop, dict):
        raise ValueError("Crop must contain x, y, width and height.")
    x = number(crop.get("x"), "Crop x", 0, 1)
    y = number(crop.get("y"), "Crop y", 0, 1)
    w = number(crop.get("width"), "Crop width", 0.01, 1)
    h = number(crop.get("height"), "Crop height", 0.01, 1)
    if x + w > 1.000001 or y + h > 1.000001:
        raise ValueError("Crop must stay inside the video.")
    # Even dimensions and coordinates keep H.264 and WebP crops identical.
    cw, ch = max(2, int(w * width) // 2 * 2), max(2, int(h * height) // 2 * 2)
    cx = min(int(x * width) // 2 * 2, width - cw)
    cy = min(int(y * height) // 2 * 2, height - ch)
    return f"crop={cw}:{ch}:{cx}:{cy},"


def extract_frames(
    path: str,
    start: float,
    end: float,
    fps: float,
    max_frames: int,
    size: int = config.STICKER_SIZE,
    crop=None,
) -> List[Image.Image]:
    """Decode [start, end) to a list of RGBA PIL frames scaled to fit `size`."""
    outdir = tempfile.mkdtemp(prefix="sf-frames-")
    try:
        span = max(end - start, 0.05)
        meta = probe(path) if crop else None
        prefix = crop_filter(crop, meta["width"], meta["height"]) if crop else ""
        command = [
            ffmpeg_exe(),
            "-v",
            "error",
            "-y",
            "-ss",
            f"{max(start, 0):.3f}",
            "-protocol_whitelist", "file,pipe",
            "-i",
            path,
            "-t",
            f"{span:.3f}",
            "-vf",
            f"{prefix}fps={max(fps, 0.1):.4f},scale={size}:{size}:force_original_aspect_ratio=decrease",
            "-frames:v",
            str(max(int(max_frames), 1)),
            os.path.join(outdir, "f_%05d.png"),
        ]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise VideoError(f"ffmpeg failed: {(proc.stderr or '').strip()[:300]}")
        frames: List[Image.Image] = []
        for name in sorted(os.listdir(outdir)):
            with Image.open(os.path.join(outdir, name)) as image:
                frames.append(image.convert("RGBA").copy())
        return frames
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def thumbnail(path: str, at: float = 0.0, size: int = 256) -> Optional[bytes]:
    outdir = tempfile.mkdtemp(prefix="sf-thumb-")
    try:
        output = os.path.join(outdir, "thumb.png")
        command = [
            ffmpeg_exe(),
            "-v",
            "error",
            "-y",
            "-ss",
            f"{max(at, 0):.3f}",
            "-protocol_whitelist", "file,pipe",
            "-i",
            path,
            "-frames:v",
            "1",
            "-vf",
            f"scale={size}:{size}:force_original_aspect_ratio=decrease",
            output,
        ]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0 or not os.path.exists(output):
            return None
        with open(output, "rb") as handle:
            return handle.read()
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def render_clip(data: bytes, *, trim_start=None, trim_end=None, crop=None,
                fps=15, audio_mode="original", audio_data=None, audio_start=0,
                volume=1, padding=config.DEFAULT_PADDING) -> bytes:
    """Render a bounded, browser-playable MP4. WebP packs remain silent."""
    if audio_mode not in ("original", "custom", "mute"):
        raise ValueError("Choose original, custom, or mute audio.")
    with tempfile.TemporaryDirectory(prefix="sf-edit-") as directory:
        source = os.path.join(directory, "source")
        output = os.path.join(directory, "clip.mp4")
        with open(source, "wb") as handle:
            handle.write(data)
        meta = probe(source)
        start, end = clip_bounds(meta, trim_start, trim_end)
        fps = number(fps, "Frame rate", config.MIN_TARGET_FPS, config.WHATSAPP_MAX_FPS)
        volume = number(volume, "Volume", 0, 2)
        padding = int(number(padding, "Padding", 0, 120))
        prefix = crop_filter(crop, meta["width"], meta["height"])
        command = [ffmpeg_exe(), "-v", "error", "-y", "-ss", str(start),
                   "-protocol_whitelist", "file,pipe", "-i", source]
        has_audio = meta["has_audio"] and audio_mode == "original"
        if audio_mode == "custom":
            if not audio_data:
                raise ValueError("Add a custom sound first.")
            sound = os.path.join(directory, "sound")
            with open(sound, "wb") as handle:
                handle.write(audio_data)
            sound_meta = probe_media(sound)
            if not sound_meta["has_audio"]:
                raise ValueError("The selected sound has no audio track.")
            offset = number(audio_start, "Sound start", 0, max(0, sound_meta["duration"] - 0.05))
            command += ["-ss", str(offset), "-protocol_whitelist", "file,pipe", "-i", sound]
            has_audio = True
        inner = config.STICKER_SIZE - padding * 2
        command += ["-map", "0:v:0", "-vf",
                    f"{prefix}fps={fps},scale={inner}:{inner}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                    "pad=512:512:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p"]
        if has_audio:
            command += ["-map", "1:a:0" if audio_mode == "custom" else "0:a:0",
                        "-af", f"asetpts=PTS-STARTPTS,volume={volume},apad", "-c:a", "aac", "-b:a", "128k"]
        else:
            command += ["-an"]
        command += ["-t", str(end - start), "-movflags", "+faststart", "-threads", "2", output]
        try:
            proc = subprocess.run(command, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise VideoError("Clip rendering timed out; try a smaller source.") from exc
        if proc.returncode:
            raise VideoError(f"Could not render clip: {proc.stderr.strip()[:300]}")
        with open(output, "rb") as handle:
            return handle.read()
