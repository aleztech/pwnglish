"""Local speech: Whisper for recognition, Kokoro for the voice."""
import asyncio
import io
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import av
import numpy as np

from . import config

log = logging.getLogger("coach.speech")

SAMPLE_RATE = 16000
MAX_MINUTES = 15  # a small compressed file can hold hours of sound
TIMEOUT = 60  # seconds, enough for a first load or a long answer
MIN_SECONDS = 0.4
MIN_LEVEL = 0.003  # RMS below this is silence, where Whisper tends to invent text

# Whisper tidies up speech. A prompt with hesitations nudges it to keep them.
VERBATIM_PROMPT = "Um, so, I mean, yesterday I, uh, I go to the... to the office and, you know, he don't agree."

# MLX state belongs to the thread that loaded the model, so each engine keeps one thread
_whisper_thread = ThreadPoolExecutor(1, thread_name_prefix="whisper")
_voice_thread = ThreadPoolExecutor(1, thread_name_prefix="voice")
_voice = None
_whisper = None  # only used away from Apple Silicon
_voice_lock = threading.Lock()
_warmed = False


class SpeechError(Exception):
    """A speech problem with a message that is fit to show in the app."""


def whisper_dir():
    return config.MODELS_DIR / ("whisper-large-v3-turbo" if config.APPLE_SILICON else "whisper-large-v3-turbo-ct2")


def voice_files():
    folder = config.MODELS_DIR / "kokoro"
    return folder / "kokoro-v1.0.onnx", folder / "voices-v1.0.bin"


def models_ready() -> bool:
    return (whisper_dir() / ("weights.safetensors" if config.APPLE_SILICON else "model.bin")).exists() and all(
        f.exists() for f in voice_files()
    )


def decode(audio: bytes) -> np.ndarray:
    """Any browser recording to 16 kHz mono float32."""
    resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    chunks, samples = [], 0
    try:
        with av.open(io.BytesIO(audio)) as recording:
            for frame in recording.decode(audio=0):
                for chunk in resampler.resample(frame):
                    chunks.append(chunk)
                    samples += chunk.samples
                if samples > MAX_MINUTES * 60 * SAMPLE_RATE:
                    raise SpeechError(f"That recording is longer than {MAX_MINUTES} minutes. Try a shorter answer.")
            chunks += resampler.resample(None)
    except (av.FFmpegError, IndexError, ValueError) as exc:
        log.warning("Unreadable recording: %s: %s", type(exc).__name__, exc)
        raise SpeechError("That recording couldn't be read. Try again.") from exc
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate([c.to_ndarray().reshape(-1) for c in chunks]).astype(np.float32)


def _load_whisper():
    global _whisper
    if config.APPLE_SILICON:
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        return ModelHolder.get_model(str(whisper_dir()), mx.float16)
    if _whisper is None:
        from faster_whisper import WhisperModel

        _whisper = WhisperModel(str(whisper_dir()), device="cpu", compute_type="int8")
    return _whisper


def _recognise(samples: np.ndarray) -> str:
    settings = {"language": "en", "initial_prompt": VERBATIM_PROMPT, "condition_on_previous_text": False}
    if config.APPLE_SILICON:
        import mlx_whisper

        return mlx_whisper.transcribe(samples, path_or_hf_repo=str(whisper_dir()), **settings)["text"]
    segments, _ = _load_whisper().transcribe(samples, beam_size=1, **settings)
    return "".join(segment.text for segment in segments)


def _transcribe(audio: bytes) -> str:
    samples = decode(audio)
    if len(samples) < SAMPLE_RATE * MIN_SECONDS:
        return ""
    if float(np.sqrt(np.mean(samples**2))) < MIN_LEVEL:
        return ""
    return _recognise(samples).strip()


def _speak(text: str, voice: str, speed: float) -> bytes:
    global _voice
    import soundfile as sf

    with _voice_lock:
        if _voice is None:
            from kokoro_onnx import Kokoro

            model, voices = voice_files()
            _voice = Kokoro(str(model), str(voices))
    samples, rate = _voice.create(
        text, voice=voice, speed=speed, lang=config.VOICES[voice]["lang"]
    )
    out = io.BytesIO()
    sf.write(out, samples, rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


def _require_models() -> None:
    if not models_ready():
        raise SpeechError(f"Speech models not found in {config.MODELS_DIR}. Run: uv run python -m coach")


async def _run(executor: ThreadPoolExecutor, work, *args):
    """Run on a speech thread. macOS can block file access while it waits for permission."""
    future = asyncio.get_running_loop().run_in_executor(executor, work, *args)
    try:
        return await asyncio.wait_for(future, TIMEOUT)
    except TimeoutError:
        log.warning("%s got no answer in %ss", work.__name__, TIMEOUT)
        raise SpeechError(
            "The speech model isn't responding. If macOS is asking for access to the "
            "models folder, allow it and restart the app."
        ) from None


async def transcribe(audio: bytes) -> str:
    _require_models()
    return await _run(_whisper_thread, _transcribe, audio)


async def speak(text: str, voice: str, speed: float) -> bytes:
    _require_models()
    return await _run(_voice_thread, _speak, text, voice, speed)


def warm_up(voice: str) -> None:
    """Load both models in the background so the first exchange isn't slow."""
    global _warmed
    if _warmed or not models_ready():
        return
    _warmed = True

    for executor, work in (
        (_whisper_thread, _load_whisper),
        (_voice_thread, lambda: _speak("Hello.", voice, 1.0)),
    ):
        executor.submit(work).add_done_callback(_log_failure)


def _log_failure(future) -> None:
    if future.exception():
        log.warning("Warm-up failed: %s", future.exception())
