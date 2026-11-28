"""Interchangeable music recognition provider interface and AudD implementation."""

from dataclasses import dataclass
import json
import mimetypes
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


class RecognitionError(Exception):
    pass


@dataclass(frozen=True)
class Song:
    title: str
    artist: str
    album: str | None
    release_date: str | None
    song_link: str | None
    metadata: dict[str, Any]


class RecognitionProvider(Protocol):
    def recognize(self, audio_path: Path) -> Song | None: ...


class AudDProvider:
    endpoint = "https://api.audd.io/"

    def __init__(self, token: str):
        self.token = token

    def recognize(self, audio_path: Path) -> Song | None:
        if not self.token:
            raise RecognitionError("Set AUDD_API_TOKEN before identifying a song.")
        boundary = f"shalinx-{uuid4().hex}"
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"api_token\"\r\n\r\n{self.token}\r\n".encode(),
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
             f"filename=\"{audio_path.name}\"\r\nContent-Type: "
             f"{mimetypes.guess_type(audio_path.name)[0] or 'audio/wav'}\r\n\r\n").encode(),
            audio_path.read_bytes(),
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        request = Request(
            self.endpoint, data=b"".join(parts), method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.load(response)
        except HTTPError as exc:
            raise RecognitionError(f"AudD returned HTTP {exc.code}.") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise RecognitionError("Could not reach AudD. Check your network connection.") from exc
        except (ValueError, UnicodeError) as exc:
            raise RecognitionError("AudD returned an unreadable response.") from exc
        return parse_audd_response(payload)


class HostedProvider:
    """Call the authenticated Edge Function; never send a client AudD token."""

    def __init__(self, url: str, publishable_key: str, access_token: str, request_id: str):
        self.url = url.rstrip("/") + "/functions/v1/recognize"
        self.publishable_key = publishable_key
        self.access_token = access_token
        self.request_id = request_id
        self.monthly_remaining: int | None = None

    def recognize(self, audio_path: Path) -> Song | None:
        request = Request(
            self.url, data=audio_path.read_bytes(), method="POST",
            headers={
                "Content-Type": "audio/wav",
                "apikey": self.publishable_key,
                "Authorization": f"Bearer {self.access_token}",
                "X-Shalinx-Request-Id": self.request_id,
            },
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.load(response)
        except HTTPError as exc:
            try:
                payload = json.loads(exc.read(16_384))
                code = payload.get("code") if isinstance(payload, dict) else None
                remaining = payload.get("monthly_remaining") if isinstance(payload, dict) else None
                if isinstance(remaining, int) and remaining >= 0:
                    self.monthly_remaining = remaining
            except (ValueError, UnicodeError):
                code = None
            if exc.code == 401 or code == "unauthorized":
                raise RecognitionError("Session expired. Sign in again.") from exc
            messages = {
                "paused": "Hosted recognition is paused.",
                "rate_limited": "Please wait a minute before identifying another song.",
                "monthly_exhausted": "Your monthly recognition allowance is used up.",
                "global_exhausted": "Hosted recognition is temporarily unavailable.",
                "duplicate": "This request was already submitted. Start a new identification if needed.",
                "consent_required": "Confirm age 16+, Terms and Privacy Policy in Account settings before identifying songs.",
                "invalid_audio": "The recording format was rejected.",
                "audio_too_large": "The recording is too large.",
                "upstream_failure": "Recognition service failed. This attempt may count toward your allowance.",
            }
            raise RecognitionError(messages.get(code, "Hosted recognition is unavailable.")) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise RecognitionError(
                "Connection failed. This attempt may have counted; it will not retry automatically."
            ) from exc
        except (ValueError, UnicodeError) as exc:
            raise RecognitionError("Recognition service returned an unreadable response.") from exc
        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise RecognitionError("Recognition service returned an unexpected response.")
        remaining = payload.get("monthly_remaining")
        self.monthly_remaining = remaining if isinstance(remaining, int) and remaining >= 0 else None
        if payload.get("code") == "no_match":
            return None
        if payload.get("code") != "match":
            raise RecognitionError("Hosted recognition is unavailable.")
        return parse_audd_response({"status": "success", "result": payload.get("result")})


def parse_audd_response(payload: Any) -> Song | None:
    if not isinstance(payload, dict):
        raise RecognitionError("AudD returned an unexpected response.")
    if payload.get("status") != "success":
        error = payload.get("error")
        message = error.get("error_message") if isinstance(error, dict) else None
        raise RecognitionError(f"AudD error: {message or 'request failed'}")
    result = payload.get("result")
    if result is None:
        return None
    if not isinstance(result, dict) or not result.get("title") or not result.get("artist"):
        raise RecognitionError("AudD returned incomplete song information.")
    return Song(
        title=str(result["title"]), artist=str(result["artist"]),
        album=str(result["album"]) if result.get("album") else None,
        release_date=str(result["release_date"]) if result.get("release_date") else None,
        song_link=str(result["song_link"]) if result.get("song_link") else None,
        metadata=payload,
    )
