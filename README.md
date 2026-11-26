# Shalinx

Shalinx identifies music playing through your Linux desktop output. It records ten seconds from the default output monitor, asks AudD to identify the song, and saves successful matches locally.

## Requirements

- Linux with PipeWire's PulseAudio compatibility or PulseAudio
- `ffmpeg` and `pactl` available on `PATH`
- Python 3.12 and `uv`
- An AudD API token

## Set up and launch

From the Shalinx source directory, create a standalone environment using `uv pip`:

```bash
uv venv .venv --python 3.12 --prompt shalinx
source .venv/bin/activate
uv pip install -r requirements.txt
export AUDD_API_TOKEN='your-token-here'
./shalinx.py
```

On the development machine, the existing environment at `~/github/uenv/ushalinx/.venv` can be activated instead of creating a new one.

Play a song through the computer's default audio output, then click **Identify song**. The app records the output monitor, not the microphone. It opens song links with your default browser. Click the trash icon beside a history entry to remove it after confirmation.

History rows show cover thumbnails from AudD's song links when available, including for previously saved matches. Artwork loads in the background and is cached under `${XDG_CACHE_HOME:-~/.cache}/shalinx/artwork`.

History is stored in `${XDG_DATA_HOME:-~/.local/share}/shalinx/history.sqlite3`. The AudD token is read from the environment and is never stored in the database. The database does store AudD's full response metadata for successful matches.

## Run offline tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

These tests do not call AudD or use an API token.
