"""First run: install and download whatever is missing. Later runs find it all in place."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

from . import config, speech

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
HF = "https://huggingface.co/{}/resolve/{}"
GB = 1024**3


class SetupError(Exception):
    """Something the person has to do, in words they can act on."""


def speech_files() -> list[tuple[str, Path, str | None]]:
    """Address, destination and SHA-256 of every speech file this machine needs."""
    model, voices = speech.voice_files()
    whisper = speech.whisper_dir()
    files = [
        (f"{KOKORO}/{model.name}", model, "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
        (f"{KOKORO}/{voices.name}", voices, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
    ]
    if config.APPLE_SILICON:
        source = HF.format("mlx-community/whisper-large-v3-turbo", "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb")
        names = {"config.json": None, "weights.safetensors": "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6"}
    else:
        source = HF.format("dropbox-dash/faster-whisper-large-v3-turbo", "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf")
        names = {"config.json": None, "preprocessor_config.json": None, "tokenizer.json": None,
                 "vocabulary.json": None, "model.bin": "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"}
    return files + [(f"{source}/{name}", whisper / name, sha) for name, sha in names.items()]


def show(name: str, done: int, total: int) -> None:
    amount = f"{done / GB:.1f} of {total / GB:.1f} GB" if total > GB / 10 else ""
    percent = f"{100 * done // total:3d}%" if total else ""
    print(f"\r  {name}  {percent}  {amount}   ", end="", flush=True)


def download(url: str, target: Path, sha256: str | None = None) -> None:
    """Fetch one file, carrying on from where an interrupted download stopped."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    start = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={start}-"} if start else {}
    with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60) as response:
        if response.status_code != 416:  # 416: we already had it all
            response.raise_for_status()
            resumed = response.status_code == 206
            done = start if resumed else 0
            total = done + int(response.headers.get("Content-Length", 0))
            with open(part, "ab" if resumed else "wb") as f:
                for chunk in response.iter_bytes(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    show(target.name, done, total)
            print()
    if sha256:
        with open(part, "rb") as f:
            found = hashlib.file_digest(f, "sha256").hexdigest()
        if found != sha256:
            part.unlink()
            raise SetupError(f"{target.name} arrived damaged. Start Pwnglish again to download it once more.")
    part.replace(target)


def ollama_answers() -> bool:
    try:
        return httpx.get(f"{config.OLLAMA_URL}/api/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def find_ollama() -> str | None:
    known = [
        "/Applications/Ollama.app/Contents/Resources/ollama",
        "/opt/homebrew/bin/ollama",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
    ]
    return shutil.which("ollama") or next((p for p in known if Path(p).exists()), None)


def install_ollama() -> None:
    if sys.platform == "win32" and shutil.which("winget"):
        command = ["winget", "install", "--id", "Ollama.Ollama", "-e"]
    elif sys.platform == "darwin" and shutil.which("brew"):
        command = ["brew", "install", "ollama"]
    else:
        raise SetupError("Install Ollama from https://ollama.com/download and start Pwnglish again.")
    print("Installing Ollama, which runs the language model")
    if subprocess.run(command).returncode or not find_ollama():
        raise SetupError("Ollama couldn't be installed. Get it from https://ollama.com/download and start Pwnglish again.")


def start_ollama() -> None:
    if ollama_answers():
        return
    if not find_ollama():
        install_ollama()
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        quiet["creationflags"] = subprocess.CREATE_NO_WINDOW
    if not ollama_answers():  # the installer may have started it
        subprocess.Popen([find_ollama(), "serve"], start_new_session=True, **quiet)
    for _ in range(60):
        if ollama_answers():
            return
        time.sleep(0.5)
    raise SetupError("Ollama didn't start. Open it yourself and start Pwnglish again.")


def has_model() -> bool:
    answer = httpx.post(f"{config.OLLAMA_URL}/api/show", json={"model": config.MODEL}, timeout=10)
    return answer.status_code == 200


def pull_model() -> None:
    with httpx.stream("POST", f"{config.OLLAMA_URL}/api/pull", json={"model": config.MODEL}, timeout=None) as response:
        for line in response.iter_lines():
            event = json.loads(line) if line else {}
            if "error" in event:
                raise SetupError(f"Ollama couldn't download {config.MODEL}: {event['error']}")
            if event.get("total"):
                show(config.MODEL, event.get("completed", 0), event["total"])
    print()
    if not has_model():
        raise SetupError(f"{config.MODEL} didn't finish downloading. Start Pwnglish again to carry on.")


def ensure() -> None:
    """Get everything in place, or raise SetupError."""
    missing = [f for f in speech_files() if not f[1].exists()]
    first_time = bool(missing) or not (ollama_answers() or find_ollama())
    if first_time:
        print("First run: Pwnglish will now download what it needs, about 10 GB in all.\n"
              "It only happens once. You can stop it and it will carry on next time.\n")
        config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(config.MODELS_DIR).free
        if free < 3 * GB:
            raise SetupError(f"There are only {free / GB:.0f} GB free on this disk. Free up at least 12 GB first.")
    try:
        start_ollama()
        if not has_model():
            print(f"Downloading the language model ({config.MODEL})")
            pull_model()
        if missing:
            print("Downloading the speech models")
            for url, target, sha in missing:
                download(url, target, sha)
    except httpx.HTTPError as exc:
        raise SetupError(f"The download stopped ({type(exc).__name__}). Check your connection and start Pwnglish again.") from exc
