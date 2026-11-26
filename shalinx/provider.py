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
