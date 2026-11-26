"""Capture the default desktop output through PulseAudio's monitor source."""

from array import array
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Callable


class AudioCaptureError(Exception):
    pass


def default_monitor() -> str:
    try:
        result = subprocess.run(
            ["pactl", "get-default-sink"], capture_output=True, text=True,
            check=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AudioCaptureError("Could not find the default desktop audio output (pactl).") from exc
    sink = result.stdout.strip()
    if not sink:
        raise AudioCaptureError("No default desktop audio output is available.")
    return f"{sink}.monitor"


def has_audible_audio(path: Path) -> bool:
    """Reject empty and effectively silent 16-bit mono recordings."""
    try:
        with wave.open(str(path), "rb") as recording:
            if recording.getnchannels() != 1 or recording.getsampwidth() != 2:
                raise AudioCaptureError("The audio recording has an unexpected format.")
            if recording.getnframes() == 0:
                return False
            while chunk := recording.readframes(44100):
                samples = array("h")
                samples.frombytes(chunk)
                if sys.byteorder != "little":
                    samples.byteswap()
                if any(abs(sample) > 200 for sample in samples):
                    return True
    except (OSError, EOFError, wave.Error) as exc:
        raise AudioCaptureError("The desktop audio recording could not be read.") from exc
    return False


def capture_desktop_audio(path: Path, progress: Callable[[int], None] | None = None,
                          duration: int = 10) -> None:
    monitor = default_monitor()
    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "pulse",
        "-i", monitor, "-t", str(duration), "-ac", "1", "-ar", "44100",
        "-c:a", "pcm_s16le", "-y", str(path),
    ]
    try:
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError as exc:
        raise AudioCaptureError("FFmpeg could not be started.") from exc
    started = time.monotonic()
    last_second = -1
    try:
        while process.poll() is None:
            elapsed = time.monotonic() - started
            second = min(int(elapsed), duration)
            if progress and second != last_second:
                progress(second)
                last_second = second
            if elapsed > duration + 12:
                process.kill()
                process.communicate()
                raise AudioCaptureError("Audio capture timed out. Check the desktop audio output.")
            time.sleep(0.1)
        _, error = process.communicate()
    except BaseException:
        if process.poll() is None:
            process.kill()
            process.communicate()
        raise
    if process.returncode != 0:
        detail = error.decode("utf-8", errors="replace").strip()
        raise AudioCaptureError(f"Desktop audio capture failed: {detail or 'unknown FFmpeg error'}")
    if progress:
        progress(duration)
    if not has_audible_audio(path):
        raise AudioCaptureError("No desktop audio was heard. Play a song and try again.")
