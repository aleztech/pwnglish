"""HTTP API and static page."""
import asyncio
import json
import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, db, llm, practice, speech

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("coach.app")

MAX_AUDIO_BYTES = 30_000_000


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    app.state.reviewing = asyncio.Lock()
    app.state.working = 0  # replies, hints and reports in progress
    yield


app = FastAPI(title="Pwnglish", lifespan=lifespan)
# The app has no login, so only answer to local and Tailscale names
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "*.ts.net", "testserver"]
)


@app.middleware("http")
async def always_revalidate(request, call_next):
    """Keep browsers from mixing files from two versions of the app."""
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.middleware("http")
async def only_from_this_app(request, call_next):
    """Without a login, any website the learner opens could otherwise act on their data."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        site, origin = request.headers.get("sec-fetch-site"), request.headers.get("origin")
        foreign = site not in ("same-origin", "none") if site else (
            origin is not None and urlsplit(origin).netloc != request.headers.get("host"))
        if foreign:
            log.warning("Rejected %s %s from another site", request.method, request.url.path)
            return JSONResponse({"detail": "Requests from other sites are not allowed."}, status_code=403)
    return await call_next(request)


@asynccontextmanager
async def working():
    app.state.working += 1
    try:
        yield
    finally:
        app.state.working -= 1


async def read_ahead(session: dict) -> None:
    """Prepare the next reply, unless the model already has something better to do."""
    if not app.state.working and db.get_session(session["id"]):
        await llm.read_ahead(session, db.get_turns(session["id"]))


class Brief(BaseModel):
    """A real meeting the learner wants to rehearse."""
    model_config = ConfigDict(str_strip_whitespace=True)
    who: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=300)
    notes: str = Field(default="", max_length=8000)


class NewSession(BaseModel):
    topic: Literal[tuple(config.TOPICS)]
    level: Literal[tuple(config.LEVELS)]
    voice: Literal[tuple(config.VOICES)]
    brief: Brief | None = None

    @model_validator(mode="after")
    def brief_matches_topic(self):
        if (self.topic == "own_meeting") != (self.brief is not None):
            raise ValueError("Only your own meeting needs a brief")
        return self


class Turn(BaseModel):
    # None asks the coach to open the conversation
    text: str | None = Field(default=None, max_length=8000)


class Spoken(BaseModel):
    text: str = Field(max_length=8000)


class Result(BaseModel):
    right: bool


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=1500)
    voice: Literal[tuple(config.VOICES)]
    speed: float = Field(default=1.0, ge=0.6, le=1.5)


@app.exception_handler(speech.SpeechError)
async def speech_error(_, exc: speech.SpeechError):
    return JSONResponse({"detail": str(exc)}, status_code=503)


def require_session(session_id: int) -> dict:
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    return session


@app.get("/api/options")
async def options(background: BackgroundTasks):
    model_ready = await llm.model_ready()
    if model_ready:
        # Runs after the response: the model loads while the learner picks a topic
        background.add_task(llm.warm_up)
    return {
        "topics": {
            k: {f: v.get(f) for f in ("group", "label", "blurb", "aim")} for k, v in config.TOPICS.items()
        },
        "levels": {
            k: {f: v[f] for f in ("label", "blurb", "speed")} for k, v in config.LEVELS.items()
        },
        "voices": {
            k: {f: v[f] for f in ("label", "accent", "bio")} for k, v in config.VOICES.items()
        },
        "practice": db.card_counts(),
        "ready": {
            "model": model_ready,
            "speech": speech.models_ready(),
        },
    }


@app.get("/api/progress")
def progress():
    return {**db.progress(), "habits": db.habits(), "practice": db.card_counts()}


def require_card(card_id: int) -> dict:
    card = db.get_card(card_id)
    if card is None:
        raise HTTPException(404, "Card not found")
    return card


@app.get("/api/practice")
def practice_cards():
    return {**db.card_counts(), "cards": db.due_cards(), "intervals": db.INTERVALS}


@app.post("/api/practice/{card_id}/check")
def check_answer(card_id: int, body: Spoken):
    return {"right": practice.matches(body.text, require_card(card_id))}


@app.post("/api/practice/{card_id}")
def save_answer(card_id: int, body: Result):
    require_card(card_id)
    db.answer_card(card_id, body.right)
    return db.card_counts()


@app.get("/api/unfinished")
def unfinished():
    return {"session": db.unfinished()}


@app.post("/api/sessions", status_code=201)
def new_session(body: NewSession):
    speech.warm_up(body.voice)
    brief = body.brief.model_dump() if body.brief else None
    return {"id": db.create_session(body.topic, body.level, body.voice, brief)}


@app.get("/api/sessions/{session_id}")
def session_detail(session_id: int):
    session = require_session(session_id)
    turns = db.get_turns(session_id)
    detail = {**session, "aim": llm.aim(session), "turns": turns, "comparison": None}
    if session["report"] and session["retry_of"]:
        figures = {s["id"]: s for s in db.progress()["sessions"]}
        detail["comparison"] = {
            **practice.compare(db.get_turns(session["retry_of"]), turns),
            "before": figures.get(session["retry_of"]), "now": figures.get(session_id),
        }
    return detail


@app.post("/api/sessions/{session_id}/retry", status_code=201)
def retry(session_id: int):
    """The same conversation again, from the same opening line, so both attempts can be compared."""
    session = require_session(session_id)
    turns = db.get_turns(session_id)
    if not turns or turns[0]["learner"]:
        raise HTTPException(409, "There is no conversation to repeat yet.")
    speech.warm_up(session["voice"])
    new_id = db.create_session(
        session["topic"], session["level"], session["voice"], session["brief"], retry_of=session_id
    )
    db.add_turn(new_id, None, turns[0]["coach"])
    return {"id": new_id}


@app.delete("/api/sessions/{session_id}", status_code=204)
def delete(session_id: int):
    require_session(session_id)
    db.delete_session(session_id)


@app.post("/api/sessions/{session_id}/turns")
async def turn(session_id: int, body: Turn):
    """Stream one exchange as JSON lines: delta*, reply, feedback | feedback_error, done."""
    session = require_session(session_id)
    text = body.text.strip() if body.text else None
    turns = db.get_turns(session_id)
    if text is None and turns:
        raise HTTPException(409, "This session has already started")

    def line(kind: str, **data) -> str:
        return json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n"

    async def events():
        parts = []
        try:
            async with working():
                async for delta in llm.stream_reply(session, turns, text):
                    parts.append(delta)
                    yield line("delta", text=delta)
            reply = "".join(parts).strip()
            if not reply:
                raise llm.CoachError("The coach had nothing to say. Try again.")
        except Exception as exc:
            yield line("error", message=str(llm.friendly(exc)))
            return
        # Saved only once complete, so a failed turn can simply be retried
        try:
            turn_id = db.add_turn(session_id, text, reply)
        except sqlite3.IntegrityError:
            yield line("error", message="That conversation was deleted.")
            return

        if not text:
            yield line("reply", turn_id=turn_id, text=reply)
        else:
            # Reviewed after the reply: both share one GPU and the voice comes first.
            # The lock is taken before "reply" so a report always waits for this review.
            async with app.state.reviewing:
                yield line("reply", turn_id=turn_id, text=reply)
                try:
                    previous = turns[-1]["coach"] if turns else ""
                    feedback = (await llm.review(previous, text)).model_dump()
                    db.save_feedback(turn_id, feedback)
                    yield line("feedback", turn_id=turn_id, feedback=feedback)
                except Exception as exc:
                    yield line("feedback_error", message=str(llm.friendly(exc)))
        yield line("done")

    # The opening line needs no review, so the model still has it fresh
    after = BackgroundTask(read_ahead, session) if text else None
    return StreamingResponse(events(), media_type="application/x-ndjson", background=after)


@app.post("/api/sessions/{session_id}/undo")
def undo(session_id: int):
    """The microphone misheard, or the learner wants another go at the same question."""
    if require_session(session_id)["report"]:
        raise HTTPException(409, "This conversation is finished.")
    text = db.undo_answer(session_id)
    if text is None:
        raise HTTPException(409, "There is no answer to change.")
    return {"text": text}


@app.post("/api/sessions/{session_id}/hint")
async def hint(session_id: int, background: BackgroundTasks):
    session = require_session(session_id)
    turns = db.get_turns(session_id)
    if not turns:
        raise HTTPException(409, "The coach hasn't said anything yet.")
    try:
        async with working():
            result = (await llm.hint(turns)).model_dump()
    except Exception as exc:
        raise HTTPException(502, str(llm.friendly(exc))) from exc
    background.add_task(read_ahead, session)
    return result


@app.post("/api/sessions/{session_id}/finish")
async def finish(session_id: int):
    session = require_session(session_id)
    async with app.state.reviewing:  # let the last corrections land first
        turns = db.get_turns(session_id)
    if not any(t["learner"] for t in turns):
        raise HTTPException(409, "Say something first, then there will be something to assess.")
    try:
        async with working():
            report = (await llm.report(turns)).model_dump()
    except Exception as exc:
        raise HTTPException(502, str(llm.friendly(exc))) from exc
    report["outcome"] = None
    if llm.aim(session):
        try:
            report["outcome"] = (await llm.outcome(session, turns)).model_dump()
        except Exception as exc:
            llm.friendly(exc)  # logs it; the report is still worth having without a verdict
    db.save_report(session_id, report)
    return report


@app.post("/api/transcribe")
async def transcribe(audio: UploadFile):
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "That recording is too long.")
    return {"text": await speech.transcribe(data)}


@app.post("/api/speak")
async def speak(body: Speech, request: Request):
    work = asyncio.create_task(speech.speak(body.text, body.voice, body.speed))
    try:
        while not (await asyncio.wait({work}, timeout=0.2))[0]:
            if await request.is_disconnected():
                return Response(status_code=499)  # the learner moved on: don't keep the next voice waiting
        return Response(work.result(), media_type="audio/wav")
    finally:
        work.cancel()


@app.get("/")
def index():
    return FileResponse(config.ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=config.ROOT / "static"), name="static")
