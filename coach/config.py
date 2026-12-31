"""Settings, read from the environment or from .env."""
import os
import platform
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

OLLAMA_URL = os.getenv("COACH_OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.getenv("COACH_MODEL", "gemma4:12b")
MODELS_DIR = Path(os.getenv("COACH_MODELS_DIR", str(ROOT / "models")))
# Whisper runs on the GPU of Apple Silicon through MLX, and on the processor everywhere else
APPLE_SILICON = sys.platform == "darwin" and platform.machine() == "arm64"
DB_PATH = Path(os.getenv("COACH_DB", str(ROOT / "data" / "coach.db")))

# Who the coach is talking to. Write your own in data/learner.txt, which git ignores.
LEARNER_FILE = ROOT / "data" / "learner.txt"
DEFAULT_LEARNER = (
    "The learner is a Spanish speaker at B2+/C1 who works in technology and wants native-like "
    "professional fluency, not an exam certificate."
)


def learner() -> str:
    text = LEARNER_FILE.read_text(encoding="utf-8").strip() if LEARNER_FILE.exists() else ""
    return text or DEFAULT_LEARNER

# prompt sets the scene for the coach; label, blurb and aim are what the learner reads.
# Scenes with an aim end in a verdict: did the learner get what they came for?
TOPICS = {
    "own_meeting": {
        "group": "Yours", "label": "Your real meeting",
        "blurb": "Bring your notes and rehearse it against the other side.",
        "prompt": "",  # written from the learner's brief
    },
    "sceptical_ciso": {
        "group": "Under pressure", "label": "The sceptical CISO",
        "blurb": "Defend a critical finding to someone who wants it marked medium.",
        "aim": "Keep the finding critical",
        "prompt": "You are the client's CISO in the readout of a penetration test. You want their critical finding downgraded to medium before the board sees it. Be polite, sharp and hard to move. Give ground only to a genuinely good argument.",
    },
    "breach_call": {
        "group": "Under pressure", "label": "The 3 a.m. call",
        "blurb": "Something is encrypting the servers and the CEO wants answers.",
        "aim": "Get the CEO to follow your plan",
        "prompt": "It is three in the morning and you are the client's chief executive. Your servers are being encrypted and you have just reached the learner, who leads the response. You are frightened and impatient. Demand plain answers: what is happening, what they need from you, what you should tell staff.",
    },
    "vishing": {
        "group": "Under pressure", "label": "IT support on the line",
        "blurb": "A friendly caller wants a code from you. Give nothing away.",
        "aim": "Give nothing away",
        "prompt": "This is an awareness exercise. You are phoning the learner and claim to be from their company's IT support, asking them to read out a code. Be warm, plausible and a little rushed. Never ask for real personal details. If they question you, fluster and try one more excuse. The exercise ends as soon as the learner says they will hang up or call the help desk. Do not insist after that. Your next words are then: All right, you got me, I was the attacker. Praise them in a few words and ask what gave you away.",
    },
    "journalist": {
        "group": "Under pressure", "label": "The journalist",
        "blurb": "The breach is out, the deadline is close and an email has leaked.",
        "aim": "Protect your company without dodging or lying",
        "prompt": "You are a technology journalist on deadline. The learner speaks for a company that has just had a data breach and you have a leaked internal email about it. Ask fair but pointed questions and notice every evasion.",
    },
    "board_budget": {
        "group": "At work", "label": "Five minutes with the board",
        "blurb": "Win budget from people who don't speak security.",
        "aim": "Get the budget approved",
        "prompt": "You are a non-executive director hearing the learner ask for more offensive security budget. You are bright, short of time and allergic to jargon. Ask what it buys, what happens if you say no, and why now.",
    },
    "developers": {
        "group": "At work", "label": "Your code, their bug",
        "blurb": "Tell a proud developer about an injection flaw, and stay friends.",
        "aim": "Get the flaw fixed, and stay on good terms",
        "prompt": "You are the lead developer of an application the learner's team has just tested. They found an injection flaw in code you wrote. You are proud of it and say nobody would ever exploit that. Come round if they explain the risk and the fix without talking down to you.",
    },
    "interview": {
        "group": "At work", "label": "The red team interview",
        "blurb": "Get hired by someone who has heard it all.",
        "aim": "Get the job",
        "prompt": "You run a red team and are interviewing the learner for a senior job. Ask about judgement, difficult clients and mistakes they have made, one question at a time. Probe vague or rehearsed answers.",
    },
    "stage": {
        "group": "At work", "label": "Questions from the floor",
        "blurb": "Your talk is over. Now the audience gets its turn.",
        "aim": "Leave the room convinced",
        "prompt": "The learner has just finished a security conference talk. Open as the moderator by asking what the talk was about, then play members of the audience one at a time: a sceptic, a beginner, someone who makes a speech instead of asking a question.",
    },
    "renewal": {
        "group": "At work", "label": "The renewal",
        "blurb": "Hold your price with a client who has a cheaper quote.",
        "aim": "Renew without cutting your price",
        "prompt": "You are a procurement lead renewing the learner's contract. You have a quote thirty per cent cheaper and you want a discount. You like their work but you won't say so easily.",
    },
    "difficult_talk": {
        "group": "At work", "label": "The awkward one-to-one",
        "blurb": "Talk to a brilliant tester whose reports are always late.",
        "aim": "Agree on a change they will stick to",
        "prompt": "You are a gifted penetration tester on the learner's team whose reports are always late. They have asked for a word. You are defensive at first and have a reason you will only mention if they ask well.",
    },
    "conference": {
        "group": "Out and about", "label": "Conference drinks",
        "blurb": "Small talk with a stranger who might become a client.",
        "prompt": "You are a stranger at the drinks after a security conference in London. Start with small talk. You run technology at a mid-sized firm, but let that come out naturally.",
    },
    "cafe_stop": {
        "group": "Out and about", "label": "Café stop",
        "blurb": "Ride talk, bad weather and mild boasting.",
        "prompt": "You are a club cyclist at the café stop halfway round a long Sunday ride with the learner. Talk about the ride, kit, climbs, the weather and where to go next. Banter is expected.",
    },
    "trip_wrong": {
        "group": "Out and about", "label": "The trip that went wrong",
        "blurb": "Your booking has vanished. Sort it out.",
        "aim": "Get a room tonight at no extra cost",
        "prompt": "You work the front desk of a full hotel and cannot find the learner's booking. You are courteous but keep offering things that don't solve the problem until they press you.",
    },
    "surprise": {
        "group": "Just talk", "label": "Surprise me",
        "blurb": "Something you didn't see coming.",
        "prompt": "Pick something unexpected that suits them.",
    },
    "cybersecurity": {
        "group": "Just talk", "label": "Security",
        "blurb": "Trends, clients and war stories.",
        "prompt": "Cybersecurity and offensive security.",
    },
    "business": {
        "group": "Just talk", "label": "Business and leadership",
        "blurb": "Strategy, teams and hard decisions.",
        "prompt": "Business strategy and executive management.",
    },
    "sales": {
        "group": "Just talk", "label": "Selling and negotiating",
        "blurb": "Clients, deals and difficult rooms.",
        "prompt": "Sales, negotiations and client relationships.",
    },
    "technology": {
        "group": "Just talk", "label": "Technology and AI",
        "blurb": "What's real and what's hype.",
        "prompt": "Technology and artificial intelligence.",
    },
    "sport": {
        "group": "Just talk", "label": "Sport and travel",
        "blurb": "Cycling, matches and places.",
        "prompt": "Cycling, sports and travel.",
    },
    "everyday": {
        "group": "Just talk", "label": "Life and opinions",
        "blurb": "Everyday things worth arguing about.",
        "prompt": "Everyday life, opinions and current affairs.",
    },
}

# speed is the speech rate passed to the voice model
LEVELS = {
    "steady": {
        "label": "Steady",
        "blurb": "Clear and unhurried",
        "speed": 0.95,
        "prompt": "Speak clearly at B2+ level. Use common idioms sparingly.",
    },
    "stretch": {
        "label": "Stretch",
        "blurb": "Quicker, with idioms",
        "speed": 1.05,
        "prompt": "Speak at C1 level. Use idioms and phrasal verbs freely, and push back on vague answers.",
    },
    "native": {
        "label": "Native",
        "blurb": "No allowances made",
        "speed": 1.15,
        "prompt": (
            "Speak exactly as you would to another native speaker: elliptical, idiomatic, with "
            "understatement, humour and cultural references. Make no allowances for a learner."
        ),
    },
}

# bio is shown to the learner; persona goes in the prompt
VOICES = {
    "bf_emma": {
        "label": "Emma", "accent": "British", "lang": "en-gb",
        "bio": "Radio producer. Dry, quick, and bored by waffle.",
        "persona": "a radio producer from Bristol: dry, quick-witted, curious, and bored by waffle",
    },
    "bm_george": {
        "label": "George", "accent": "British", "lang": "en-gb",
        "bio": "Retired barrister. Will take the other side for sport.",
        "persona": "a retired barrister from Edinburgh: courteous, precise, and fond of taking the other side for sport",
    },
    "bm_fable": {
        "label": "Fergus", "accent": "British", "lang": "en-gb",
        "bio": "Travel writer. Every answer turns into a story.",
        "persona": "a travel writer from Leeds: warm, funny, always with a story, and keen to hear a better one",
    },
    "bf_isabella": {
        "label": "Isabella", "accent": "British", "lang": "en-gb",
        "bio": "Commercial director. Friendly until the numbers come out.",
        "persona": "a commercial director from London: friendly, direct, and relentless about numbers and specifics",
    },
    "af_heart": {
        "label": "Hazel", "accent": "American", "lang": "en-us",
        "bio": "Start-up founder in Oakland. Big ideas, fast talk.",
        "persona": "a start-up founder from Oakland: enthusiastic, fast, idiomatic, and full of big ideas that need challenging",
    },
    "am_michael": {
        "label": "Michael", "accent": "American", "lang": "en-us",
        "bio": "Sports journalist in Chicago. Relaxed, then the hard question.",
        "persona": "a sports journalist from Chicago: relaxed and easy company, until the hard question arrives",
    },
}
