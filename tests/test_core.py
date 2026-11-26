import json
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from shalinx.audio import has_audible_audio
from shalinx.artwork import thumbnail_url
from shalinx.database import HistoryStore, database_path
from shalinx.provider import HostedProvider, RecognitionError, parse_audd_response


class ProviderTests(unittest.TestCase):
    def test_unicode_result_and_complete_metadata(self):
        payload = {"status": "success", "result": {
            "title": "夜に駆ける", "artist": "YOASOBI", "album": "THE BOOK",
            "release_date": "2020-01-01", "song_link": "https://example.com/song",
            "extra": {"script": "日本語"},
        }}
        song = parse_audd_response(payload)
        self.assertEqual(song.title, "夜に駆ける")
        self.assertEqual(song.metadata, payload)

    def test_no_match_and_api_error(self):
        self.assertIsNone(parse_audd_response({"status": "success", "result": None}))
        with self.assertRaisesRegex(RecognitionError, "invalid token"):
            parse_audd_response({"status": "error", "error": {"error_message": "invalid token"}})

    def test_hosted_provider_sends_user_jwt_and_no_audd_token(self):
        with tempfile.TemporaryDirectory() as folder:
            audio = Path(folder) / "capture.wav"
            audio.write_bytes(b"test wav")
            provider = HostedProvider("https://example.supabase.co", "public-key", "user-jwt", "request-uuid")
            response = BytesIO(json.dumps({
                "version": 1, "code": "match", "monthly_remaining": 29,
                "result": {"title": "Track", "artist": "Band", "song_link": "https://lis.tn/Track"},
            }).encode())
            with patch("shalinx.provider.urlopen", return_value=response) as urlopen:
                match = provider.recognize(audio)
            request = urlopen.call_args.args[0]
            self.assertEqual(request.full_url, "https://example.supabase.co/functions/v1/recognize")
            self.assertEqual(request.get_header("Authorization"), "Bearer user-jwt")
            self.assertEqual(request.get_header("Apikey"), "public-key")
            self.assertEqual(request.get_header("X-shalinx-request-id"), "request-uuid")
            self.assertEqual(request.data, b"test wav")
            self.assertEqual(match.artist, "Band")
            self.assertEqual(provider.monthly_remaining, 29)

    def test_hosted_provider_never_retries_ambiguous_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            audio = Path(folder) / "capture.wav"
            audio.write_bytes(b"wav")
            provider = HostedProvider("https://example.supabase.co", "public-key", "jwt", "uuid")
            with patch("shalinx.provider.urlopen", side_effect=URLError("timeout")) as urlopen:
                with self.assertRaisesRegex(RecognitionError, "will not retry automatically"):
                    provider.recognize(audio)
            self.assertEqual(urlopen.call_count, 1)

    def test_hosted_provider_maps_quota_and_auth_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            audio = Path(folder) / "capture.wav"
            audio.write_bytes(b"wav")
            provider = HostedProvider("https://example.supabase.co", "public-key", "jwt", "uuid")
            for status, code, message in ((429, "rate_limited", "wait a minute"),
                                          (503, "paused", "paused"),
                                          (401, "unauthorized", "Sign in again")):
                error = HTTPError(provider.url, status, "error", {},
                                  BytesIO(json.dumps({"code": code}).encode()))
                with patch("shalinx.provider.urlopen", side_effect=error):
                    with self.assertRaisesRegex(RecognitionError, message):
                        provider.recognize(audio)


class HistoryTests(unittest.TestCase):
    def test_persistence_order_and_unicode(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite3"
            store = HistoryStore(path)
            first = parse_audd_response({"status": "success", "result": {
                "title": "First", "artist": "Artist", "extra": "α"}})
            second = parse_audd_response({"status": "success", "result": {
                "title": "夜に駆ける", "artist": "YOASOBI"}})
            store.add(first)
            store.add(second)
            rows = HistoryStore(path).recent()
            self.assertEqual([row["title"] for row in rows], ["夜に駆ける", "First"])
            self.assertEqual(json.loads(rows[1]["metadata_json"])["result"]["extra"], "α")
            self.assertTrue(rows[0]["recognized_at"])

    def test_xdg_location(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"XDG_DATA_HOME": "/tmp/shalinx-test-data"}):
            self.assertEqual(database_path(), Path("/tmp/shalinx-test-data/shalinx/history.sqlite3"))


class AudioTests(unittest.TestCase):
    def test_silence_and_signal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "audio.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(44100)
                output.writeframes(b"\x00\x00" * 1000)
            self.assertFalse(has_audible_audio(path))
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(44100)
                output.writeframes(b"\xe8\x03" * 1000)
            self.assertTrue(has_audible_audio(path))


class ArtworkTests(unittest.TestCase):
    def test_audd_thumbnail_url(self):
        self.assertEqual(thumbnail_url("https://lis.tn/KAOIJUČER"),
                         "https://lis.tn/KAOIJUČER?thumb")
        self.assertEqual(thumbnail_url("https://lis.tn/Song?t=15"),
                         "https://lis.tn/Song?t=15&thumb")
        self.assertIsNone(thumbnail_url("https://example.com/Song"))
        self.assertIsNone(thumbnail_url(None))


if __name__ == "__main__":
    unittest.main()
