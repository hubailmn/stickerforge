"""Exercise real encoded audio, crop, timing, and the editor's API contract."""

import array
import io
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from PIL import Image

from stickerforge import platforms, video
from stickerforge import fetcher
from stickerforge.converter import convert
from stickerforge.fetcher import FetchError
from stickerforge.web import create_app
from test_hardening import FakeResponse, webp_frame_durations


def encoded_fixture(audio_only=False):
    with tempfile.TemporaryDirectory() as directory:
        output = os.path.join(directory, "sound.wav" if audio_only else "source.mp4")
        command = [video.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i"]
        if audio_only:
            command += ["sine=frequency=880:duration=0.8"]
        else:
            command += ["testsrc=size=320x240:rate=10:duration=12", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=12", "-pix_fmt", "yuv420p", "-c:a", "aac"]
        subprocess.run(command + [output], check=True, capture_output=True)
        with open(output, "rb") as handle:
            return handle.read()


def metadata(data):
    path = video.write_temp(data)
    try:
        return video.probe_media(path)
    finally:
        os.unlink(path)


def pcm(data, start=0.1, duration=0.2):
    path = video.write_temp(data)
    try:
        result = subprocess.run([video.ffmpeg_exe(), "-v", "error", "-ss", str(start), "-i", path,
                                 "-t", str(duration), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
                                check=True, capture_output=True)
        values = array.array("h")
        values.frombytes(result.stdout)
        return values
    finally:
        os.unlink(path)


def frequency(values):
    crossings = sum(a <= 0 < b for a, b in zip(values, values[1:]))
    return crossings * 16000 / len(values)


@unittest.skipUnless(video.ffmpeg_available(), "ffmpeg unavailable")
class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clip = encoded_fixture()
        cls.sound = encoded_fixture(audio_only=True)

    def setUp(self):
        self.client = create_app().test_client()
        response = self.client.post("/api/analyze", data={"files": (io.BytesIO(self.clip), "demo.mp4")})
        self.assertEqual(response.status_code, 200, response.data)
        self.source = response.get_json()["sources"][0]

    def test_original_audio_crop_and_download(self):
        self.assertTrue(self.source["has_audio"])
        media = self.client.get(self.source["media_url"], headers={"Range": "bytes=0-31"})
        self.assertEqual(media.status_code, 206)
        self.assertEqual(media.data, self.clip[:32])
        crop = dict(x=0.25, y=0, width=0.5, height=2 / 3)
        response = self.client.post("/api/clip", json=dict(sid=self.source["sid"], trim_start=1,
                                   trim_end=2, fps=10, crop=crop, audio_mode="original", volume=0.5))
        self.assertEqual(response.status_code, 200, response.data)
        result = response.get_json()
        clip = self.client.get(result["preview_url"])
        meta = metadata(clip.data)
        self.assertEqual((meta["width"], meta["height"]), (512, 512))
        self.assertAlmostEqual(meta["duration"], 1, delta=0.12)
        self.assertAlmostEqual(frequency(pcm(clip.data)), 440, delta=15)
        self.assertTrue(1000 < max(abs(v) for v in pcm(clip.data)) < 3000)
        download = self.client.get(result["download_url"])
        self.assertEqual(download.data, clip.data)
        self.assertIn("attachment", download.headers["Content-Disposition"])
        sticker = convert(self.clip, trim_start=1, trim_end=2, crop=crop, keep_animation=False, padding=8)
        path = video.write_temp(clip.data)
        try:
            frame = video.extract_frames(path, 0, 0.1, 10, 1)[0].convert("RGB")
        finally:
            os.unlink(path)
        image = Image.open(io.BytesIO(sticker.data)).convert("RGB")
        # Compare the same subject pixel after both encoders applied the crop.
        self.assertLess(sum(abs(a - b) for a, b in zip(frame.getpixel((256, 200)), image.getpixel((256, 200)))), 70)

    def test_custom_audio_replaces_original_and_pads_short_sound(self):
        audio = self.client.post("/api/audio", data={"file": (io.BytesIO(self.sound), "mine.wav")})
        self.assertEqual(audio.status_code, 200, audio.data)
        sound = audio.get_json()
        response = self.client.post("/api/clip", json=dict(sid=self.source["sid"], trim_start=1,
                                   trim_end=2.2, audio_mode="custom", audio_sid=sound["sid"], audio_start=0.2))
        self.assertEqual(response.status_code, 200, response.data)
        clip = self.client.get(response.get_json()["preview_url"]).data
        self.assertAlmostEqual(frequency(pcm(clip)), 880, delta=15)
        self.assertLess(max(abs(v) for v in pcm(clip, start=0.7, duration=0.1)), 20)
        self.assertAlmostEqual(metadata(clip)["duration"], 1.2, delta=0.12)

    def test_mute_and_duration_cap(self):
        result = video.render_clip(self.clip, trim_start=0, trim_end=12, audio_mode="mute", fps=5)
        meta = metadata(result)
        self.assertFalse(meta["has_audio"])
        self.assertLessEqual(meta["duration"], 10.1)
        sticker = convert(self.clip, trim_start=0, trim_end=10, fps=15, max_frames=20)
        self.assertAlmostEqual(sum(webp_frame_durations(sticker.data)), 10000, delta=100)

    def test_invalid_edits_are_actionable_errors(self):
        for edits in [dict(trim_start=-1), dict(trim_start=2, trim_end=1), dict(trim_start=float("nan")),
                      dict(audio_mode="custom", audio_sid="expired"), dict(audio_mode="invalid"),
                      dict(crop=dict(x=0.9, y=0, width=0.5, height=1)), dict(volume=9),
                      dict(crop=dict(x="0;movie=/etc/passwd", y=0, width=1, height=1))]:
            with self.subTest(edits=edits):
                response = self.client.post("/api/clip", json=dict(sid=self.source["sid"], **edits))
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("error", response.get_json())
        self.assertEqual(self.client.post("/api/clip", json=dict(sid="expired")).status_code, 404)
        self.assertEqual(self.client.post("/api/clip", json=dict(sid=[])).status_code, 400)
        self.assertEqual(self.client.get("/api/clip/expired").status_code, 404)
        bad_sound = self.client.post("/api/audio", data={"file": (io.BytesIO(b"invalid"), "bad.mp3")})
        self.assertEqual(bad_sound.status_code, 400)

    def test_distinct_edits_of_same_source_survive_pack_deduplication(self):
        response = self.client.post("/api/build", json=dict(sources=[
            dict(sid=self.source["sid"], trim_start=0, trim_end=1, audio_mode="original"),
            dict(sid=self.source["sid"], trim_start=1, trim_end=2),
        ]))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.get_json()["total_stickers"], 2)
        self.assertTrue(any("silent" in warning for warning in response.get_json()["warnings"]))

    def test_source_filename_cannot_select_an_active_content_type(self):
        response = self.client.post("/api/analyze", data={"files": (io.BytesIO(self.clip), "demo.html")})
        self.assertEqual(response.status_code, 200)
        media = self.client.get(response.get_json()["sources"][0]["media_url"])
        self.assertEqual(media.mimetype, "video/mp4")
        self.assertEqual(media.headers["X-Content-Type-Options"], "nosniff")


class PlatformTests(unittest.TestCase):
    def test_chunked_download_joins_contiguous_ranges(self):
        first = FakeResponse(status=206, body=b"abc")
        first.headers["Content-Range"] = "bytes 0-2/6"
        second = FakeResponse(status=206, body=b"def")
        second.headers["Content-Range"] = "bytes 3-5/6"
        session = mock.Mock()
        session.get.side_effect = [first, second]
        with mock.patch.object(fetcher, "_session", return_value=session):
            self.assertEqual(fetcher.fetch_chunked("http://93.184.216.34/video", chunk_size=3), b"abcdef")
        self.assertEqual([call.kwargs["headers"]["Range"] for call in session.get.call_args_list], ["bytes=0-2", "bytes=3-5"])

    def test_chunked_download_handles_ignored_and_invalid_ranges(self):
        session = mock.Mock()
        session.get.return_value = FakeResponse(body=b"whole-file")
        with mock.patch.object(fetcher, "_session", return_value=session):
            self.assertEqual(fetcher.fetch_chunked("http://93.184.216.34/video", chunk_size=3), b"whole-file")
            self.assertEqual(session.get.call_count, 1)
        for value in ("bytes 1-3/6", "bytes 0-2/1000", "invalid"):
            response = FakeResponse(status=206, body=b"abc")
            response.headers["Content-Range"] = value
            session.get.return_value = response
            with mock.patch.object(fetcher, "_session", return_value=session), self.assertRaises(FetchError):
                fetcher.fetch_chunked("http://93.184.216.34/video", max_bytes=10, chunk_size=3)

    def test_extractor_chunking_preference_is_honored(self):
        with mock.patch.object(platforms, "GuardedYoutubeDL") as downloader, mock.patch.object(platforms, "fetch_chunked", return_value=b"video") as fetch:
            downloader.return_value.__enter__.return_value.extract_info.return_value = dict(
                url="https://cdn.example/video.mp4", downloader_options=dict(http_chunk_size=10485760))
            self.assertEqual(platforms.fetch_media("https://youtube.com/watch?v=abc"), b"video")
            fetch.assert_called_once_with("https://cdn.example/video.mp4", max_bytes=50 * 1024 * 1024, headers=None)

    def test_extractor_preserves_default_headers_and_cookie_session(self):
        from yt_dlp.networking import Request
        with platforms.GuardedYoutubeDL(dict(quiet=True, http_headers={
            "User-Agent": "browser-default", "Accept-Language": "en-US,en"
        })) as downloader:
            with mock.patch.object(downloader.session, "request", return_value=FakeResponse(body=b"metadata")) as request:
                downloader.urlopen("http://93.184.216.34/metadata")
                headers = request.call_args.kwargs["headers"]
                self.assertEqual(headers["User-Agent"], "browser-default")
                self.assertEqual(headers["Accept-Language"], "en-US,en")
                self.assertIs(downloader.session.cookies, downloader.cookiejar)
                downloader.urlopen(Request("http://93.184.216.34/player", headers={"user-agent": "extractor-client"}))
                self.assertEqual(request.call_args.kwargs["headers"]["User-Agent"], "extractor-client")

    def test_platform_names_do_not_match_spoofed_hosts(self):
        self.assertTrue(platforms.is_platform("https://www.youtube.com/watch?v=abc"))
        self.assertFalse(platforms.is_platform("https://youtube.com.attacker.test/video"))

    def test_extracted_download_still_uses_guarded_fetch(self):
        with mock.patch.object(platforms, "GuardedYoutubeDL") as downloader, mock.patch.object(platforms, "fetch", return_value=b"video") as fetch:
            downloader.return_value.__enter__.return_value.extract_info.return_value = dict(url="https://cdn.example/video.mp4")
            self.assertEqual(platforms.fetch_media("https://youtube.com/watch?v=abc"), b"video")
            fetch.assert_called_once_with("https://cdn.example/video.mp4", allow_local=False,
                                          max_bytes=50 * 1024 * 1024, headers=None)

    def test_extractor_transport_rejects_private_hosts_and_files(self):
        from yt_dlp.networking.exceptions import TransportError
        with platforms.GuardedYoutubeDL(dict(quiet=True)) as downloader:
            for url in ("http://127.0.0.1/secret", "file:///etc/hostname"):
                with self.subTest(url=url), self.assertRaises(TransportError):
                    downloader.urlopen(url)

    def test_live_and_playlist_links_are_rejected(self):
        for info in (dict(_type="playlist"), dict(is_live=True)):
            with mock.patch.object(platforms, "GuardedYoutubeDL") as downloader:
                downloader.return_value.__enter__.return_value.extract_info.return_value = info
                with self.assertRaises(FetchError):
                    platforms.fetch_media("https://youtube.com/watch?v=abc")

    def test_extractor_redirect_to_private_host_is_blocked(self):
        from yt_dlp.networking.exceptions import TransportError
        with platforms.GuardedYoutubeDL(dict(quiet=True)) as downloader:
            with mock.patch.object(downloader.session, "request", return_value=FakeResponse(
                302, location="http://127.0.0.1/secret"
            )) as request:
                with self.assertRaises(TransportError):
                    downloader.urlopen("http://93.184.216.34/start")
                self.assertEqual(request.call_count, 1)
