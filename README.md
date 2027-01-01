# Pwnglish

Your English coach for cybersecurity. Pick a coach, walk into a difficult conversation and talk. It answers out loud, argues back and treats your English like a pentest: every mistake is a finding, and you patch it by saying it right.

Everything runs on your own computer: no cloud API, no keys, no cost per use.

![A conversation with findings marked on the learner's own words](docs/talk.png)

It is aimed at Spanish speakers who already work in English (B2+/C1) and want to sound natural rather than pass an exam.

## What it does

- **Your real meeting:** say who you are meeting and what you want, and paste your notes. The coach plays the other side and goes for the weak points.
- **A verdict:** scenes with something at stake end with the other side telling you whether you convinced them, what moved them and where you lost ground.
- **Try it again:** repeat the same conversation and compare both attempts: what you patched, what is still open and how each one ended.
- **Your notes stay yours:** they are saved only on the computer running the app, and deleting a meeting deletes every attempt at it, with its notes and findings.
- **Six animated coaches:** each with their own voice, temper and colour. Their mouth follows the sound, and they react while you talk.
- **Forty-four scenes and topics:** defend a critical finding to a sceptical CISO, take the 3 a.m. ransomware call, make a cold call, present an EDR or a SOC service, disagree with your boss, rent a flat or just talk about the weekend.
- **Three paces:** Steady, Stretch and Native.
- **Findings on your own words:** corrections arrive in writing after each answer, with the reason, the Spanish habit behind it and other ways to say it. "I'm stuck" gives you ways to start.
- **Severity:** unnatural is low, incorrect is high, and incorrect three times or more is critical.
- **Patch and retest:** fix each finding out loud. It returns after 1, 3, 7, 21 and 60 days. Make the mistake again and it reopens.
- **Report and progress:** an estimated level after each conversation, findings per 100 words, and what is open, waiting for a retest or patched.
- **Phone, tablet and computer:** made for current browsers, in light and dark mode. Tested in Chrome and Safari's engine; not yet in Firefox. You can add it to your home screen.

| Choose a scene | Follow your progress |
|---|---|
| ![Home](docs/home.png) | ![Progress](docs/progress.png) |

![A verdict, compared with the previous attempt](docs/report.png)

![Four screens on a phone](docs/mobile.png)

The screenshots use made-up conversations.

## Install

Download the project, open the folder and start it:

| | Start it with |
|---|---|
| Mac | `./Pwnglish.command` in Terminal, or double-click it |
| Windows | Double-click `Pwnglish.bat` |
| Linux | `./Pwnglish.command`, with [Ollama](https://ollama.com/download) already installed |

The first time it installs and downloads everything below, about 10 GB. After that it just opens. If a download is cut off, start it again and it carries on.

On a Mac without [Homebrew](https://brew.sh), or a PC without `winget`, install Ollama yourself first. If macOS refuses to open a file you downloaded as a ZIP, run it from Terminal with `sh Pwnglish.command`.

**What you need:** about 12 GB of free disk and a computer that can run a 12B model. It was built and tested on an M4 Pro Mac with 24 GB of memory. Windows and Linux use the processor for speech recognition, which is slower, and have not been tried on a real machine yet.

**Why no Docker?** On a Mac, containers can't use the GPU, and the conversation would be too slow to feel like one.

## Dependencies

| Installed for you | What for |
|---|---|
| [uv](https://docs.astral.sh/uv/) | Python 3.12 and the packages, at the exact versions in `uv.lock` |
| [Ollama](https://ollama.com) with `gemma4:12b` | Conversation, corrections and report |
| [Whisper large-v3-turbo](https://github.com/openai/whisper) | Speech to text: `mlx-whisper` on Apple Silicon, `faster-whisper` elsewhere |
| [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) | The coaches' voices |
| FastAPI, Uvicorn, HTTPX, PyAV, NumPy, SoundFile | Server and audio |

The full list is in [`pyproject.toml`](pyproject.toml) and [`uv.lock`](uv.lock). The interface has no dependencies.

## Make it yours

- **Who you are:** describe yourself in `data/learner.txt` (level, job, interests) and restart. Git ignores that file.
- **Coaches and scenes:** edit `coach/config.py`.
- **Model or folders:** copy `.env.example` to `.env`.

## Start it at login

On a Mac, `scripts/autostart.sh install` starts it at login and restarts it if it stops. Run it again if you move the folder. `scripts/autostart.sh remove` undoes it. The log is `~/Library/Logs/pwnglish.log`.

## Use it from another device

The app has no login, so don't expose it to the internet. With [Tailscale](https://tailscale.com), this publishes it only to your own network, with the HTTPS that browsers require for the microphone:

```bash
tailscale serve --bg --https=8795 http://127.0.0.1:8795
```

## How it works

| Part | Uses |
|---|---|
| Conversation, corrections and report | Gemma 4 12B through Ollama |
| Speech to text | Whisper large-v3-turbo |
| Voice | Kokoro |
| Server and storage | Python 3.12, FastAPI and SQLite |
| Interface | Plain HTML, CSS and JavaScript, with no framework or build step |
| Coach portraits | [Lorelei](https://www.dicebear.com/styles/lorelei/) by Lisa Wischofsky (CC0 1.0), drawn with DiceBear and animated here |
| Typefaces | Bricolage Grotesque and Instrument Sans (SIL OFL 1.1), included |

Corrections are requested after the reply, because both share the GPU and the voice comes first. Conversations stay in `data/coach.db`. Audio is never stored.

The coach judges your words, not your pronunciation. It is a local model, so it sometimes misses a mistake or corrects something that was fine.

## Tests

`uv run pytest` uses a stand-in for Ollama. The speech tests are skipped if the models aren't downloaded.

## Licence

Copyright (C) 2026 Alex Gonzalez. The code is free software under the [GNU AGPL v3.0](LICENSE), with no warranty. You can use, change and share it. If you distribute a modified version, or let others use one over a network, you must offer them its source code under the same licence.

Want it adapted for your team, or need a commercial licence? [Message me on LinkedIn](https://www.linkedin.com/in/alexgonzalezh/).

Models and dependencies are downloaded separately and keep their own licences. One of them, `phonemizer` (used by Kokoro), is GPLv3, which matters if you redistribute the app bundled with its dependencies.
