"""Calls to a local model through Ollama: streamed conversation, per-turn review and report."""
import json
import logging
from collections.abc import AsyncIterator

import httpx
from pydantic import BaseModel, ValidationError

from . import config, prompts
from .schemas import Feedback, Hint, Outcome, Report

log = logging.getLogger("coach.llm")

# Same context size on every call: changing it makes Ollama reload the model
CONTEXT_TOKENS = 16384
# What the coach remembers word for word: how it started and the latest exchanges. Reading more
# would take longer than the learner takes to answer. The report still covers much more.
OPENING_TURNS = 3
RECENT_TURNS = 16
# Room for the transcript in the report prompt, leaving space for the answer
REPORT_CHARS = 36_000


class CoachError(Exception):
    """A failure with a message that is fit to show in the app."""


def client() -> httpx.AsyncClient:
    # Loading the model or waiting for a previous answer can take a while
    return httpx.AsyncClient(
        base_url=config.OLLAMA_URL, timeout=httpx.Timeout(240, connect=5), trust_env=False
    )


def friendly(exc: Exception) -> CoachError:
    """Log a failure and turn it into something the learner can act on."""
    log.warning("Local model call failed: %s: %s", type(exc).__name__, exc)
    if isinstance(exc, CoachError):
        return exc
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return CoachError("Ollama isn't running. Open it and try again.")
    if isinstance(exc, httpx.TimeoutException):
        return CoachError("The local model took too long. Close other heavy apps and try again.")
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404:
        return CoachError(f"The model {config.MODEL} isn't installed. Run: ollama pull {config.MODEL}")
    return CoachError("The local model returned an error. Try again; details are in the server log.")


async def model_ready() -> bool:
    try:
        async with client() as http:
            response = await http.post("/api/show", json={"model": config.MODEL}, timeout=5)
        return response.status_code == 200
    except httpx.HTTPError as exc:
        log.warning("Ollama is not reachable: %s", exc)
        return False


async def warm_up() -> None:
    """Load the model into memory so the first answer doesn't have to wait for it."""
    try:
        async with client() as http:
            body = request_body([], 1, 0)
            (await http.post("/api/chat", json={**body, "stream": False})).raise_for_status()
        log.info("model loaded")
    except httpx.HTTPError as exc:
        log.warning("Could not preload the model: %s: %s", type(exc).__name__, exc)


def request_body(messages: list[dict], max_tokens: int, temperature: float, **extra) -> dict:
    return {
        "model": config.MODEL,
        "messages": messages,
        "think": False,
        "keep_alive": "10m",
        "options": {
            "num_ctx": CONTEXT_TOKENS,
            "num_predict": max_tokens,
            "temperature": temperature,
        },
        **extra,
    }


def build_messages(turns: list[dict]) -> list[dict]:
    messages = []
    for turn in turns:
        messages.append({"role": "user", "content": turn["learner"] or "[START]"})
        messages.append({"role": "assistant", "content": turn["coach"]})
    return messages


def conversation(session: dict, turns: list[dict]) -> list[dict]:
    """The system prompt and the exchanges the coach remembers."""
    if len(turns) > OPENING_TURNS + RECENT_TURNS:
        turns = turns[:OPENING_TURNS] + turns[-RECENT_TURNS:]
    system = prompts.coach_system(session["topic"], session["level"], session["voice"], session["brief"])
    return [{"role": "system", "content": system}, *build_messages(turns)]


async def read_ahead(session: dict, turns: list[dict]) -> None:
    """Have the model read the conversation while the learner listens and thinks.

    A review makes it forget what it had read, and reading it all again takes many seconds. Done
    now, the next reply starts almost at once.
    """
    try:
        async with client() as http:
            body = request_body(conversation(session, turns), 1, 0, stream=False)
            response = await http.post("/api/chat", json=body)
        response.raise_for_status()
        log.info("read ahead tokens=%s", response.json().get("prompt_eval_count"))
    except httpx.HTTPError as exc:
        log.warning("Could not read ahead: %s: %s", type(exc).__name__, exc)


async def stream_reply(
    session: dict, turns: list[dict], learner_text: str | None
) -> AsyncIterator[str]:
    messages = [*conversation(session, turns), {"role": "user", "content": learner_text or "[START]"}]
    body = request_body(messages, 600, 0.8, stream=True)
    final = {}
    async with client() as http, http.stream("POST", "/api/chat", json=body) as response:
        response.raise_for_status()
        async for raw in response.aiter_lines():
            if not raw:
                continue
            chunk = json.loads(raw)
            if "error" in chunk:
                raise RuntimeError(chunk["error"])
            if text := chunk["message"]["content"]:
                yield text
            if chunk["done"]:
                final = chunk
    log.info(
        "reply stop=%s in=%s out=%s seconds=%.1f",
        final.get("done_reason"), final.get("prompt_eval_count"), final.get("eval_count"),
        final.get("total_duration", 0) / 1e9,
    )
    if final.get("done_reason") != "stop":
        raise CoachError("The coach couldn't finish that answer. Try putting it another way.")


async def _structured(system: str, content: str, shape: type[BaseModel], max_tokens: int):
    """Ask for JSON matching `shape`. A cut-off answer won't match, so retry once."""
    # Indented JSON costs a small model a good part of its time
    system += "\n\nAnswer with compact JSON on a single line: no indentation, no line breaks."
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
    body = request_body(messages, max_tokens, 0.2, stream=False, format=shape.model_json_schema())
    for attempt in (1, 2):
        async with client() as http:
            response = await http.post("/api/chat", json=body)
        response.raise_for_status()
        data = response.json()
        log.info("%s out=%s seconds=%.1f", shape.__name__, data.get("eval_count"),
                 data.get("total_duration", 0) / 1e9)
        try:
            return shape.model_validate_json(data["message"]["content"])
        except ValidationError:
            log.warning("%s attempt %d: JSON did not match, stop=%s",
                        shape.__name__, attempt, data.get("done_reason"))
    raise CoachError("The written feedback didn't come through this time.")


def _plain(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


def _words(text: str) -> str:
    """The words with a space at each end, so that one phrase can be looked up inside another."""
    return f" {' '.join(w for w in map(_plain, text.split()) if w)} "


def _without_repeats(corrections: list) -> list:
    """Drop a correction whose words are all inside another one: it is the same mistake twice."""
    kept = []
    for c in corrections:
        if any(_words(c.original) in _words(k.original) for k in kept):
            continue
        kept = [k for k in kept if _words(k.original) not in _words(c.original)] + [c]
    return kept


async def review(previous_coach_line: str, learner_text: str) -> Feedback:
    content = (
        f"<coach_line>{previous_coach_line}</coach_line>\n"
        f"<learner_turn>{learner_text}</learner_turn>"
    )
    feedback = await _structured(prompts.REVIEW_SYSTEM, content, Feedback, 2500)
    # Small models nitpick: drop corrections of phrases they admit are fine, or that change nothing
    feedback.corrections = [
        c for c in feedback.corrections
        if not c.native_could_say_it and _plain(c.original) != _plain(c.better)
    ]
    feedback.corrections = _without_repeats(feedback.corrections)
    if not feedback.corrections:
        feedback.native_version = feedback.repeat_phrase = None
    return feedback


async def hint(turns: list[dict]) -> Hint:
    recent = "\n".join(
        (f"Learner: {t['learner']}\n" if t["learner"] else "") + f"Coach: {t['coach']}"
        for t in turns[-3:]
    )
    return await _structured(prompts.HINT_SYSTEM, recent, Hint, 400)


def report_transcript(turns: list[dict]) -> str:
    """The session as JSON, dropping the oldest turns if it would overflow the context."""
    kept, size = [], 0
    for t in reversed(turns):
        feedback = t["feedback"] or {}
        item = json.dumps({
            "coach": t["coach"],
            "learner": t["learner"],
            "corrections": [
                {k: c[k] for k in ("original", "category", "better")}
                for c in feedback.get("corrections", [])
            ],
            "expressions": [e["expression"] for e in feedback.get("expressions", [])],
        }, ensure_ascii=False)
        if kept and size + len(item) > REPORT_CHARS:
            log.warning("Report covers the last %d of %d turns", len(kept), len(turns))
            break
        kept.append(item)
        size += len(item)
    return "[" + ",\n".join(reversed(kept)) + "]"


async def report(turns: list[dict]) -> Report:
    content = f"<session>{report_transcript(turns)}</session>"
    result = await _structured(prompts.REPORT_SYSTEM, content, Report, 4000)
    if not any((t["feedback"] or {}).get("corrections") for t in turns):
        result.frequent_mistakes = []  # nothing was corrected, so nothing to list
    return result


def aim(session: dict) -> str | None:
    """What the learner is trying to get, or None in a plain chat."""
    if session["brief"]:
        return session["brief"]["goal"]
    return config.TOPICS[session["topic"]].get("aim")


async def outcome(session: dict, turns: list[dict]) -> Outcome:
    """Whether the learner got what they came for, according to the other side."""
    spoken = [{**t, "feedback": None} for t in turns]
    content = (
        f"<scene>{prompts.scene(session['topic'], session['brief'])}</scene>\n"
        f"<learner_wants>{aim(session)}</learner_wants>\n"
        f"<conversation>{report_transcript(spoken)}</conversation>"
    )
    result = await _structured(prompts.OUTCOME, content, Outcome, 1500)
    # Keep only moments that really happened
    said = _plain(" ".join(t["learner"] or "" for t in turns))
    # The learner had no chance to answer the coach's very last line
    heard = _plain(" ".join(t["coach"] for t in turns[:-1]))
    result.landed = [m for m in result.landed if _plain(m.quote) and _plain(m.quote) in said]
    result.missed = [m for m in result.missed if _plain(m.question) and _plain(m.question) in heard]
    return result
