import os, sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("LLM_API_KEY", None)  # tests must never hit a real API

import extractor
from app import create_app
from dates import parse_due

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
MON = date(2027, 1, 4)  # a Monday


def sample(name):
    return (SAMPLES / name).read_text()


# ---- dates
@pytest.mark.parametrize("phrase,expected", [
    ("by Friday", "2027-01-08"), ("tomorrow", "2027-01-05"), ("next Monday", "2027-01-11"),
    ("on 12 Jan", "2027-01-12"), ("end of the month", "2027-01-31"), ("2027-02-01", "2027-02-01"),
    ("no date here", None), ("", None)])
def test_parse_due(phrase, expected):
    assert parse_due(phrase, MON) == expected


# ---- extractor on the three required sample sets (+ an edge case)
def test_meeting_notes_owner_and_date():
    r = extractor.extract(sample("01_meeting_notes.txt"), MON)
    by_text = {t["text"]: t for t in r["tasks"]}
    assert by_text["Send the revised quote to the client"]["owner"] == "Sipho"
    assert by_text["Send the revised quote to the client"]["due"] == "2027-01-08"
    assert by_text["Book the venue"]["priority"] == "high"
    assert by_text["Review the design mockups"]["owner"] == "Me"


def test_someone_is_not_an_owner():
    r = extractor.extract(sample("01_meeting_notes.txt"), MON)
    inv = [t for t in r["tasks"] if "invoice" in t["text"].lower()][0]
    assert inv["owner"] is None and inv["due"] is None  # never invent owners/dates


def test_voice_note_finds_something_and_never_invents():
    r = extractor.extract(sample("02_voice_note_transcript.txt"), MON)
    assert len(r["tasks"]) >= 3
    thabo = [t for t in r["tasks"] if "Thabo" in t["text"] or t["owner"] == "Thabo"]
    assert thabo and thabo[0]["due"] is None  # "no idea when" -> no date


def test_no_owner_no_date_notes():
    r = extractor.extract(sample("03_messy_no_owners_no_dates.txt"), MON)
    assert any(t["owner"] == "Lerato" for t in r["tasks"])
    assert sum(1 for t in r["tasks"] if t["owner"] is None) >= 3


def test_notes_without_tasks_return_empty_list():
    assert extractor.extract(sample("04_edge_no_tasks.txt"), MON)["tasks"] == []


def test_clean_survives_garbage_from_llm():
    out = extractor._clean({"tasks": [{"text": "A", "owner": "null", "due": "Friday", "priority": "URGENT"},
                                      {"text": ""}, "junk", {"nope": 1}]}, MON)
    assert len(out["tasks"]) == 1
    t = out["tasks"][0]
    assert t["owner"] is None and t["due"] == "2027-01-08" and t["priority"] == "medium"


def test_llm_failure_falls_back(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setattr(extractor, "_extract_llm", lambda *a: (_ for _ in ()).throw(RuntimeError("quota")))
    r = extractor.extract("Sam will send the report by Friday.", MON)
    assert r["engine"] == "rules" and r["warning"] and r["tasks"]


# ---- API
@pytest.fixture
def client(tmp_path):
    return create_app(str(tmp_path / "t.db")).test_client()


def test_api_flow(client):
    r = client.post("/api/notes", json={"text": sample("01_meeting_notes.txt")}).get_json()
    assert r["tasks"]
    tid = r["tasks"][0]["id"]
    assert client.patch(f"/api/tasks/{tid}", json={"status": "done"}).get_json()["status"] == "done"
    assert client.patch(f"/api/tasks/{tid}", json={"due": "not-a-date"}).status_code == 400
    assert client.patch(f"/api/tasks/{tid}", json={"status": "weird"}).status_code == 400
    plan = client.get("/api/plan").get_json()
    assert "focus" in plan and "waiting_on" in plan


def test_empty_and_huge_input_rejected(client):
    assert client.post("/api/notes", json={"text": "   "}).status_code == 400
    assert client.post("/api/notes", json={"text": "x" * 30000}).status_code == 400


def test_duplicate_tasks_not_added_twice(client):
    client.post("/api/notes", json={"text": "Sam will send the report."})
    r = client.post("/api/notes", json={"text": "Sam will send the report."}).get_json()
    assert r["tasks"] == [] and r["duplicates_skipped"] == 1


def test_overdue_ranks_first(client):
    client.post("/api/notes", json={"text": "I need to file taxes by 2020-01-01.\nI need to water plants."})
    focus = client.get("/api/plan").get_json()["focus"]
    assert "overdue" in focus[0]["why"][0]


def test_html_in_notes_is_stored_as_text(client):
    client.post("/api/notes", json={"text": "I need to <script>alert(1)</script> fix it"})
    assert client.get("/api/tasks").status_code == 200  # rendering is done with textContent in app.js


# ---- bugs found while testing against the live API
def test_llm_empty_content_retries_without_json_mode(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "x")
    calls = []

    class Resp:
        ok, status_code, text = True, 200, ""
        def __init__(self, content): self._c = content
        def json(self): return {"choices": [{"message": {"content": self._c}, "finish_reason": "stop"}]}

    def fake_post(url, json=None, **kw):
        calls.append("response_format" in json)
        if "response_format" in json:
            return Resp(None)  # model returned null content
        return Resp('```json\n{"summary":"s","project":"p","tasks":[{"text":"Do it","owner":"Sam","due":"Friday","priority":"high"}]}\n```')

    monkeypatch.setattr(extractor.requests, "post", fake_post)
    r = extractor.extract("Sam will do it by Friday", MON)
    assert calls == [True, False] and r["engine"] == "llm"
    assert r["tasks"][0]["due"] == "2027-01-08"


def test_warning_contains_real_error(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "x")

    class Resp:
        ok, status_code, text = False, 404, "model not found"

    monkeypatch.setattr(extractor.requests, "post", lambda *a, **k: Resp())
    r = extractor.extract("Sam will send the report.", MON)
    assert r["engine"] == "rules" and "404" in r["warning"]
