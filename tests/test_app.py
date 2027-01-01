"""End to end through the HTTP API against a stand-in for Ollama."""
import asyncio
import hashlib
import json
import wave
import io
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from coach import config, db, llm, setup, speech
from coach.app import app
from tests import stub_api

STUB = stub_api.app.state


@pytest.fixture(scope="session")
def stub_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(stub_api.app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


@pytest.fixture
def api(stub_url, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OLLAMA_URL", stub_url)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    STUB.requests.clear()
    STUB.fail_schema, STUB.status = 0, None
    with TestClient(app) as client:
        yield client


def start(api):
    body = {"topic": "sales", "level": "stretch", "voice": "bf_emma"}
    return api.post("/api/sessions", json=body).json()["id"]


def turn(api, session_id, text=None):
    response = api.post(f"/api/sessions/{session_id}/turns", json={"text": text})
    assert response.status_code == 200
    return [json.loads(line) for line in response.text.splitlines()]


def kinds(events):
    return [e["type"] for e in events if e["type"] != "delta"]


def test_full_session(api):
    sid = start(api)
    assert kinds(turn(api, sid)) == ["reply", "done"]

    events = turn(api, sid, "He don't want to pay.")
    assert kinds(events) == ["reply", "feedback", "done"]
    streamed = "".join(e["text"] for e in events if e["type"] == "delta").strip()
    assert streamed == stub_api.REPLY

    report = api.post(f"/api/sessions/{sid}/finish")
    assert report.status_code == 200 and report.json()["estimated_level"] == "B2+"

    saved = api.get(f"/api/sessions/{sid}").json()
    assert saved["report"] == report.json()
    assert saved["turns"][1]["feedback"] == stub_api.FEEDBACK
    done = api.get("/api/progress").json()
    assert done["sessions"][0]["level"] == "B2+" and done["sessions"][0]["words"] == 5
    assert done["sessions"][0]["corrections"] == 2 and done["sessions"][0]["rate"] == 40.0
    assert done["expressions"][0]["expression"] == "dig your heels in"


def test_requests_sent_to_the_model(api):
    sid = start(api)
    turn(api, sid)
    STUB.requests.clear()
    turn(api, sid, "He don't want to pay.")
    chat, review, ahead = STUB.requests  # the reply goes first, then the review
    # Then it reads what the next reply will start with, word for word
    assert ahead["options"]["num_predict"] == 1 and ahead["messages"][:-1] == chat["messages"]
    turn(api, sid, "Fair enough.")
    assert STUB.requests[3]["messages"][:-1] == ahead["messages"]

    assert chat["stream"] and not review["stream"]
    assert chat["model"] == review["model"] == config.MODEL
    assert chat["options"]["num_ctx"] == review["options"]["num_ctx"]
    assert [m["role"] for m in chat["messages"]] == ["system", "user", "assistant", "user"]
    assert chat["messages"][1]["content"] == "[START]"
    system = chat["messages"][0]["content"]
    assert "British" in system and "Sales" in system
    assert "corrections" in review["format"]["properties"]
    assert stub_api.REPLY in review["messages"][1]["content"]


@pytest.mark.parametrize("change", [{"better": "He don't want to pay."}, {"native_could_say_it": True}])
def test_pointless_corrections_are_dropped(api, monkeypatch, change):
    pointless = {**stub_api.FEEDBACK["corrections"][0], **change}
    monkeypatch.setitem(stub_api.FEEDBACK, "corrections", [pointless])
    sid = start(api)
    events = turn(api, sid, "He don't want to pay.")
    feedback = next(e["feedback"] for e in events if e["type"] == "feedback")
    assert feedback["corrections"] == [] and feedback["native_version"] is None
    assert api.post(f"/api/sessions/{sid}/finish").json()["frequent_mistakes"] == []


def test_the_same_mistake_is_corrected_once():
    from types import SimpleNamespace as C

    found = [C(original=o) for o in ("have finished", "he", "Have finished the audit,", "the", "the audit")]
    assert [c.original for c in llm._without_repeats(found)] == ["he", "Have finished the audit,"]


def test_the_unanswered_last_question_is_not_held_against_the_learner(monkeypatch):
    from coach.schemas import Outcome

    async def judged(*_):
        missed = [{"question": q, "why": "w", "better": "b"} for q in ("What does it cost?", "And who pays?")]
        return Outcome(landed=[], missed=missed, verdict="Not yet.", decision="not yet")

    monkeypatch.setattr(llm, "_structured", judged)
    turns = [{"coach": "What does it cost?", "learner": None}, {"coach": "And who pays?", "learner": "It depends."}]
    session = {"topic": "soc_pitch", "brief": None}
    result = asyncio.run(llm.outcome(session, [{**t, "feedback": None} for t in turns]))
    assert [m.question for m in result.missed] == ["What does it cost?"]




def test_long_session_report_keeps_the_latest_turns():
    turns = [{"coach": "x" * 5000, "learner": str(i), "feedback": None} for i in range(20)]
    kept = [t["learner"] for t in json.loads(llm.report_transcript(turns))]
    assert 1 < len(kept) < 20 and kept[-1] == "19"


def test_opening_the_page_preloads_the_model(api):
    assert api.get("/api/options").json()["ready"]["model"] is True
    assert [r["messages"] for r in STUB.requests] == [[]]


def test_ollama_not_running(api, monkeypatch):
    sid = start(api)
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:1")
    events = turn(api, sid, "Hello.")
    assert kinds(events) == ["error"] and "Ollama isn't running" in events[0]["message"]
    assert api.get("/api/options").json()["ready"]["model"] is False


def test_feedback_retries_once_after_schema_failure(api):
    sid = start(api)
    STUB.fail_schema = 1
    assert kinds(turn(api, sid, "Hello.")) == ["reply", "feedback", "done"]


def test_conversation_survives_failed_feedback(api):
    sid = start(api)
    STUB.fail_schema = 2
    assert kinds(turn(api, sid, "Hello.")) == ["reply", "feedback_error", "done"]
    assert db.get_turns(sid)[0]["feedback"] is None


def test_failed_reply_is_not_saved(api):
    sid = start(api)
    STUB.status = 404
    events = turn(api, sid, "Hello.")
    assert kinds(events) == ["error"] and "ollama pull" in events[0]["message"]
    assert db.get_turns(sid) == []


def test_rejects_bad_requests(api):
    sid = start(api)
    assert api.post("/api/sessions", json={"topic": "x", "level": "y", "voice": "z"}).status_code == 422
    assert api.post("/api/sessions/999/turns", json={"text": "hi"}).status_code == 404
    assert api.post(f"/api/sessions/{sid}/finish").status_code == 409
    turn(api, sid)
    assert api.post(f"/api/sessions/{sid}/turns", json={}).status_code == 409
    assert api.get("/api/options", headers={"Host": "evil.example"}).status_code == 400
    assert api.get("/api/progress", headers={"Host": "mac.tail1.ts.net:8795"}).status_code == 200


def test_unreadable_audio(api):
    if not speech.models_ready():
        pytest.skip("speech models not downloaded")
    response = api.post("/api/transcribe", files={"audio": ("x", b"not audio")})
    assert response.status_code == 503 and "couldn't be read" in response.json()["detail"]


def test_speech_round_trip(api):
    if not speech.models_ready():
        pytest.skip("speech models not downloaded")
    said = {"text": "He don't agree with the price.", "voice": "bm_george"}
    wav = api.post("/api/speak", json=said)
    assert wav.headers["content-type"] == "audio/wav"
    heard = api.post("/api/transcribe", files={"audio": ("x", wav.content)}).json()["text"]
    # Whisper must not quietly fix the learner's grammar
    assert "don't agree" in heard


def test_speech_nobody_waits_for_is_called_off(api, monkeypatch):
    cancelled = []

    async def slow(*_):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    async def gone(_):
        return True

    monkeypatch.setattr(speech, "speak", slow)
    monkeypatch.setattr("starlette.requests.Request.is_disconnected", gone)
    assert api.post("/api/speak", json={"text": "Hello.", "voice": "bf_emma"}).status_code == 499
    assert cancelled == [True]


def test_missing_speech_models(api, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    response = api.post("/api/speak", json={"text": "Hi", "voice": "bf_emma"})
    assert response.status_code == 503 and "python -m coach" in response.json()["detail"]


def test_blocked_speech_model_reports_instead_of_hanging(api, monkeypatch):
    if not speech.models_ready():
        pytest.skip("speech models not downloaded")
    monkeypatch.setattr(speech, "TIMEOUT", 0.05)
    monkeypatch.setattr(speech, "_speak", slow := lambda *_: time.sleep(0.3))
    slow.__name__ = "slow"
    response = api.post("/api/speak", json={"text": "Hi", "voice": "bf_emma"})
    assert response.status_code == 503 and "allow it" in response.json()["detail"]


def test_mistakes_become_practice_cards(api):
    turn(api, start(api), "He don't want to pay.")
    deck = api.get("/api/practice").json()
    assert (deck["total"], deck["due"], deck["learnt"]) == (2, 2, 0)
    card = next(c for c in deck["cards"] if c["original"].startswith("he don't"))
    check = f"/api/practice/{card['id']}/check"
    assert api.post(check, json={"text": "Well, he doesn\u2019t want to pay."}).json()["right"]
    assert api.post(check, json={"text": "He won't pay up!"}).json()["right"]
    assert not api.post(check, json={"text": "He don't want to pay."}).json()["right"]
    assert not api.post(check, json={"text": ""}).json()["right"]

    assert api.post(f"/api/practice/{card['id']}", json={"right": True}).json()["due"] == 1
    # Making the same mistake again brings the card back
    turn(api, start(api), "He don't want to pay.")
    again = db.get_card(card["id"])
    assert (again["times"], again["box"]) == (2, 0)
    assert api.get("/api/practice").json()["due"] == 2
    assert api.post("/api/practice/999", json={"right": True}).status_code == 404


def test_cards_are_learnt_after_three_right_answers(api):
    turn(api, start(api), "Hello.")
    card = db.due_cards()[0]["id"]
    for _ in range(7):
        db.answer_card(card, True)
    assert db.get_card(card)["box"] == 5 and db.card_counts()["learnt"] == 1
    db.answer_card(card, False)
    assert db.get_card(card)["box"] == 0


def test_older_sessions_get_cards(api):
    turn(api, start(api), "Hello.")
    with db.connect() as con:
        con.execute("DELETE FROM cards")
    db.init()
    assert db.card_counts()["total"] == 2


def test_an_answer_can_be_taken_back(api):
    sid = start(api)
    turn(api, sid)
    assert api.post(f"/api/sessions/{sid}/undo").status_code == 409  # nothing said yet
    turn(api, sid, "He don't want to pay.")
    turn(api, sid, "He don't want two pay.")  # misheard, with the same mistakes
    assert {c["times"] for c in api.get("/api/practice").json()["cards"]} == {2}

    assert api.post(f"/api/sessions/{sid}/undo").json() == {"text": "He don't want two pay."}
    assert [t["learner"] for t in api.get(f"/api/sessions/{sid}").json()["turns"]] == [None, "He don't want to pay."]
    cards = api.get("/api/practice").json()["cards"]
    assert {c["times"] for c in cards} == {1} and not any("two pay" in c["said"] for c in cards)

    turn(api, sid, "He won't pay.")
    api.post(f"/api/sessions/{sid}/finish")
    assert api.post(f"/api/sessions/{sid}/undo").status_code == 409


def test_taking_back_the_only_answer_leaves_no_findings(api):
    sid = start(api)
    turn(api, sid)
    turn(api, sid, "He don't want to pay.")
    api.post(f"/api/sessions/{sid}/undo")
    assert api.get("/api/practice").json()["total"] == 0


def test_a_conversation_left_halfway_is_offered_again(api):
    sid = start(api)
    turn(api, sid)
    assert api.get("/api/unfinished").json()["session"] is None  # nobody answered it
    turn(api, sid, "He don't want to pay.")
    assert api.get("/api/unfinished").json()["session"] == {"id": sid, "topic": "sales", "voice": "bf_emma", "who": None}
    api.post(f"/api/sessions/{sid}/finish")
    assert api.get("/api/unfinished").json()["session"] is None


def test_hint(api):
    sid = start(api)
    assert api.post(f"/api/sessions/{sid}/hint").status_code == 409
    turn(api, sid)
    assert api.post(f"/api/sessions/{sid}/hint").json() == stub_api.HINT


def test_findings_move_from_open_to_retest(api):
    sid = start(api)
    turn(api, sid)
    turn(api, sid, "He don't want to pay and I explained him the situation.")
    deck = api.get("/api/practice").json()
    assert (deck["total"], deck["open"], deck["learnt"]) == (2, 2, 0)
    assert deck["intervals"][0] == 1
    after = api.post(f"/api/practice/{deck['cards'][0]['id']}", json={"right": True}).json()
    assert (after["open"], after["due"]) == (1, 1)


def test_every_coach_has_a_portrait():
    drawings = (config.ROOT / "static" / "coaches.js").read_text(encoding="utf-8")
    assert all(f'"{voice}"' in drawings for voice in config.VOICES)


def test_interrupted_download_carries_on(stub_url, tmp_path):
    target = tmp_path / "voices" / "file.bin"
    target.parent.mkdir()
    target.with_name("file.bin.part").write_bytes(stub_api.FILE[:1000])
    setup.download(f"{stub_url}/file", target, hashlib.sha256(stub_api.FILE).hexdigest())
    assert target.read_bytes() == stub_api.FILE
    assert STUB.ranges[-1] == "bytes=1000-"


def test_damaged_download_is_thrown_away(stub_url, tmp_path):
    with pytest.raises(setup.SetupError, match="damaged"):
        setup.download(f"{stub_url}/file", tmp_path / "file.bin", "0" * 64)
    assert not list(tmp_path.iterdir())


def test_first_run_gets_everything_and_the_second_nothing(stub_url, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OLLAMA_URL", stub_url)
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    target = tmp_path / "speech.bin"
    monkeypatch.setattr(setup, "speech_files", lambda: [(f"{stub_url}/file", target, None)])
    STUB.installed, STUB.pulls = False, 0
    try:
        setup.ensure()
        assert target.exists() and STUB.installed and STUB.pulls == 1
        monkeypatch.setattr(setup, "download", None)
        setup.ensure()
        assert STUB.pulls == 1
    finally:
        STUB.installed = True


@pytest.mark.parametrize("apple", [True, False])
def test_each_kind_of_computer_asks_for_its_own_speech_files(apple, monkeypatch):
    monkeypatch.setattr(config, "APPLE_SILICON", apple)
    names = {target.name for _, target, _ in setup.speech_files()}
    assert "kokoro-v1.0.onnx" in names
    assert ("weights.safetensors" in names, "model.bin" in names) == (apple, not apple)


MEETING = {"topic": "own_meeting", "level": "steady", "voice": "bm_george", "brief": {
    "who": "The CFO of a retail client", "goal": "Approve the retest", "notes": "Budget {frozen} until May."}}


def test_own_meeting_is_rehearsed_from_the_notes(api):
    sid = api.post("/api/sessions", json=MEETING).json()["id"]
    turn(api, sid)
    system = STUB.requests[-1]["messages"][0]["content"]
    assert all(text in system for text in MEETING["brief"].values())
    turn(api, sid, "It depends, but one stolen laptop and we are in.")
    outcome = api.post(f"/api/sessions/{sid}/finish").json()["outcome"]
    assert outcome["decision"] == "partly" and len(outcome["missed"]) == 1
    assert [m["quote"] for m in outcome["landed"]] == ["one stolen laptop and we are in"]
    assert api.get("/api/progress").json()["sessions"][0]["who"] == "The CFO of a retail client"


def test_a_brief_goes_with_your_own_meeting_and_nothing_else(api):
    assert api.post("/api/sessions", json={**MEETING, "brief": None}).status_code == 422
    assert api.post("/api/sessions", json={**MEETING, "topic": "sales"}).status_code == 422
    assert api.post("/api/sessions", json={**MEETING, "brief": {**MEETING["brief"], "who": " "}}).status_code == 422


def test_plain_chats_have_no_verdict(api):
    sid = start(api)
    turn(api, sid)
    turn(api, sid, "He don't want to pay.")
    assert api.post(f"/api/sessions/{sid}/finish").json()["outcome"] is None


def test_second_attempt_is_compared_with_the_first(api, monkeypatch):
    first = api.post("/api/sessions", json=MEETING).json()["id"]
    turn(api, first)
    turn(api, first, "He don't want to pay and I explained him the situation.")
    api.post(f"/api/sessions/{first}/finish")
    second = api.post(f"/api/sessions/{first}/retry").json()["id"]
    detail = api.get(f"/api/sessions/{second}").json()
    assert detail["brief"] == MEETING["brief"] and detail["turns"][0]["coach"] == stub_api.REPLY
    assert detail["comparison"] is None

    monkeypatch.setitem(stub_api.FEEDBACK, "corrections", stub_api.FEEDBACK["corrections"][1:])
    turn(api, second, "He doesn't want to pay and I explained him the situation.")
    api.post(f"/api/sessions/{second}/finish")
    found = api.get(f"/api/sessions/{second}").json()["comparison"]
    assert [c["better"] for c in found["patched"]] == ["he doesn't want to pay"]
    assert [c["better"] for c in found["repeated"]] == ["I explained the situation to him"]
    assert (found["before"]["corrections"], found["now"]["corrections"]) == (2, 1)
    assert found["first_answers"][1].startswith("He doesn't")


def test_deleting_a_conversation_leaves_no_trace(api):
    kept, gone = start(api), api.post("/api/sessions", json=MEETING).json()["id"]
    turn(api, kept)
    turn(api, gone)
    turn(api, gone, "He don't want to pay the secret invoice.")
    assert api.get("/api/practice").json()["total"] == 2
    assert api.delete(f"/api/sessions/{gone}").status_code == 204
    assert api.get(f"/api/sessions/{gone}").status_code == 404
    assert api.get("/api/practice").json()["total"] == 0
    assert api.get(f"/api/sessions/{kept}").status_code == 200
    data = config.DB_PATH.read_bytes()
    assert b"secret invoice" not in data and b"retail client" not in data


def test_older_databases_are_upgraded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "old.db")
    with db.connect() as con:
        con.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, created_at TEXT, topic TEXT, level TEXT, voice TEXT, report TEXT)")
        con.execute("INSERT INTO sessions VALUES (1, 'x', 'sales', 'steady', 'bf_emma', NULL)")
        con.execute("CREATE TABLE turns (id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id), created_at TEXT, learner TEXT, coach TEXT NOT NULL, feedback TEXT)")
        con.execute("INSERT INTO turns VALUES (7, 1, 'x', 'Hello.', 'Hi.', NULL)")
    db.init()
    db.init()
    assert db.get_session(1)["brief"] is None and db.get_turns(1)[0]["learner"] == "Hello."
    db.delete_session(1)
    assert db.create_session("sales", "steady", "bf_emma") == 2
    assert db.add_turn(2, None, "Hi.") == 8


def test_notes_of_an_unanswered_meeting_are_forgotten(api):
    old = api.post("/api/sessions", json=MEETING).json()["id"]
    turn(api, old)
    recent = start(api)
    assert db.get_session(old)
    with db.connect() as con:
        con.execute("UPDATE sessions SET created_at = datetime('now', '-2 hours') WHERE id = ?", (old,))
    start(api)
    assert db.get_session(old) is None and db.get_session(recent)


def test_deleting_a_meeting_deletes_every_attempt(api):
    first = api.post("/api/sessions", json=MEETING).json()["id"]
    turn(api, first)
    second = api.post(f"/api/sessions/{first}/retry").json()["id"]
    third = api.post(f"/api/sessions/{second}/retry").json()["id"]
    turn(api, third, "He don't want to pay.")
    assert api.delete(f"/api/sessions/{second}").status_code == 204
    assert not any(db.get_session(s) for s in (first, second, third))
    assert api.get("/api/practice").json()["total"] == 0
    assert b"retail client" not in config.DB_PATH.read_bytes()


def test_answer_in_progress_when_the_conversation_is_deleted(api, monkeypatch):
    sid = start(api)
    turn(api, sid)
    original = llm.stream_reply

    async def deleted_meanwhile(*args):
        async for part in original(*args):
            yield part
        db.delete_session(sid)

    monkeypatch.setattr(llm, "stream_reply", deleted_meanwhile)
    assert kinds(turn(api, sid, "He don't want to pay."))[-1] == "error"
    db.save_feedback(999, stub_api.FEEDBACK)  # its turn is gone
    assert api.get("/api/practice").json()["total"] == 0


@pytest.mark.parametrize("headers, status", [
    ({"Sec-Fetch-Site": "cross-site"}, 403), ({"Sec-Fetch-Site": "same-site"}, 403),
    ({"Origin": "https://evil.example"}, 403), ({"Origin": "null"}, 403),
    ({"Sec-Fetch-Site": "same-origin"}, 201), ({"Origin": "http://testserver"}, 201), ({}, 201)])
def test_other_websites_cannot_act_for_the_learner(api, headers, status):
    body = {"topic": "sales", "level": "steady", "voice": "bf_emma"}
    assert api.post("/api/sessions", json=body, headers=headers).status_code == status


def test_endless_recordings_are_cut_short(monkeypatch):
    monkeypatch.setattr(speech, "MAX_MINUTES", 1 / 60)
    recording = io.BytesIO()
    with wave.open(recording, "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(16000)
        out.writeframes(bytes(2 * 16000 * 3))
    with pytest.raises(speech.SpeechError, match="longer than"):
        speech.decode(recording.getvalue())


def test_coach_remembers_the_start_and_the_latest_of_a_long_conversation():
    session = {"topic": "sales", "level": "steady", "voice": "bm_fable", "brief": None}
    turns = [{"learner": f"said {i}", "coach": "Go on."} for i in range(100)]
    system, *messages = llm.conversation(session, turns)
    said = [m["content"] for m in messages if m["role"] == "user"]
    assert said[:4] == ["said 0", "said 1", "said 2", "said 84"] and said[-1] == "said 99"
    assert "Fergus" in system["content"]


def test_a_failed_read_ahead_goes_unnoticed(api, monkeypatch):
    sid = start(api)
    turn(api, sid)

    async def broken(*_):
        monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:1")
        return llm.Feedback.model_validate(stub_api.FEEDBACK)

    monkeypatch.setattr(llm, "review", broken)
    assert kinds(turn(api, sid, "He don't want to pay.")) == ["reply", "feedback", "done"]
