"""Checking what the learner says now against what they got wrong before."""
import re


def words(text: str) -> list[str]:
    text = text.lower().replace("\u2019", "'").replace("'", "")
    return re.findall(r"[^\W_]+", text)


def matches(heard: str, card: dict) -> bool:
    """True if the corrected phrase, or an alternative, was said word for word."""
    said = words(heard)
    for target in (card["better"], *card["correction"]["alternatives"]):
        wanted = words(target)
        n = len(wanted)
        if n and any(said[i:i + n] == wanted for i in range(len(said) - n + 1)):
            return True
    return False


def compare(before: list[dict], now: list[dict]) -> dict:
    """What became of the first attempt's mistakes in the second one."""
    def corrections(turns: list[dict]) -> list[dict]:
        return [c for t in turns for c in (t["feedback"] or {}).get("corrections", [])]

    def answers(turns: list[dict]) -> list[str]:
        return [t["learner"] for t in turns if t["learner"]]

    said = " ".join(answers(now))
    again = {tuple(words(c["better"])) for c in corrections(now)}
    patched, repeated, seen = [], [], set()
    for c in corrections(before):
        key = tuple(words(c["better"]))
        if key in seen:
            continue
        seen.add(key)
        item = {"original": c["original"], "better": c["better"], "category": c["category"]}
        if key in again or matches(said, {"better": c["original"], "correction": {"alternatives": []}}):
            repeated.append(item)
        elif matches(said, {"better": c["better"], "correction": c}):
            patched.append(item)
    first = [(answers(turns) or [None])[0] for turns in (before, now)]
    return {"patched": patched, "repeated": repeated, "first_answers": first}
