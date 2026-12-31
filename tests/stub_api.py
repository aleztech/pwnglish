"""A stand-in for Ollama: same wire format, canned answers, no model needed."""
import json

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
app.state.requests = []
app.state.fail_schema = 0  # how many structured answers should fail next
app.state.status = None  # force an HTTP error on conversation calls

REPLY = (
    "Fair enough, but let me push back on that. If the client won't pay, isn't that a sign "
    "you never agreed on what they were buying? Tell me how you'd open that conversation."
)
FEEDBACK = {
    "natural_bits": ["at the end of the day"],
    "corrections": [
        {"original": "he don't want to pay", "native_could_say_it": False, "category": "incorrect", "better": "he doesn't want to pay",
         "explanation": "Third person singular takes doesn't.",
         "alternatives": ["he's refusing to pay", "he won't pay up"], "from_spanish": False},
        {"original": "I explained him the situation", "native_could_say_it": False, "category": "unnatural",
         "better": "I explained the situation to him",
         "explanation": "Explain needs to before the person, unlike le expliqué.",
         "alternatives": ["I walked him through it", "I talked him through the situation"],
         "from_spanish": True},
    ],
    "native_version": "The client was digging his heels in over the invoice, so I walked him through it.",
    "expressions": [{"expression": "dig your heels in", "meaning": "refuse to change your mind",
                     "example": "They dug their heels in over the price.", "kind": "idiom"}],
    "repeat_phrase": "I walked him through the situation.",
}
HINT = {"openings": ["The way I see it, ...", "What tends to happen is ..."],
        "phrase": "stand your ground", "phrase_meaning": "refuse to give in"}
REPORT = {
    "frequent_mistakes": [{"pattern": "Third person singular", "you_said": "he don't want",
                           "say_instead": "he doesn't want"}],
    "expressions": FEEDBACK["expressions"],
    "progress": "Your answers grew longer as you relaxed.",
    "areas_to_improve": ["Verb agreement: retell yesterday's meeting using only he and she."],
    "fluency_assessment": "You develop ideas well but lean on safe vocabulary.",
    "estimated_level": "B2+",
}


app.state.installed = True  # whether Ollama has the model
app.state.pulls = 0
app.state.ranges = []
FILE = bytes(range(256)) * 20


OUTCOME = {
    "landed": [{"quote": "one stolen laptop and we are in", "why": "It made the risk concrete."},
               {"quote": "words nobody said", "why": "Invented."}],
    "missed": [{"question": "isn't that a sign you never agreed on what they were buying?",
                "why": "You never answered it.", "better": "We agreed the scope in writing on [date]."}],
    "verdict": "Fine, it stays critical. The laptop did it for me.",
    "decision": "partly",
}


@app.get("/api/version")
async def version():
    return {"version": "0"}


@app.post("/api/show")
async def show():
    return JSONResponse({}, status_code=200 if app.state.installed else 404)


@app.post("/api/pull")
async def pull():
    app.state.installed = True
    app.state.pulls += 1
    lines = [{"status": "pulling", "total": 10, "completed": 5}, {"status": "success"}]
    return Response("".join(json.dumps(line) + "\n" for line in lines))


@app.get("/file")
async def file(request: Request):
    asked = request.headers.get("range")
    app.state.ranges.append(asked)
    if not asked:
        return Response(FILE)
    return Response(FILE[int(asked.removeprefix("bytes=").rstrip("-")):], status_code=206)


@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    app.state.requests.append(body)
    if app.state.status and body["stream"]:
        return JSONResponse({"error": "model not found"}, status_code=app.state.status)

    if not body["messages"]:
        return {"message": {"content": ""}, "done": True, "done_reason": "load"}
    if not body["stream"]:
        if app.state.fail_schema:
            app.state.fail_schema -= 1
            text, reason = '{"natural_bits": [', "length"
        else:
            keys = body["format"]["properties"]
            answer = OUTCOME if "verdict" in keys else REPORT if "progress" in keys else HINT if "openings" in keys else FEEDBACK
            text, reason = json.dumps(answer), "stop"
        return {"message": {"role": "assistant", "content": text}, "done": True, "done_reason": reason}

    def events():
        for word in REPLY.split(" "):
            yield json.dumps({"message": {"content": word + " "}, "done": False}) + "\n"
        yield json.dumps({"message": {"content": ""}, "done": True, "done_reason": "stop"}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")
