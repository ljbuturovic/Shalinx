We are building a new application called Shalinx, a cross-platform music recognition application. The eventual goal is to support Linux, iOS and potentially other platforms, with synchronized music recognition history.

For now, implement a standalone Linux desktop application.

## Technology stack

- Python 3
- PySide6 for the GUI
- FFmpeg for audio capture
- AudD REST API for music recognition
- SQLite for persistent local recognition history

## Verified environment

The development machine is called ljubljana. It runs Linux with PipeWire 1.0.5 and PulseAudio compatibility. FFmpeg is already installed.

The following audio capture command has been successfully tested:

```bash
ffmpeg -f pulse \
  -i "$(pactl get-default-sink).monitor" \
  -t 10 -ac 1 -ar 44100 -y /tmp/shalinx-test.wav
```

The following AudD API call has also been successfully tested:

```bash
curl -s https://api.audd.io/ \
  -F "api_token=$AUDD_API_TOKEN" \
  -F "file=@/tmp/shalinx-test.wav"
```

## Functional requirements

1. Display a clean, minimalist desktop GUI titled Shalinx.
2. Provide a large, prominent "Identify song" button.
3. Capture 10 seconds of digital audio from the default desktop audio output, without using the microphone.
4. Submit the captured audio to AudD.
5. Display progress during recording and recognition.
6. Display the recognized song's title, artist, album and release date.
7. Save successful recognitions in a persistent SQLite database, including the recognition timestamp and all returned metadata.
8. Display recognition history in reverse chronological order within the main window.
9. Allow the user to open the returned song_link in their default browser.
10. Handle missing audio, unrecognized songs, network failures and API errors gracefully.

## Implementation requirements

- Keep the GUI responsive during recording and API calls.
- Prevent concurrent recognition requests.
- Separate audio capture, music recognition, database and GUI into distinct modules.
- Make the recognition provider interchangeable, as we may support other providers later.
- Read the AudD API token from the AUDD_API_TOKEN environment variable. Never hardcode it or commit it to Git.
- Use unique temporary audio files and delete them after processing.
- Store persistent application data in the appropriate XDG user data directory, not the source repository.
- Support Unicode metadata, including non-Latin scripts.
- Create a Python virtual environment, requirements.txt, .gitignore and README.md.
- Include basic automated tests that do not consume paid API requests.

## Out of scope

Do not implement cloud synchronization, user accounts, music purchases, subscriptions, iOS support or elaborate graphics yet.

Prioritize simplicity, reliability and maintainability. Avoid overengineering.

Implement the application, run the automated tests, and provide instructions for launching it locally.
