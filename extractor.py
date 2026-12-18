"""Turn messy notes into {summary, project, tasks[]}.

Two engines behind one function:
  1. LLM (any OpenAI-compatible API) -> better at messy, implicit language.
  2. Rule-based fallback             -> works offline / with no key / when the LLM fails.

Whatever the LLM returns is validated and cleaned before it is trusted (see `_clean`).
"""
import json
import os
import re
from datetime import date

import requests

from dates import parse_due

PRIORITIES = ("high", "medium", "low")
FIRST_PERSON = re.compile(r"\b(i|me|my|myself|i'm|i'll|i've|we|our|us)\b", re.I)


# ----------------------------------------------------------------------------- LLM engine
SYSTEM_PROMPT = """You turn messy notes into structured data. Reply with JSON only:
{"summary": "2-3 sentence summary",
 "project": "short project/topic name (1-3 words)",
 "tasks": [{"text": "imperative action", "owner": "person's name or null",
            "due": "YYYY-MM-DD or null", "priority": "high|medium|low",
            "source": "the exact sentence from the notes this came from"}]}
Rules:
- Only include real commitments/actions, not discussion or decisions already done.
- Never invent an owner or a due date. If the text does not state one, use null.
- Owner is "Me" ONLY when the notes themselves say I / me / my / we. "Need to fix X", "please review Y" or a bare action with no subject has owner null, even if it sounds like a to-do for the writer.
- Resolve relative dates ("Friday", "next week") using today's date, given below.
- Also include things other people promised to do (owner = that person) and assignments or deadlines the speaker mentions (owner "Me").
- Include actions even when no owner or no date is stated: use null for the missing part. Never drop a task just because nobody is named (for example "Someone should fix X" is a task with owner null).
- priority: high if the text says urgent, asap, must, critical, blocking, overdue or a hard deadline; low if it says maybe / when possible; otherwise medium."""


def llm_configured() -> bool:
    return bool(os.getenv("LLM_API_KEY"))


def _llm_chat(messages, json_mode=True, timeout=60):
    base = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"}

    def call(use_json_mode: bool) -> str:
        body = {"model": os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"), "messages": messages, "temperature": 0.1}
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        r = requests.post(f"{base}/chat/completions", json=body, timeout=timeout, headers=headers)
        if not r.ok:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
        choice = r.json()["choices"][0]
        content = (choice.get("message") or {}).get("content")
        if not content or not content.strip():  # some models return null content (blocked/empty/thinking-only)
            raise RuntimeError(f"Model returned empty content (finish_reason={choice.get('finish_reason')})")
        return content

    try:
        return call(json_mode)
    except RuntimeError as e:
        if json_mode and "empty content" in str(e):
            return call(False)  # retry once without JSON mode; _extract_llm strips code fences anyway
        raise


def _extract_llm(text: str, today: date) -> dict:
    raw = _llm_chat([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Today is {today.strftime('%A %Y-%m-%d')}.\n\nNOTES:\n{text}"},
    ])
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()  # models love code fences
    return json.loads(raw)


# ----------------------------------------------------------------------------- rule-based engine
NAME = r"[A-Z][a-z]+(?:\s[A-Z][a-z]+)?"
VERBS = r"(?:will|to|should|needs? to|must|can you|could you|has to|is going to|'ll|is responsible for)"
OWNER_RE = re.compile(rf"^(?:action[: ]*|todo[: ]*|ai[: ]*)?(?P<owner>{NAME}|I|We)\s+{VERBS}\s+(?P<task>.+)$")
CUES = re.compile(r"\b(action|todo|to-do|follow up|follow-up|need(?:s)? to|should|must|will|please|"
                  r"make sure|remember to|don't forget|deadline|due|send|book|call|email|finish|prepare|"
                  r"review|submit|schedule|fix|update|write|buy|pay)\b", re.I)
NOT_TASK = re.compile(r"^(summary|agenda|attendees|notes?|date|meeting|decided|decision)\b", re.I)
HIGH = re.compile(r"\b(urgent|asap|critical|blocker|blocking|immediately|important|must|deadline|overdue)\b", re.I)
LOW = re.compile(r"\b(maybe|someday|nice to have|if time|when possible|eventually|low priority)\b", re.I)
VAGUE_OWNERS = {"someone", "somebody", "anyone", "anybody", "everyone", "everybody", "nobody", "team", "they"}
PROJECT_HINT = re.compile(r"\b(?:project|topic|regarding)\s*:\s*([A-Za-z0-9 &-]{3,30})", re.I)


def _split(text: str):
    for line in re.split(r"[\n\r]+", text):
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)]|\[\s?\])\s*", "", line).strip()
        if not line:
            continue
        for s in re.split(r"(?<=[.!?])\s+", line):  # works for lowercase voice transcripts too
            for part in re.split(r",?\s+\b(?:oh and|and also|also)\b,?\s+", s):
                if part.strip():
                    yield part.strip()


def _extract_rules(text: str, today: date) -> dict:
    tasks, seen = [], set()
    for sent in _split(text):
        sent = re.sub(r"(?i)^(?:ok so|oh and|and also|also|and|so)\s+", "", sent)  # spoken filler
        if NOT_TASK.match(sent) and not re.match(r"(?i)action", sent):
            continue
        if not CUES.search(sent) and not re.match(r"(?i)(action|todo)", sent):
            continue
        owner, body = None, sent
        m = OWNER_RE.match(sent) or OWNER_RE.match(re.sub(r"^i\b", "I", sent))
        said = re.match(rf"^(?P<owner>{NAME})\s+(?:said|says|promised)\s+(?:he|she|they)(?:'ll|\s+will)\s+(?P<task>.+)$", sent)
        vague = re.match(r"(?i)^(?:someone|somebody|anyone)\s+(?:should|needs? to|must|has to)\s+(?P<task>.+)$", sent)
        if said:
            m = said
        if vague:
            m, owner, body = None, None, vague["task"]
        loose = re.search(r"(?i)\b(?:keep forgetting to|forgot to|remember to|need to|have to)\s+(?P<task>.+)$", sent)
        if loose and not m and not vague:
            owner = "Me" if re.match(r"(?i)^(i|so i)\b", sent) else None
            body = loose["task"]
        if m:
            o = m["owner"]
            owner = {"I": "Me", "We": "Team"}.get(o, o)
            if owner.lower() in VAGUE_OWNERS:  # "Someone should..." is NOT an owner
                owner = None
            body = m["task"]
        elif re.match(r"(?i)(please|don't forget|remember to|make sure)", sent):
            owner = None
        if owner is None and not vague and re.match(r"(?i)^i\b", sent):
            owner = "Me"
        due = parse_due(sent, today)
        body = body.strip(" .,;")
        body = re.sub(r"(?i)\s*,?\s*\b(?:so i\b|no idea|not sure)\b.*$", "", body)
        body = re.sub(r"\s*[,\-–]\s*(urgent|asap|critical|important|deadline).*$", "", body, flags=re.I)
        body = re.sub(r"\s*\b(by|before|due|on)\s+(?:next\s+)?(?:\w+day|tomorrow|today|eod|\d{1,2}(?:st|nd|rd|th)?\s+\w+|\w+\s+\d{1,2}|end of \w+(?: \w+)?)$", "", body, flags=re.I)
        body = re.sub(r"\s+(tomorrow|today)$", "", body, flags=re.I)
        body = re.sub(r"^(maybe|perhaps)\s+", "", body, flags=re.I).strip(" .,;") or sent
        body = body[0].upper() + body[1:]
        key = body.lower()
        if key in seen:
            continue
        seen.add(key)
        pr = "high" if HIGH.search(sent) else "low" if LOW.search(sent) else "medium"
        tasks.append({"text": body, "owner": owner, "due": due, "priority": pr, "source": sent})

    task_sources = {t["source"] for t in tasks}
    sents = [x for x in _split(text) if x not in task_sources and not re.match(r"(?i)(attendees|date|agenda)\b", x)]
    summary = " ".join(sents[:3])[:300] if sents else (tasks and f"{len(tasks)} action item(s) found." or "")
    m = PROJECT_HINT.search(text)
    project = m[1].strip().title() if m else None
    return {"summary": summary, "project": project, "tasks": tasks}


# ----------------------------------------------------------------------------- validation + entry point
def _clean(data: dict, today: date, note_text: str | None = None) -> dict:
    """Never trust model output: coerce types, drop junk, re-validate dates and owners."""
    tasks = []
    for t in (data.get("tasks") or []):
        if not isinstance(t, dict) or not str(t.get("text", "")).strip():
            continue
        due = t.get("due")
        try:
            due = date.fromisoformat(due).isoformat() if due else None
        except (ValueError, TypeError):
            due = parse_due(str(due or ""), today)  # model wrote "Friday"? resolve it ourselves
        owner = (t.get("owner") or "").strip() or None
        if owner and owner.lower() in ("null", "none", "unknown", "n/a", "unassigned"):
            owner = None
        # Guard: a note with no first-person words (e.g. a standup) can't make the owner "Me".
        if owner == "Me" and note_text is not None and not FIRST_PERSON.search(note_text):
            owner = None
        pr = str(t.get("priority", "medium")).lower()
        tasks.append({"text": str(t["text"]).strip(), "owner": owner, "due": due,
                      "priority": pr if pr in PRIORITIES else "medium",
                      "source": str(t.get("source", ""))[:300]})
    return {"summary": str(data.get("summary") or "").strip(),
            "project": (str(data.get("project") or "").strip() or None),
            "tasks": tasks}


def extract(text: str, today: date | None = None) -> dict:
    today = today or date.today()
    engine, warning = "rules", None
    if llm_configured():
        try:
            result = _clean(_extract_llm(text, today), today, note_text=text)
            result["engine"] = "llm"
            return result
        except Exception as e:  # network, bad JSON, quota... fall back instead of failing the user
            warning = f"AI extraction failed: {e}. Used the built-in rules instead."
    result = _clean(_extract_rules(text, today), today)
    result["engine"], result["warning"] = engine, warning
    return result


def answer_question(question: str, notes: list[dict], tasks: list[dict]) -> dict:
    """Answer a question about past notes. LLM if available, keyword search otherwise."""
    if llm_configured():
        try:
            ctx = "\n\n".join(f"[Note {n['id']}: {n['title']} | {n['created_at'][:10]}]\n{n['raw'][:1500]}"
                              for n in notes[:25])
            out = _llm_chat([
                {"role": "system", "content": "Answer ONLY from the notes provided. Cite note ids like [Note 3]. "
                                              "If the notes don't contain the answer, say so plainly."},
                {"role": "user", "content": f"{ctx}\n\nQUESTION: {question}"},
            ], json_mode=False)
            return {"answer": out, "engine": "llm"}
        except Exception as e:
            pass
    words = {w for w in re.findall(r"[a-z0-9]{3,}", question.lower())} - {"the", "what", "when", "who", "did", "and", "for", "about", "with", "was", "are", "have"}
    hits = []
    for n in notes:
        score = sum(1 for w in words if w in n["raw"].lower())
        if score:
            hits.append((score, n))
    hits.sort(key=lambda x: -x[0])
    if not hits:
        return {"answer": "No matching notes found. (Add an AI key in .env for real question answering.)", "engine": "keyword"}
    lines = [f"Closest notes (keyword search, no AI key set):"] + [f"• Note {n['id']} – {n['title']}" for _, n in hits[:3]]
    return {"answer": "\n".join(lines), "engine": "keyword"}