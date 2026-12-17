import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from importlib.resources import files

import pytest
from test_server_ask import call, lesson_dict

from afterclass import course, server
from afterclass.ai.base import Provider, Usage
from afterclass.steps import render, study
from afterclass.ui import AfterclassError


def make_lesson(folder, title, glossary=(), notes=None, text=None):
    (folder / "data").mkdir(parents=True)
    (folder / "index.html").write_text("<html>lesson</html>")
    les = lesson_dict()
    les["title"] = title
    if text:
        les["cards"][1]["segments"][0]["text"] = text
    les["ai"] = {"title": title, "summary": f"About {title}.", "glossary": list(glossary)}
    (folder / "data" / "lesson.json").write_text(json.dumps(les))
    if notes:
        (folder / "notes").mkdir()
        (folder / "notes" / "notes.json").write_text(json.dumps(notes))
    return folder


@pytest.fixture
def course_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "config.toml"))
    root = tmp_path / "SMF" / "AfterClass"
    make_lesson(root / "Module 10.afterclass", "Ten", [{"term": "Opaque Predicates", "definition": "known outcome", "card": 1}],
                text="Risk appetite and opaque predicates again.")
    make_lesson(root / "Module 2.afterclass", "Two", [{"term": "opaque predicate", "definition": "a branch", "card": 1},
                                                      {"term": "Virtual Machine (VM)", "definition": "bytecode", "card": 2}],
                notes={"stars": {"2": True}, "notes": {"1": "exam relevant!"}})
    (root / "not a lesson").mkdir()
    return root


def test_discovery_and_natural_order(course_dir):
    assert course.is_course(course_dir) and not course.is_course(course_dir / "Module 2.afterclass")
    assert [p.name for p in course.lessons_in(course_dir)] == ["Module 2.afterclass", "Module 10.afterclass"]
    assert course.Course(course_dir).title == "SMF"


def test_dictionary_merges_and_finds_mentions(course_dir):
    d = {e["term"]: e for e in course.Course(course_dir).dictionary()}
    op = d["opaque predicate"]  # one entry for both spellings, both definitions
    assert [x["lesson"] for x in op["defs"]] == [0, 1]
    assert {h["lesson"] for h in op["hits"]} == {0, 1}
    vm = d["Virtual Machine (VM)"]
    assert vm["hits"] and vm["hits"][0]["times"][0] == 120


def test_search_notes_and_payload(course_dir):
    c = course.Course(course_dir)
    hits = c.search("risk appetite")
    assert hits and hits[0]["lesson"] == 1
    assert any(h["kind"] == "note" for h in c.search("exam relevant"))
    notes = c.notes()
    assert [(n["lesson"], n["card"], n["star"], n["note"]) for n in notes] == [(0, 1, False, "exam relevant!"), (0, 2, True, "")]
    p = c.payload()
    assert [x["title"] for x in p["lessons"]] == ["Two", "Ten"] and p["passages"] and p["stop"]
    assert c.write_page() and course.PAGE_MARK in (course_dir / "index.html").read_text()
    assert not c.write_page()  # unchanged
    (course_dir / "index.html").write_text("<html>someone else's page</html>")
    assert not c.write_page()  # never overwritten


class Fake(Provider):
    name, label, default_model = "fake", "Fake", "m"

    def __init__(self, reply):
        self.reply, self.prompts, self.systems = reply, [], []

    def available(self):
        return True, ""

    def run(self, system, prompt, schema, model, web=False, brief=False):
        self.prompts.append(prompt)
        self.systems.append(system)
        return self.reply, Usage(10, 5, None, "m")


def test_study_cards_are_cached_with_times(course_dir):
    folder = course_dir / "Module 2.afterclass"
    fake = Fake({"cards": [{"question": f"Q{i}?", "answer": f"A{i}.", "card": i % 4, "kind": "definition"} for i in range(4)]
                 + [{"question": "Off?", "answer": "x", "card": 99, "kind": "weird"}]})
    cards, meta = study.run(folder, fake, "m")
    assert len(cards) == 5 and cards[1]["t"] == 60 and cards[4]["kind"] == "concept" and cards[4]["card"] in range(4)
    assert "[card 1 | 00:01:00]" in fake.prompts[0]
    assert study.load(folder)["input"] == study.digest(json.loads((folder / "data" / "lesson.json").read_text()))
    c = course.Course(course_dir)
    ids = [x["id"] for x in c.cards()]
    assert len(ids) == 5 and len(set(ids)) == 5 and c.payload()["lessons"][0]["study"] == 5
    with pytest.raises(AfterclassError):  # fewer than 3 usable cards
        study.run(folder, Fake({"cards": []}), "m")


def test_course_answer_maps_lessons_and_drops_bad_moments(course_dir):
    c = course.Course(course_dir)
    fake = Fake({"answer": "Lesson 2 explains it.", "main": {"lesson": 2, "time": 61}, "in_course": True,
                 "sources": [{"lesson": 1, "time": 121}, {"lesson": 7, "time": 1}, {"lesson": 1, "time": 99999}]})
    r = c.answer("what is an opaque predicate", fake, "m")
    assert r["main"]["lesson"] == 1 and r["main"]["t"] == 61 and r["main"]["text"]
    assert [(s["lesson"], s["t"]) for s in r["sources"]] == [(0, 121)]
    assert "[L1 |" in fake.prompts[0] and "L2: Ten" in fake.prompts[0]
    offline = c.answer("opaque predicate", None)
    assert offline["provider"] is None and offline["main"]


def test_clean_progress():
    assert course.clean_progress({"abcdef012345": {"box": 9, "due": 5, "n": -1}, "x": {"box": 1}, "0123456789ab": "no"}) == {
        "abcdef012345": {"box": 5, "due": 5.0, "n": 0}}
    with pytest.raises(ValueError):
        course.clean_progress([])


def test_course_server(course_dir):
    httpd = server.make_server(course_dir, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        status, body, _ = call(base + "/")
        assert status == 200 and b"afterclass-course" in body and b'"Two"' in body
        assert call(base + "/Module%202.afterclass/index.html")[0] == 404
        assert call(base + "/api/notes", "PUT", {})[0] == 404  # lesson routes don't apply to a course
        r = json.loads(call(base + "/api/course/ask", "POST", {"question": "virtual machines", "mode": "search"})[1])
        assert r["main"]["t"] in (120, 121) and r["provider"] is None
        folder = course_dir / "Module 2.afterclass"
        study.save(folder, json.loads((folder / "data" / "lesson.json").read_text()),
                   [{"q": "Q?", "a": "A.", "card": 1, "t": 60, "kind": "concept"}], {})
        cid = study.card_id(folder.name, "Q?")
        progress = {cid: {"box": 1, "due": 2, "n": 1}, "abcdef012345": {"box": 1, "due": 2, "n": 1}}
        assert call(base + "/api/course/progress", "PUT", progress)[0] == 200
        state = json.loads(call(base + "/api/state")[1])
        assert state["progress"] == {cid: {"box": 1, "due": 2.0, "n": 1}}  # unknown cards are dropped
        # kept in the lesson's notes/, where its own Study tab reads it
        assert study.load_progress(folder) == {cid: {"box": 1, "due": 2.0, "n": 1}}
        assert call(base + "/api/course/open", "POST", {"lesson": "../etc"})[0] == 400
        assert call(base + "/api/course/study", "POST", {"lesson": "nope"})[0] == 400
    finally:
        httpd.shutdown()


def test_course_of(course_dir, tmp_path):
    lesson = course_dir / "Module 10.afterclass"
    assert course.course_of(lesson) == (course_dir.resolve(), 1)
    alone = make_lesson(tmp_path / "single" / "lesson", "Alone")
    assert course.course_of(alone) is None  # a lesson alone in its folder is just a lesson
    assert course.course_of(course_dir) is None


def test_lesson_servers_belong_to_the_course(course_dir, monkeypatch):
    monkeypatch.setattr(server, "running_url", lambda folder, *a, **k: None)  # no other afterclass on this Mac
    httpd = server.make_server(course_dir, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    r = json.loads(call(base + "/api/course/open", "POST", {"lesson": "Module 2.afterclass", "t": 61})[1])
    assert r["url"].endswith("/index.html#t=00:01:01")
    again = json.loads(call(base + "/api/course/open", "POST", {"lesson": "Module 2.afterclass"})[1])
    assert again["url"] == r["url"].split("#")[0]  # the same server, reused
    lesson_base = r["url"].split("/index.html")[0]
    status, body, _ = call(lesson_base + "/api/state")
    assert status == 200 and "notes" in json.loads(body)
    app = httpd.RequestHandlerClass.app
    assert len(app.lesson_servers) == 1
    server.stop(httpd)
    assert app.lesson_servers == {}
    with pytest.raises(OSError):  # stopped with the course (URLError and timeouts are OSErrors)
        urllib.request.urlopen(lesson_base + "/index.html", timeout=1)


def test_lesson_study_tab(course_dir, monkeypatch):
    folder = course_dir / "Module 2.afterclass"
    httpd = server.make_server(folder, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    fake = Fake({"cards": [{"question": f"Q{i}?", "answer": f"A{i}.", "card": i, "kind": "definition"} for i in range(4)]})
    monkeypatch.setattr("afterclass.ai.registry.pick", lambda name: fake)
    try:
        r = json.loads(call(base + "/api/study")[1])
        assert r["cards"] == [] and r["quiz"] == [] and r["jobs"] == {}
        r = json.loads(call(base + "/api/study", "POST", {})[1])  # an offline model: no confirmation needed
        for _ in range(50):
            r = json.loads(call(base + "/api/study")[1])
            if r["jobs"].get("cards") and r["jobs"]["cards"]["state"] != "running":
                break
            threading.Event().wait(0.05)
        assert r["jobs"]["cards"]["state"] == "done" and len(r["cards"]) == 4 and not r["stale"]["cards"]
        assert b"Q1?" in (folder / "index.html").read_bytes()  # embedded: the Study tab works from file:// too
        cid = r["cards"][0]["id"]
        saved = json.loads(call(base + "/api/study/progress", "PUT", {cid: {"box": 2, "due": 5, "n": 2}, "abcdef012345": {}})[1])
        assert saved["progress"] == {cid: {"box": 2, "due": 5.0, "n": 2}}
        assert course.Course(course_dir).progress() == saved["progress"]  # the course sees the same progress
    finally:
        server.stop(httpd)


def test_online_study_asks_first(course_dir, monkeypatch):
    folder = course_dir / "Module 2.afterclass"
    fake = Fake({})
    fake.name = "claude"  # an online provider
    monkeypatch.setattr("afterclass.ai.registry.pick", lambda name: fake)
    httpd = server.make_server(folder, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r = json.loads(call(f"http://127.0.0.1:{httpd.server_address[1]}/api/study", "POST", {})[1])
        assert r["needs_confirm"] and not fake.prompts
    finally:
        server.stop(httpd)


def quiz_reply():
    good = [{"question": f"Which {i}?", "options": [f"right {i}", f"wrong a{i}", f"wrong b{i}", f"wrong c{i}"], "correct": 0,
             "explanation": "Because.", "card": i % 4} for i in range(4)]
    bad = [{"question": "Three options?", "options": ["a", "b", "c"], "correct": 0, "explanation": "", "card": 1},
           {"question": "Twice the same?", "options": ["a", "a", "b", "c"], "correct": 1, "explanation": "", "card": 1},
           {"question": "Out of range?", "options": ["a", "b", "c", "d"], "correct": 4, "explanation": "", "card": 1}]
    return {"questions": good + bad}


def test_quiz_questions(course_dir):
    folder = course_dir / "Module 2.afterclass"
    fake = Fake(quiz_reply())
    items, _ = study.run(folder, fake, "m", "quiz")
    assert len(items) == 4  # the invalid ones are dropped
    for i, x in enumerate(items):
        assert [x["options"][k] for k in x["answers"]] == [f"right {i}"] and x["format"] == "single"  # shuffled, still right
    assert "exactly ONE correct" in fake.prompts[0] and (folder / "data" / "quiz.json").exists()
    quiz = study.quiz_for(folder)
    assert quiz[1]["t"] == 60 and quiz[0]["why"] == "Because." and quiz[0]["format"] == "single"
    assert {x["id"] for x in quiz}.isdisjoint({study.card_id(folder.name, x["q"]) for x in quiz})  # own ids
    c = course.Course(course_dir)
    assert len(c.payload()["quiz"]) == 4 and c.payload()["lessons"][0]["quiz"] == 4
    # progress of questions is kept like the cards'
    assert study.save_progress(folder, {quiz[0]["id"]: {"box": 1, "due": 1, "n": 1}}) == {quiz[0]["id"]: {"box": 1, "due": 1.0, "n": 1}}
    assert study.load(folder) is None  # writing questions leaves the cards alone


def test_course_serves_lesson_videos_only(course_dir):
    folder = course_dir / "Module 2.afterclass"
    (folder / "media").mkdir()
    (folder / "media" / "v.mp4").write_bytes(bytes(range(256)) * 4)
    httpd = server.make_server(course_dir, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        status, body, headers = call(base + "/Module%202.afterclass/media/v.mp4", headers={"Range": "bytes=10-19"})
        assert status == 206 and body == bytes(range(10, 20))
        for bad in ("/Module%202.afterclass/data/lesson.json", "/Module%202.afterclass/index.html",
                    "/Module%202.afterclass/media/..", "/Module%202.afterclass/media/%2e%2e%2fdata%2flesson.json",
                    "/nope.afterclass/media/v.mp4", "/../Module%202.afterclass/media/v.mp4"):
            assert call(base + bad)[0] == 404, bad
    finally:
        server.stop(httpd)


def test_quiz_formats(course_dir):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    multi = [{"question": f"Which are true {i}?", "options": [f"yes {i}", f"also {i}", f"no {i}", f"nope {i}"], "correct": [0, 1],
              "explanation": "", "card": 1} for i in range(3)]
    multi.append({"question": "None right?", "options": ["a", "b", "c", "d"], "correct": [], "explanation": "", "card": 1})
    fake = Fake({"questions": multi})
    items, _ = study.run(folder, fake, "m", "quiz", "multi")
    assert len(items) == 3  # several-correct needs at least one correct answer
    assert all(sorted(x["options"][k].split()[0] for k in x["answers"]) == ["also", "yes"] for x in items)
    counts = [int(c) for c in re.findall(r"Q\d+: (\d)", fake.prompts[0])]
    assert sorted(counts) == sorted([1, 2, 3, 4] * 5)  # every number of correct answers equally often
    kprim = [{"question": f"Statements {i}", "options": [f"s{i}a", f"s{i}b", f"s{i}c", f"s{i}d"], "correct": [] if i == 0 else [3],
              "explanation": "", "card": 1} for i in range(3)]
    study.run(folder, Fake({"questions": kprim}), "m", "quiz", "kprim")
    quiz = study.quiz_for(folder)
    assert [x["format"] for x in quiz].count("single") == 4  # each format replaces only its own questions
    assert [x["format"] for x in quiz].count("multi") == 3
    k = [x for x in quiz if x["format"] == "kprim"]
    assert len(k) == 3 and k[0]["answers"] == [] and [x["options"][x["answers"][0]] for x in k[1:]] == ["s1d", "s2d"]
    with pytest.raises(AfterclassError):
        study.run(folder, Fake({"questions": kprim}), "m", "quiz", "nope")


def test_old_quiz_files_still_read(course_dir):
    folder = course_dir / "Module 2.afterclass"
    (folder / "data" / "quiz.json").write_text(json.dumps({"input": "x", "questions": [
        {"q": "Old?", "options": ["a", "b", "c", "d"], "correct": 2, "why": "", "t": 5}]}))
    assert study.quiz_for(folder)[0]["answers"] == [2] and study.quiz_for(folder)[0]["format"] == "single"


def _long_lesson():
    seg = lambda t, text: {"start": t, "end": t + 5, "text": text}
    return {"cards": [
        {"id": 0, "kind": "slide", "start": 0, "text": "Agenda", "segments": [seg(5, "Welcome to the lecture today.")]},
        {"id": 1, "kind": "slide", "start": 60, "text": "Three lines of defense\nAudit\nRisk",
         "segments": [seg(65, "Let me show the next slide."), seg(200, "We start with the organisation."),
                      seg(420, "Internal audit is the third line and gives independent assurance to the board.")]},
        {"id": 2, "kind": "slide", "start": 600, "text": "Governance",
         "segments": [seg(610, "Governance sets the target state for every decision.")]},
        {"id": 3, "kind": "slide", "start": 900, "text": "ISO 37000 governance of organizations", "segments": [seg(905, "Next one.")]},
    ]}


def test_items_land_where_they_are_said():
    lesson = _long_lesson()
    # said 6 minutes into a long slide: that moment, not the slide's start
    assert study._locate(lesson, 1, "the third line and gives independent assurance", "Which line is internal audit?") == (1, 418)
    # the model named a neighbouring card: the card where it is said
    assert study._locate(lesson, 1, "sets the target state", "What does governance set?") == (2, 608)
    # only on a slide, nothing said about it: when the slide comes up
    assert study._locate(lesson, 2, "ISO 37000 governance of organizations", "Which ISO standard?") == (3, 900)
    # nothing matches: the named card
    assert study._locate(lesson, 2, "", "Completely unrelated words") == (2, 600)


def test_prompts_put_the_slides_first(course_dir):
    fake = Fake(quiz_reply())
    study.run(course_dir / "Module 2.afterclass", fake, "m", "quiz")
    assert "The SLIDES are the main source" in fake.systems[0] and "quote" in fake.systems[0]
    x = json.loads((course_dir / "Module 2.afterclass" / "data" / "quiz.json").read_text())["questions"][0]
    assert x["src"] == "slide"


def test_course_serves_slide_images(course_dir):
    folder = course_dir / "Module 2.afterclass"
    for d in ("slides", "deck", "data"):
        (folder / d).mkdir(exist_ok=True)
    (folder / "slides" / "001.jpg").write_bytes(b"jpg")
    (folder / "deck" / "002.png").write_bytes(b"png")
    (folder / "slides" / "notes.txt").write_text("x")
    httpd = server.make_server(course_dir, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}/Module%202.afterclass"
    try:
        assert call(base + "/slides/001.jpg")[1] == b"jpg" and call(base + "/deck/002.png")[1] == b"png"
        for bad in ("/slides/notes.txt", "/slides/..", "/data/lesson.json", "/notes/x.jpg"):
            assert call(base + bad)[0] == 404, bad
    finally:
        server.stop(httpd)


def test_progress_from_two_pages_is_merged(course_dir):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    a, b = [x["id"] for x in study.quiz_for(folder)][:2]
    study.save_progress(folder, {a: {"box": 3, "due": 5, "n": 4}})  # the lesson page
    # the course page, opened before that, saves its older copy of a and new work on b: both survive
    saved = study.save_progress(folder, {a: {"box": 1, "due": 1, "n": 1}, b: {"box": 1, "due": 2, "n": 1}})
    assert saved[a]["n"] == 4 and saved[b]["n"] == 1
    # a tie: the newer one wins; a reset forgets on purpose
    assert study.save_progress(folder, {a: {"box": 0, "due": 9, "n": 4}})[a]["box"] == 0
    assert study.save_progress(folder, {}, forget=[a]) == {b: saved[b]}
    assert study.progress_body({"progress": {b: saved[b]}, "forget": [a]}) == ({b: saved[b]}, [a])
    assert study.progress_body({b: saved[b]}) == ({b: saved[b]}, [])  # pages built before: just the map


def test_removed_items_are_kept_and_can_come_back(course_dir):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    a = study.quiz_for(folder)[0]["id"]
    assert course.clean_progress({a: {"box": 1, "due": 2, "n": 1, "gone": "yes"}})[a] == {"box": 1, "due": 2.0, "n": 1}
    study.save_progress(folder, {a: {"box": 2, "due": 5, "n": 2}})
    # removed on one page (one more review, so it wins), the other page's older copy doesn't bring it back
    assert study.save_progress(folder, {a: {"box": 2, "due": 5, "n": 3, "gone": True}})[a]["gone"] is True
    assert study.save_progress(folder, {a: {"box": 2, "due": 5, "n": 2}})[a]["gone"] is True
    # brought back: again one more
    assert "gone" not in study.save_progress(folder, {a: {"box": 2, "due": 5, "n": 4}})[a]


def test_course_progress_merges_and_forgets(course_dir):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    a = study.quiz_for(folder)[0]["id"]
    study.save_progress(folder, {a: {"box": 2, "due": 5, "n": 3}})
    c = course.Course(course_dir)
    assert c.save_progress({a: {"box": 0, "due": 0, "n": 1}})[a]["n"] == 3
    assert c.save_progress({}, forget=[a]) == {} and study.load_progress(folder) == {}


class Named(Fake):
    def __init__(self, name, default="def"):
        super().__init__({})
        self.name, self.default_model = name, default


def test_model_settings_only_reach_their_provider(monkeypatch):
    from afterclass.ai import registry

    made = {n: Named(n) for n in ("claude-code", "claude", "local")}
    made["local"].pick_model = lambda m: "loaded:" + m
    monkeypatch.setattr(registry, "pick", lambda name: made[name if name in made else "local"])
    cfg = {"study_provider": "claude-code", "study_model": "sonnet", "quiz_model": "opus", "ai_provider": "auto", "ai_model": ""}
    assert study.choose(cfg, "quiz")[1] == "opus" and study.choose(cfg, "cards")[1] == "sonnet"
    assert study.choose(cfg, "quiz", "claude")[1] == "def"  # --ai claude: no Claude Code alias for the API
    assert study.choose(cfg, "quiz", "claude", "claude-x")[1] == "claude-x"  # --ai-model is used as given
    assert study.choose({**cfg, "study_provider": "local"}, "quiz")[1] == "loaded:def"  # never "opus" for LM Studio
    assert study.choose({**cfg, "study_provider": "claude", "quiz_model": "claude-opus-5-5"}, "quiz")[1] == "claude-opus-5-5"
    assert study.choose({**cfg, "study_provider": ""}, "quiz")[0].name == "local"  # "": the general AI setting


def test_rewriting_keeps_the_previous_set(course_dir):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    first = (folder / "data" / "quiz.json").read_text()
    assert not (folder / "data" / "quiz.prev.json").exists()
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    assert (folder / "data" / "quiz.prev.json").read_text() == first


node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def _scripts(html):
    """The page's own scripts as one program (data scripts have a type), so a name declared twice fails too."""
    return "\n;\n".join(re.findall(r"<script>(.*?)</script>", html, re.S))


@node
def test_pages_parse(course_dir, tmp_path):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    pages = {"course": course.Course(course_dir).page(),
             "lesson": render.page_html((folder / "data" / "lesson.json").read_text(), "Two", folder)}
    for name, html in pages.items():
        assert "/*STUDY_JS*/" not in html and "const Study" in html
        js = tmp_path / f"{name}.js"
        js.write_text(_scripts(html))
        r = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, check=False)
        assert r.returncode == 0, f"{name}: {r.stderr}"


@node
def test_shared_study_logic(tmp_path):
    test = tmp_path / "t.js"
    test.write_text(f"""const S = require({json.dumps(str(files("afterclass").joinpath("web/study.js")))});
const assert = require("assert");
const items = [{{id: "a"}}, {{id: "b"}}, {{id: "c"}}];
const progress = {{b: {{box: 1, due: 0, n: 1}}}}, round = [];
assert.deepStrictEqual(S.queue(items, progress, 10).map(c => c.id), ["b", "a", "c"]);  // due first, then new
S.grade(progress, round, items[0], true, 0);
assert.deepStrictEqual(progress.a, {{box: 1, due: 86400000 - 3600000, n: 1, w: 0, r: 1, s: 1, f: 1, f2: 1, last: 0}});
S.grade(progress, round, items[1], false, 0);
assert.strictEqual(progress.b.box, 0); assert.strictEqual(round[0].id, "b");  // missed: again in this round
assert.deepStrictEqual(S.counts(items, progress, 1), {{due: 1, fresh: 1, known: 0, all: 3}});
assert.deepStrictEqual(S.merge({{a: {{n: 3, box: 3}}}}, {{a: {{n: 1, box: 0}}, b: {{n: 1}}}}), {{a: {{n: 3, box: 3}}, b: {{n: 1}}}});
const q = (format, answers) => ({{format, answers, options: ["w", "x", "y", "z"], q: "Q?"}});
let a = S.blank();  // one correct: a click answers
assert.strictEqual(S.pick(q("single", [2]), a, 2), true); assert.ok(S.right(q("single", [2]), a));
a = S.blank();  // one or more: pick, then check; all of them or it is wrong
S.pick(q("multi", [0, 3]), a, 0); assert.ok(S.ready(q("multi", [0, 3]), a)); assert.ok(!S.right(q("multi", [0, 3]), a));
S.pick(q("multi", [0, 3]), a, 3); assert.ok(S.right(q("multi", [0, 3]), a));
a = S.blank();  // true/false: every statement must be marked
const k = q("kprim", [1]);
[false, true, false].forEach((v, i) => S.setTF(a, i, v)); assert.ok(!S.ready(k, a));
S.setTF(a, 3, false); assert.ok(S.ready(k, a) && S.right(k, a));
a.checked = true; assert.ok(S.html(k, a).includes("✔ Right"));
assert.strictEqual(S.solution(q("multi", [1])), "A) w\\nB) x ✔\\nC) y\\nD) z");
assert.strictEqual(S.anki({{q: "Q", a: "A\\tB"}}), "Q\\tA B");
assert.ok(!S.plainKey({{target: {{closest: () => ({{}})}}}}) && S.plainKey({{target: null}}));
// history: worked out from older progress where it is certain
assert.deepStrictEqual([S.hist({{box: 1, n: 1}}).f, S.hist({{box: 0, n: 1}}).w, S.hist({{box: 1, n: 2}}).f2, S.hist({{box: 0, n: 2}}).f2], [1, 1, 1, 0]);
assert.strictEqual(S.hist({{box: 5, n: 9}}).f, undefined);
// missed twice: back after 2 items, and shorter breaks until right twice in a row
const r2 = ["x", "y", "z"].map(id => ({{id}})), pr = {{}}, it = {{id: "m"}};
S.grade(pr, r2, it, false, 0); S.grade(pr, r2, it, false, 0);
assert.strictEqual(pr.m.w, 2); assert.strictEqual(r2.indexOf(it), 2);
S.grade(pr, [], it, true, 0); assert.strictEqual(pr.m.due, 86400000 - 3600000);
S.grade(pr, [], it, true, 0); assert.strictEqual(pr.m.due, 3 * 86400000 - 3600000);
// choosing a round
const P = {{a: {{box: 1, n: 1, due: 0}}, b: {{box: 0, n: 1, due: 0}}, c: {{box: 1, n: 2, due: 0, w: 2, r: 1}}}};
const its = ["a", "b", "c", "d"].map((id, i) => ({{id, t: i, lesson: 0, format: i ? "single" : "order", options: ["1", "2", "3"]}}));
assert.deepStrictEqual(S.select(its, P, {{which: "wrong", minWrong: 2}}).map(c => c.id), ["c"]);
assert.deepStrictEqual(S.select(its, P, {{which: "first"}}).map(c => c.id), ["a"]);
assert.deepStrictEqual(S.select(its, P, {{which: "new"}}).map(c => c.id), ["d"]);
assert.deepStrictEqual(S.select(its, P, {{which: "all", formats: ["order"]}}).map(c => c.id), ["a"]);
assert.deepStrictEqual(S.select(its, P, {{}}).map(c => c.id), ["c", "b", "a", "d"]);  // weakest first, then new
assert.strictEqual(S.select(its, P, {{which: "all", size: 2}}).length, 2);
assert.deepStrictEqual(S.stats(its, P, 1), {{all: 4, fresh: 1, answered: 3, due: 3, known: 0, first: 1, wrong1: 1, wrong2: 1, open: 1}});
// ordering questions: shown shuffled, placed by clicks, exact order is right
const o = S.shuffled({{format: "order", q: "Q", options: ["s1", "s2", "s3", "s4"], answers: [0, 1, 2, 3]}});
assert.notDeepStrictEqual(o.options, ["s1", "s2", "s3", "s4"]);
let oa = S.blank();
[...o.answers].reverse().forEach(k => S.pick(o, oa, k)); assert.ok(S.ready(o, oa) && !S.right(o, oa));
S.unplace(oa, 0); assert.ok(!S.ready(o, oa));
oa = S.blank(); o.answers.forEach(k => S.pick(o, oa, k)); assert.ok(S.right(o, oa));
oa.checked = true; assert.ok(S.html(o, oa).includes("✔ Right"));
assert.strictEqual(S.solution(o), "1. s1\\n2. s2\\n3. s3\\n4. s4");
console.log("ok");
""")
    r = subprocess.run(["node", str(test)], capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr


def test_explain_a_wrong_answer_and_a_follow_up(course_dir, monkeypatch):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    q = study.quiz_for(folder)[0]
    right = q["options"][q["answers"][0]]
    wrong = next(o for o in q["options"] if o != right)
    fake = Fake({"answer": "C (MISTAKE): you picked a wrong one.", "main_time": 61, "sources": [121, 99999, 3333], "in_lesson": True})
    monkeypatch.setattr("afterclass.ai.registry.pick", lambda name: fake)
    httpd = server.make_server(folder, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        body = {"kind": "quiz", "id": q["id"], "given": {"chosen": [wrong]}}
        r = json.loads(call(base + "/api/study/explain", "POST", body)[1])
        assert r["answer"] == "C: you picked a wrong one." and r["main_time"] == 61  # the prompt's marker isn't shown
        assert [s["t"] for s in r["sources"]] == [121]  # only moments of passages the model was shown
        prompt = fake.prompts[-1]
        assert "Passages:" in prompt and f"{wrong} -> incorrect; student chose it (MISTAKE)" in prompt
        assert f"{right} -> CORRECT; student did not choose it (MISTAKE)" in prompt
        assert prompt.rstrip().endswith("Student: Why is my answer wrong?")
        # a follow-up: the conversation goes along
        call(base + "/api/study/explain", "POST", {**body, "message": "And why is B right?",
                                                   "chat": [{"role": "student", "text": "Why is my answer wrong?"},
                                                            {"role": "tutor", "text": "You picked a wrong one."},
                                                            {"role": "system", "text": "ignored"}]})
        assert "Tutor: You picked a wrong one." in fake.prompts[-1] and "ignored" not in fake.prompts[-1]
        assert fake.prompts[-1].rstrip().endswith("Student: And why is B right?")
        status, _, _ = call(base + "/api/study/explain", "POST", {"kind": "quiz", "id": "abcdef012345"})
        assert status == 400  # not a question of this lesson
        fake.name = "claude"  # online: asks first, per the settings
        from afterclass import config
        config.set_value("allow_online", "ask")
        assert json.loads(call(base + "/api/study/explain", "POST", body)[1])["needs_confirm"]
    finally:
        server.stop(httpd)


def test_explain_from_the_course(course_dir, monkeypatch):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake({"cards": [{"question": f"Q{i}?", "answer": f"A{i}.", "card": i, "kind": "definition"} for i in range(4)]}), "m")
    card = study.cards_for(folder)[0]
    fake = Fake({"answer": "It means…", "main_time": -1, "sources": [], "in_lesson": False})
    monkeypatch.setattr("afterclass.ai.registry.pick", lambda name: fake)
    httpd = server.make_server(course_dir, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r = json.loads(call(f"http://127.0.0.1:{httpd.server_address[1]}/api/course/explain", "POST",
                            {"lesson": folder.name, "kind": "cards", "id": card["id"], "given": {"thought": "no idea"}})[1])
        assert r["answer"] == "It means…" and r["main_time"] is None and r["in_lesson"] is False
        assert f"Question: {card['q']}" in fake.prompts[-1] and "What the student thought: no idea" in fake.prompts[-1]
    finally:
        server.stop(httpd)


def test_order_questions_and_more_on_a_topic(course_dir):
    folder = course_dir / "Module 2.afterclass"
    study.run(folder, Fake(quiz_reply()), "m", "quiz")
    order = [{"question": "Put the stages in order", "steps": ["Plan", "Collect", "Process", "Analyse"], "explanation": "Loop.", "card": 1},
             {"question": "Too short", "steps": ["a", "b"], "explanation": "", "card": 1},
             {"question": "Twice", "steps": ["a", "a", "b"], "explanation": "", "card": 1}]
    (course_dir / ".afterclass-course").mkdir()
    (course_dir / ".afterclass-course" / "context.md").write_text("ACME is a defence supplier.")
    fake = Fake({"questions": order})
    items, _ = study.run(folder, fake, "m", "quiz", "order", topic="the lifecycle, ACME examples", n=5)
    assert len(items) == 1 and items[0]["options"] == ["Plan", "Collect", "Process", "Analyse"]  # kept in order, not shuffled
    assert items[0]["answers"] == [0, 1, 2, 3] and items[0]["topic"] == "the lifecycle, ACME examples" and items[0]["added"]
    assert "FOCUS: write every item about this topic only: the lifecycle" in fake.prompts[0]
    assert "ACME is a defence supplier." in fake.prompts[0] and "5" in fake.prompts[0]
    quiz = study.quiz_for(folder)
    assert [x["format"] for x in quiz].count("single") == 4 and quiz[-1]["topic"]  # added, nothing replaced
    # the same question again is kept once
    study.run(folder, Fake({"questions": order[:1]}), "m", "quiz", "order", topic="again")
    assert [x["format"] for x in study.quiz_for(folder)].count("order") == 1
    # without a topic there is no case background in the prompt
    fake = Fake(quiz_reply())
    study.run(folder, fake, "m", "quiz")
    assert "ACME" not in fake.prompts[0]
    # rewriting the order format keeps the one added on a topic
    new = [{"question": f"Other order {i}", "steps": [f"x{i}", f"y{i}", f"z{i}"], "explanation": "", "card": 1} for i in range(4)]
    study.run(folder, Fake({"questions": new}), "m", "quiz", "order")
    assert sorted(x["q"] for x in study.quiz_for(folder) if x["format"] == "order") == [f"Other order {i}" for i in range(4)] + ["Put the stages in order"]


def test_progress_history_fields(course_dir):
    a = "0123456789ab"
    out = study.clean_progress({a: {"box": 1, "due": 5, "n": 3, "w": 2, "r": 1, "f": 0, "f2": 7, "s": 1, "last": 9, "x": 1},
                                "b": {"box": 1, "due": 1, "n": 1}})
    assert out == {a: {"box": 1, "due": 5.0, "n": 3, "w": 2, "r": 1, "f": 0, "f2": 1, "s": 1, "last": 9.0}}
    assert study.clean_progress({a: {"box": 0, "due": 0, "n": 1, "w": True}})[a] == {"box": 0, "due": 0.0, "n": 1}


def test_course_more_questions_job(course_dir, monkeypatch):
    fake = Fake({"questions": [{"question": "Order these", "steps": ["one", "two", "three"], "explanation": "", "card": 1}]})
    monkeypatch.setattr("afterclass.ai.registry.pick", lambda name: fake)
    httpd = server.make_server(course_dir, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        r = json.loads(call(base + "/api/course/study", "POST", {"lesson": "Module 2.afterclass", "kind": "quiz", "format": "order",
                                                                 "topic": "steps", "n": 3})[1])
        assert "Module 2.afterclass:quiz:order:more" in r["jobs"]
        for _ in range(100):
            jobs = json.loads(call(base + "/api/course/jobs")[1])["jobs"]
            j = jobs["Module 2.afterclass:quiz:order:more"]
            if j["state"] != "running":
                break
            threading.Event().wait(0.05)
        assert j["state"] == "done" and j["topic"] == "steps" and j["format"] == "order"
        assert [x["format"] for x in study.quiz_for(course_dir / "Module 2.afterclass")] == ["order"]
    finally:
        server.stop(httpd)
