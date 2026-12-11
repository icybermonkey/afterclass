import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from afterclass import ask, config, server
from afterclass.ai.local import LocalProvider
from afterclass.ai.schema import AskAnswer, json_schema
from afterclass.model import Card, Chapter, Lesson, Segment
from afterclass.steps import ai as ai_step


def lesson_dict():
    def seg(t, text, sp="A", para=False):
        return {"start": t, "end": t + 3, "text": text, "speaker": sp, "para": para}

    cards = [
        {"id": 0, "kind": "slide", "start": 0, "end": 60, "title": "Assessment", "text": "no exam, four graded task sheets",
         "segments": [seg(1, "Welcome to the course.", para=True), seg(5, "There is no exam.")]},
        {"id": 1, "kind": "slide", "start": 60, "end": 120, "title": "Opaque Predicates", "text": "known truth value",
         "segments": [seg(61, "An opaque predicate has a known outcome.", para=True)]},
        {"id": 2, "kind": "slide", "start": 120, "end": 180, "title": "Virtual Machines", "text": "bytecode handlers dispatcher",
         "segments": [seg(121, "Now we talk about virtual machines.", para=True), seg(125, "Is it fast?", "B", True)]},
        {"id": 3, "kind": "demo", "start": 180, "end": 240, "title": "", "text": "",
         "segments": [seg(181, "Back to virtual machines in the demo.", para=True)]},
    ]
    return {"id": "x", "title": "Test lesson", "duration": 240, "cards": cards,
            "chapters": [{"title": "Intro", "card": 0}, {"title": "VMs", "card": 2}], "ai": None}


def test_bm25_and_first_mention():
    idx = ask.Index(ask.passages(lesson_dict()))
    assert ask.first_mention(idx, "where do we start talking about virtual machines?")["t"] == 120
    assert ask.first_mention(idx, "is there an exam")["card"] == 0
    assert ask.words("graded grading grade") == ["grad", "grad", "grad"]


def test_offline_answer_without_model():
    r = ask.answer(lesson_dict(), "virtual machines", provider=None)
    assert r["provider"] is None and r["answer"] == "" and r["main_time"] == 120 and r["sources"]


# --- server ---------------------------------------------------------------

@pytest.fixture
def lesson_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "config.toml"))
    folder = tmp_path / "lesson"
    (folder / "data").mkdir(parents=True)
    (folder / "media").mkdir()
    (folder / "index.html").write_text("<html>ok</html>")
    (folder / "data" / "lesson.json").write_text(json.dumps(lesson_dict()))
    (folder / "media" / "v.mp4").write_bytes(bytes(range(256)) * 4)
    httpd = server.make_server(folder, 0)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield folder, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def call(url, method="GET", body=None, headers=None):
    h = {"X-Afterclass": "1", "Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_server_guards(lesson_folder):
    _folder, base = lesson_folder
    assert call(base + "/api/state", headers={"X-Afterclass": ""})[0] == 403
    assert call(base + "/api/state", headers={"Origin": "https://evil.example"})[0] == 403
    assert call(base + "/api/state", headers={"Host": "evil.example"})[0] == 403
    assert call(base + "/notes/notes.json")[0] == 404
    assert call(base + "/api/state")[0] == 200


def test_notes_are_saved_atomically_in_the_folder(lesson_folder):
    folder, base = lesson_folder
    status, _, _ = call(base + "/api/notes", "PUT", {"stars": {"2": True}, "notes": {"2": "VMs!"}, "evil": 1,
                                                       "title": "  My SPCS lesson  "})
    assert status == 200
    saved = json.loads((folder / "notes" / "notes.json").read_text())
    assert saved == {"stars": {"2": True}, "notes": {"2": "VMs!"}, "speakers": {}, "speaker_fix": {}, "speaker_merge": {},
                     "title": "My SPCS lesson"}
    assert not list((folder / "notes").glob(".*.tmp"))


def test_range_requests_for_seeking(lesson_folder):
    _folder, base = lesson_folder
    status, body, headers = call(base + "/media/v.mp4", headers={"Range": "bytes=10-19"})
    assert status == 206 and body == bytes(range(10, 20)) and headers["Content-Range"] == "bytes 10-19/1024"


def test_settings_never_return_keys(lesson_folder, monkeypatch):
    _folder, base = lesson_folder
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-1234567890abcd")
    status, body, _ = call(base + "/api/settings")
    assert status == 200 and b"fake-key-1234567890abcd" not in body and b"abcd" in body  # masked only
    status, body, _ = call(base + "/api/settings", "PUT", {"media": "delete"})
    assert status == 400


def test_ask_search_mode_and_online_gate(lesson_folder, monkeypatch):
    _folder, base = lesson_folder
    status, body, _ = call(base + "/api/ask", "POST", {"question": "virtual machines", "mode": "search"})
    assert status == 200
    assert json.loads(body)["main_time"] == 120  # the "Virtual Machines" slide, without any model
    config.set_value("allow_online", "off")
    status, body, _ = call(base + "/api/ask", "POST", {"question": "what is x", "mode": "general"})
    assert status == 403


# --- local provider against a fake OpenAI-compatible server --------------------

class FakeLMStudio(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def _send(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/models":
            return self._send({"data": [{"id": "text-embedding-x"}, {"id": "tiny-model"}]})
        if self.path == "/api/v0/models":
            return self._send({"data": [{"id": "tiny-model", "loaded_context_length": 9000}]})
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLMStudio.calls.append(req)
        schema = req["response_format"]["json_schema"]["schema"]
        if list(schema["properties"]) == ["lesson_summary"]:
            content = {"lesson_summary": "All parts together."}
        elif "chapters" in schema["properties"]:
            first = int(req["messages"][1]["content"].split("(cards ")[1].split("-")[0]) if "(cards " in req["messages"][1]["content"] else 0
            content = {"lesson_title": "Whole lesson", "lesson_summary": f"Part {first}.",
                       "chapters": [{"start_card": first, "title": f"Part {first}"},
                                    {"start_card": first + 1, "title": f"Part {first}b"}],
                       "glossary": [{"term": f"T{first}", "definition": "d", "card": first}]}
        else:
            content = {"answer": "It starts at 2:00, where the lecturer introduces virtual machines.",
                       "main_time": 121.0, "sources": [181.0], "in_lesson": True}
        self._send({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20}})


def test_local_provider_and_parts(monkeypatch, tmp_path):
    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "c.toml"))
    httpd = HTTPServer(("127.0.0.1", 0), FakeLMStudio)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    config.set_value("local_llm_url", f"http://127.0.0.1:{httpd.server_address[1]}/v1")
    p = LocalProvider()
    assert p.available() == (True, "")
    assert p.pick_model("") == "tiny-model"  # embedding models are skipped
    assert p.context_limit("tiny-model") == 9000

    # A lesson too long for 9000 tokens is done in parts, then merged
    cards = [Card(id=i, kind="slide", start=i * 60.0, end=i * 60.0 + 60, title=f"S{i}",
                  segments=[Segment(i * 60.0, i * 60.0 + 5, "word " * 900)]) for i in range(8)]
    les = Lesson(id="y", title="Long", source="video", cards=cards, chapters=[Chapter("C", 0)])
    FakeLMStudio.calls.clear()
    result, usage = ai_step.run(p, les, "tiny-model")
    assert len(FakeLMStudio.calls) >= 3  # several parts + one call that merges their summaries
    assert result.lesson_summary == "All parts together."
    assert result.lesson_title == "Whole lesson"
    assert len(result.chapters) >= 4 and usage.input_tokens == 100 * len(FakeLMStudio.calls)
    with pytest.raises(Exception, match="web"):
        p.run("s", "p", json_schema(), "tiny-model", web=True)
    httpd.shutdown()


def test_model_answer_has_own_words_main_time_and_sources(monkeypatch, tmp_path):
    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "c.toml"))
    httpd = HTTPServer(("127.0.0.1", 0), FakeLMStudio)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    config.set_value("local_llm_url", f"http://127.0.0.1:{httpd.server_address[1]}/v1")
    r = ask.answer(lesson_dict(), "where do we start talking about virtual machines?", LocalProvider(), "", t=30)
    assert r["answer"].startswith("It starts at 2:00")
    assert r["main_time"] == 121.0
    assert [s["t"] for s in r["sources"]] == [181.0] and "virtual machines" in r["sources"][0]["text"]
    prompt = FakeLMStudio.calls[-1]["messages"][1]["content"]
    assert "Use that only if the question says" in prompt  # the current moment is context, not the topic
    httpd.shutdown()


def test_start_questions_use_the_earliest_strong_match(monkeypatch, tmp_path):
    """A model that points into the middle of a topic is corrected to where the topic starts."""
    class Late:
        name = "fake"

        def run(self, system, prompt, schema, model, **kw):
            from afterclass.ai.base import Usage
            return {"answer": "VMs come up in the demo.", "main_time": 181.0, "sources": [], "in_lesson": True}, Usage(model="m")

    r = ask.answer(lesson_dict(), "where do we start talking about virtual machines?", Late(), "")
    assert r["main_time"] == 120 and [s["t"] for s in r["sources"]] == [181.0]
    r = ask.answer(lesson_dict(), "what happens in the virtual machine demo?", Late(), "")
    assert r["main_time"] == 181.0  # not a "start" question: the model's choice stays


def test_page_embeds_the_same_ask_prompt(tmp_path):
    """The file:// page asks local models directly; its prompt, schema and stop words come from ask.py."""
    from afterclass.ai.schema import AskAnswer
    from afterclass.steps import render

    cfg = render.ask_config(tmp_path)
    assert cfg["system"] == ask.ASK_SYSTEM
    assert cfg["schema"] == json_schema(AskAnswer)
    assert set(cfg["stop"]) == ask.STOP
    assert cfg["open_cmd"] == f"afterclass open '{tmp_path}'"
    les = Lesson(id="z", title="T", source="video", cards=[Card(id=0, kind="slide", start=0, end=1)])
    out = tmp_path / "index.html"
    render.render(les, out)
    page = out.read_text()
    assert "/*ASK_DATA*/" not in page and '"main_time"' in page


def test_model_picker_options_and_choice(monkeypatch, tmp_path):
    from afterclass import setup_ai
    from afterclass.ai.registry import PROVIDERS

    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "c.toml"))
    monkeypatch.setattr(setup_ai, "status", lambda: {"apps": [
        {"name": "LM Studio", "running": True, "loaded": ["gemma"], "models": [{"name": "gemma"}, {"name": "qwen"}]},
        {"name": "Ollama", "running": False, "loaded": [], "models": []}]})
    for name in ("claude", "claude-code"):
        monkeypatch.setattr(PROVIDERS[name], "available", lambda: (False, "no"))
    config.set_value("ask_provider", "local")
    config.set_value("ask_model", "qwen")
    m = server.model_options()
    local = [(o["model"], o["online"]) for o in m["options"] if o["provider"] == "local"]
    assert local == [("gemma", False), ("qwen", False)]
    assert all(o["online"] and not o["available"] for o in m["options"] if o["provider"].startswith("claude"))
    assert m["current"] == {"provider": "local", "model": "qwen"}


def test_a_second_open_reuses_the_running_server(lesson_folder, monkeypatch):
    folder, base = lesson_folder
    port = int(base.rsplit(":", 1)[1])
    assert server.running_url(folder.resolve(), start=port, tries=1) == base + "/index.html"
    assert server.running_url(folder.parent, start=port, tries=1) is None  # another folder: start a new one
    opened = []
    monkeypatch.setattr(server.subprocess, "run", lambda cmd, **kw: opened.append(cmd))
    real = server.running_url
    monkeypatch.setattr(server, "running_url", lambda f: real(f, start=port, tries=1))
    assert server.serve(folder) == 0 and opened == [["open", base + "/index.html"]]


def test_afterclass_links():
    from pathlib import Path

    assert server.folder_from_url("afterclass://open?folder=%2FUsers%2Fx%2FSMF%20-%20Module%201") == Path("/Users/x/SMF - Module 1")
    assert server.folder_from_url("lecap://open?folder=%2Fx") == Path("/x")  # pages built before the rename
    for bad in ("https://open?folder=/x", "afterclass://run?folder=/x", "afterclass://open?folder=x", "afterclass://open"):
        with pytest.raises(server.AfterclassError):
            server.folder_from_url(bad)


def test_local_server_start_and_stop_endpoints(lesson_folder, monkeypatch):
    from afterclass import setup_ai

    _folder, base = lesson_folder
    seen = []
    monkeypatch.setattr(setup_ai, "start_server", lambda app=None: seen.append(("start", app)) or {"ok": True, "message": "up"})
    monkeypatch.setattr(setup_ai, "stop_server", lambda app: seen.append(("stop", app)) or {"ok": True, "message": "down"})
    status, body, _ = call(base + "/api/local/start", "POST", {})
    assert status == 200 and json.loads(body)["message"] == "up" and "providers" in json.loads(body)
    assert call(base + "/api/local/stop", "POST", {"app": "ollama"})[0] == 200
    assert seen == [("start", None), ("stop", "ollama")]
    assert call(base + "/api/local/start", "POST", {}, headers={"Origin": "https://evil.example"})[0] == 403
    assert "local_apps" in json.loads(call(base + "/api/state")[1])


def test_an_old_lesson_page_is_rebuilt_from_the_current_template(lesson_folder):
    from afterclass.steps import render

    folder, base = lesson_folder
    page = call(base + "/index.html")[1].decode()  # make_server refreshed the "<html>ok</html>" page
    assert 'id="vctl"' in page and "Test lesson" in page and page == (folder / "index.html").read_text()
    (folder / "notes").mkdir()
    (folder / "notes" / "notes.json").write_text('{"notes": {"1": "remember me"}}')
    assert render.refresh(folder) and "remember me" in (folder / "index.html").read_text()
    assert not render.refresh(folder)  # nothing changed: not written again


def test_stop_a_running_answer_of_the_local_model(lesson_folder, monkeypatch):
    """The Ask box's Stop: the server closes the connection to LM Studio and answers {cancelled}."""
    from afterclass.ai import local

    _folder, base = lesson_folder
    started, released = threading.Event(), threading.Event()

    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            started.set()
            released.wait(10)  # a model that takes "forever"

    llm = HTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=llm.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{llm.server_address[1]}"
    monkeypatch.setattr(local.LocalProvider, "server", lambda self: {"name": "LM Studio", "url": url, "kind": "openai", "models": ["m"]})
    config.set_value("ask_provider", "local")
    out = {}
    t = threading.Thread(target=lambda: out.update(r=call(base + "/api/ask", "POST", {"id": "q1", "question": "virtual machines?"})))
    t.start()
    assert started.wait(5)
    assert json.loads(call(base + "/api/ask/cancel", "POST", {"id": "q1"})[1]) == {"stopped": True}
    t.join(5)
    released.set()
    llm.shutdown()
    assert not t.is_alive() and json.loads(out["r"][1]) == {"cancelled": True}
    assert json.loads(call(base + "/api/ask/cancel", "POST", {"id": "q1"})[1]) == {"stopped": False}  # already over
    assert json.loads(call(base + "/api/state")[1])["chat"] == []  # a stopped question isn't kept


def test_ask_uses_the_speaker_corrections_from_the_page():
    lesson = lesson_dict()
    lesson["speaker_corrections"] = {"speakers": {"C": "Mia"}, "speaker_fix": {"5.00": "C"}, "speaker_merge": {"B": "C"}}
    items = [p for p in ask.passages(lesson) if p["kind"] == "speech"]
    # 5.0 moved to C: its own passage now; B ("Is it fast?") was merged into C
    assert [(p["t"], p["speaker"]) for p in items][:3] == [(1, "A"), (5, "C"), (61, "A")]
    assert next(p for p in items if p["t"] == 125)["speaker"] == "C"
    assert ask.speaker_label(lesson, "C") == "Mia" and ask.speaker_label(lesson, "A") == "Lecturer"


def test_speaker_endpoints(lesson_folder):
    import numpy as np

    folder, base = lesson_folder
    rng = np.random.default_rng(5)
    x, y = rng.standard_normal(192), rng.standard_normal(192)
    starts = [1, 5, 61, 121, 125, 181]
    emb = [v / np.linalg.norm(v) for v in (x + 0.2 * rng.standard_normal(192) if i % 2 == 0 else y + 0.2 * rng.standard_normal(192)
                                           for i in range(len(starts)))]
    np.savez(folder / "data" / "voices.npz", starts=np.array(starts, float), ok=np.ones(len(starts), bool), emb=np.stack(emb))
    status, body, _ = call(base + "/api/speakers/similar", "POST", {"starts": [5], "candidates": [1, 61, 121, 181]})
    assert status == 200 and sorted(json.loads(body)["starts"]) == ["121.00", "181.00"]  # 5, 121, 181 are voice y
    status, body, _ = call(base + "/api/speakers/split", "POST", {"starts": starts})
    groups = json.loads(body)
    assert status == 200 and sorted(map(sorted, (groups["keep"], groups["move"]))) == [["1.00", "125.00", "61.00"], ["121.00", "181.00", "5.00"]]
    assert call(base + "/api/speakers/regroup", "POST", {"mode": "discussion", "n": 1})[0] == 400
    assert call(base + "/api/speakers/nope", "POST", {})[0] == 400


def test_local_brief_answers_are_capped(monkeypatch, tmp_path):
    """An explanation (brief=True) gets a length cap and a repetition penalty; other work doesn't."""
    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "c.toml"))
    httpd = HTTPServer(("127.0.0.1", 0), FakeLMStudio)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        config.set_value("local_llm_url", f"http://127.0.0.1:{httpd.server_address[1]}/v1")
        p = LocalProvider()
        schema = json_schema(AskAnswer)
        p.run("s", "p", schema, "")
        assert "max_tokens" not in FakeLMStudio.calls[-1]
        p.run("s", "p", schema, "", brief=True)
        assert FakeLMStudio.calls[-1]["max_tokens"] == 1200 and FakeLMStudio.calls[-1]["repeat_penalty"] > 1
    finally:
        httpd.shutdown()
