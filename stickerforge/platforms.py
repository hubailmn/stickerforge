"""Resolve public platform pages without giving extractors unguarded network access."""

import io
import os
import subprocess
import tempfile
import time
from urllib.parse import urljoin, urlparse

import requests
from yt_dlp import YoutubeDL
from yt_dlp.networking import Request, Response
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import DownloadError
from yt_dlp.utils.networking import HTTPHeaderDict

from . import config, video
from .fetcher import FetchError, MAX_REDIRECTS, _guard_host, _read_capped, fetch, fetch_chunked

PLATFORMS = ("youtube.com", "youtu.be", "vimeo.com", "tiktok.com", "instagram.com",
             "twitter.com", "x.com", "reddit.com", "redd.it", "facebook.com", "fb.watch")


def is_platform(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == domain or host.endswith("." + domain) for domain in PLATFORMS)


class GuardedYoutubeDL(YoutubeDL):
    """All extractor HTTP requests use our capped, redirect-checked transport.

    Override the extractor's network entry point rather than allowing a fallback
    handler to silently bypass host checks. Downloads themselves also use fetch().
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.deadline = time.monotonic() + 90
        self.request_count = 0
        self.session = requests.Session()

    def close(self):
        self.session.close()
        super().close()

    def urlopen(self, req):
        req = Request(req) if isinstance(req, str) else req
        self.request_count += 1
        if self.request_count > 80 or time.monotonic() > self.deadline:
            raise TransportError("Platform lookup timed out; upload the file instead.")
        url, method, data = req.url, req.method, req.data
        # Match yt-dlp's transport semantics: extractor headers override browser
        # defaults case-insensitively, and extractor cookies survive between calls.
        headers = dict(HTTPHeaderDict(self.params["http_headers"], req.headers))
        self.session.cookies = req.extensions.get("cookiejar", self.cookiejar)
        try:
            for _ in range(MAX_REDIRECTS + 1):
                parsed = urlparse(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    raise FetchError("Only HTTP(S) platform requests are supported.")
                _guard_host(parsed.hostname)
                with self.session.request(method, url, data=data, headers=headers,
                                          timeout=config.FETCH_TIMEOUT, stream=True,
                                          allow_redirects=False) as response:
                    if response.is_redirect:
                        target = urljoin(url, response.headers["Location"])
                        if urlparse(target).netloc != parsed.netloc:
                            headers = {k: v for k, v in headers.items()
                                       if k.lower() not in ("authorization", "cookie")}
                        if response.status_code == 303 or (response.status_code in (301, 302) and method == "POST"):
                            method, data = "GET", None
                        url = target
                        continue
                    body = _read_capped(response, 5 * 1024 * 1024, url)
                    result = Response(io.BytesIO(body), url,
                                      {k: v for k, v in response.headers.items()
                                       if k.lower() not in ("content-encoding", "content-length")},
                                      status=response.status_code)
                    if response.status_code >= 400:
                        raise HTTPError(result)
                    return result
            raise FetchError("Too many platform redirects.")
        except (FetchError, requests.RequestException) as exc:
            raise TransportError(str(exc)) from exc


def fetch_media(url: str, *, audio=False) -> bytes:
    if not is_platform(url):
        return fetch(url, allow_local=False)
    options = dict(quiet=True, no_warnings=True, noplaylist=True,
                   skip_download=True, cachedir=False, socket_timeout=config.FETCH_TIMEOUT,
                   retries=1, extractor_retries=1,
                   format="bestaudio[protocol=https]/best[protocol=https]" if audio else
                   "best[height<=720][protocol=https]/bestvideo[height<=720][protocol=https]+bestaudio[protocol=https]")
    try:
        with GuardedYoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=False)
        if not info or info.get("_type") in ("playlist", "multi_video") or info.get("is_live"):
            raise FetchError("Choose one recorded video, rather than a playlist or live stream.")
        formats = info.get("requested_formats") or [info]
        if len(formats) > 2:
            raise FetchError("Unsupported platform media format; upload the file instead.")
        blobs = []
        remaining = config.MAX_DOWNLOAD_BYTES
        for item in formats:
            headers = item.get("http_headers") or info.get("http_headers")
            if (item.get("downloader_options") or {}).get("http_chunk_size"):
                blob = fetch_chunked(item["url"], max_bytes=remaining, headers=headers)
            else:
                blob = fetch(item["url"], allow_local=False, max_bytes=remaining, headers=headers)
            remaining -= len(blob)
            blobs.append(blob)
        if len(blobs) == 1:
            return blobs[0]
        # Mux only local, guarded downloads. ffmpeg never sees a remote URL.
        with tempfile.TemporaryDirectory(prefix="sf-platform-") as directory:
            paths = [os.path.join(directory, name) for name in ("video", "audio", "media.mp4")]
            for path, blob in zip(paths, blobs):
                with open(path, "wb") as handle:
                    handle.write(blob)
            command = [video.ffmpeg_exe(), "-v", "error", "-y",
                       "-protocol_whitelist", "file,pipe", "-i", paths[0],
                       "-protocol_whitelist", "file,pipe", "-i", paths[1],
                       "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", paths[2]]
            result = subprocess.run(command, capture_output=True, timeout=90)
            if result.returncode or os.path.getsize(paths[2]) > config.MAX_DOWNLOAD_BYTES:
                raise FetchError("Could not combine platform video and audio; upload the file instead.")
            with open(paths[2], "rb") as handle:
                return handle.read()
    except (DownloadError, TransportError, KeyError, subprocess.TimeoutExpired) as exc:
        reason = str(exc)
        if any(term in reason.lower() for term in ("sign in", "not a bot", "login", "cookies")):
            reason = "This platform requires sign-in or a bot check from this server."
        else:
            reason = reason[:240]
        raise FetchError(f"Platform import failed. {reason} Try a public single-video link or upload the file.") from exc
