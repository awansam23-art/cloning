# Voice Queue

Local, free voice-cloning narration tool for Windows. Paste a script, pick a cloned voice, add it to the queue, and long audio (1 hour+) is generated one script after another — on your own GPU, no API, no per-minute cost.

Built on [Chatterbox Turbo](https://github.com/resemble-ai/chatterbox) (MIT) with [Whisper](https://github.com/openai/whisper) as an automatic proof-listener.

## Features

- **Voice cloning** from a 10–20 second sample (`voice/` folder)
- **Browser app with a queue** – add as many scripts as you like; they run one after another
- **Auto-check** – every chunk is transcribed by Whisper and compared with the script; chunks with skipped or repeated words (or that are suspiciously long) are regenerated automatically
- **Spots to check + one-click Fix** – anything still suspicious is listed by timestamp; play just those seconds and fix a single chunk in about a minute (or type a time like `2:47`)
- **Resume** – every chunk is saved as it's made; after a power cut or restart the queue continues where it stopped
- **Speed control** (pitch-preserving, via ffmpeg) and WAV + MP3 output
- Everything (Python, models, caches) stays inside the install folder

## Quick start (one click)

1. **Download** this repo: green **Code** button → **Download ZIP**, and unzip it to a drive with ~7 GB free (e.g. `D:\VoiceQueue`). Avoid OneDrive/Desktop folders.
2. **Double-click `START.bat`.**
   The first time, it installs everything by itself, inside that folder:
   - uv (Python manager) and Python 3.11
   - PyTorch – GPU version if an NVIDIA card is found, otherwise CPU version
   - Chatterbox Turbo, Whisper and all other packages
   - ffmpeg (for MP3 and speed changes)
   - the voice model (~4 GB) and Whisper models
   - then it makes a short test file and opens the app
   This takes roughly 20–60 minutes depending on your internet. If it's interrupted, just run `START.bat` again — finished downloads are kept.
3. **Add a voice:** put a clean 10–20 second recording (MP3/WAV) of the voice in the `voice` folder.
4. **Use the app** that opens in your browser: paste a script, pick the voice, *Add to queue*.

From then on, `START.bat` just opens the app.

> Windows may show "Windows protected your PC" for .bat files from the internet: click **More info → Run anyway**.
> Hugging Face login is only asked for if the model download requires it (free account + Read token).

## Requirements

- Windows 10/11 (64-bit)
- NVIDIA GPU strongly recommended (tested on RTX 3060 Ti 8 GB); CPU works but is much slower
- ~7 GB free disk, internet for the first run

## Other tools

- **Restart the app:** `restart_app.bat`
- **Command line:** `generate.bat` (uses `script.txt`, or drag a `.txt` onto it), `generate_fresh.bat` to ignore the cache
- **Speed up an existing file:** drag MP3/WAV files onto `speed_up.bat`
- **Re-install / repair:** `install.bat`

Settings (chunk size, speed, auto-check strictness, Whisper model) are at the top of `generate.py`.

## Files

| File | What it does |
|---|---|
| `START.bat` | Installs on first run, then opens the app |
| `install.bat` | Full setup (also used for repair) |
| `prefetch.py` | Downloads all models during install |
| `generate.py` | Chunking, generation, Whisper auto-check, resume, fix, timeline |
| `app.py` / `app.html` | Local queue server and web UI |
| `app.bat`, `restart_app.bat` | Start / restart the app (no console window) |
| `generate.bat`, `generate_fresh.bat` | Generate from the command line |
| `speed_up.bat` | Speed up finished audio |
| `hf_login.*` | Save a Hugging Face token |

## Notes

- English only (Chatterbox Turbo).
- Every file Chatterbox makes carries Resemble AI's inaudible Perth watermark.
- Only clone voices you have permission to use.
