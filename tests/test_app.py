import plistlib
import subprocess
import sys

import pytest

from afterclass import gui, macapp


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    """app.json (recent lessons) goes to tmp, not the real config folder."""
    monkeypatch.setenv("AFTERCLASS_CONFIG", str(tmp_path / "config" / "config.toml"))


def form(**kw):
    return {"video": "/x/SPCS lesson 1.mp4", "out_dir": "/x/out", "language": "en", "ai": "auto", "speakers": True, **kw}


def test_form_becomes_the_normal_command_line():
    args, out = gui.build_args(form())
    assert str(out) == "/x/out/SPCS lesson 1.afterclass"  # lesson name defaults to the video's file name; a document of the app
    assert args == ["/x/SPCS lesson 1.mp4", "/x/out/SPCS lesson 1.afterclass", "-l", "en", "--ai"]

    args, out = gui.build_args(form(name="Lesson: 2/Obfuscation", deck="/x/s.pdf", ai="off", speakers=False))
    assert str(out) == "/x/out/Lesson- 2-Obfuscation.afterclass"  # safe folder name
    assert args[2:] == ["--deck", "/x/s.pdf", "--title", "Lesson: 2/Obfuscation", "-l", "en", "--no-speakers"]

    assert gui.build_args(form(ai="claude"))[0][-2:] == ["--ai", "claude"]  # no cost confirmation: asks/skips
    assert gui.build_args(form(ai="claude", accept_cost=True))[0][-3:] == ["--ai", "claude", "-y"]
    assert gui.build_args(form(ai="claude-code"))[0][-2:] == ["--ai", "claude-code"]
    assert gui.build_args(form(speakers="lecture"))[0][-2:] == ["--speakers", "lecture"]
    assert gui.build_args(form(speakers="discussion", num_speakers="4"))[0][-4:] == ["--speakers", "discussion", "--num-speakers", "4"]
    assert gui.build_args(form(speakers="discussion", num_speakers=""))[0][-2:] == ["--speakers", "discussion"]
    with pytest.raises(ValueError):
        gui.build_args(form(speakers="discussion", num_speakers="1"))


def test_app_bundle(tmp_path):
    app = macapp.build(tmp_path / "afterclass.app", command=["/usr/local/bin/afterclass"])
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == "afterclass" and info["CFBundleIconFile"] == "afterclass"
    exe = app / "Contents/MacOS/afterclass"
    text = exe.read_text()
    assert exe.stat().st_mode & 0o111 and '/opt/homebrew/bin' in text and text.rstrip().endswith('exec "/usr/local/bin/afterclass" app')
    assert (app / "Contents/Resources/afterclass.icns").stat().st_size > 1000


@pytest.mark.skipif(sys.platform != "darwin", reason="codesign is macOS only")
def test_app_handles_lesson_links(tmp_path):
    app = macapp.build(tmp_path / "afterclass.app", command=["/usr/local/bin/afterclass"])
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleURLTypes"][0]["CFBundleURLSchemes"] == ["afterclass", "lecap"]
    assert info["CFBundleName"] == info["CFBundleDisplayName"] == "AfterClass"  # the command stays afterclass
    assert not (app / macapp.OLD_HELPER).exists()
    assert subprocess.run(["codesign", "--verify", str(app)]).returncode == 0


@pytest.mark.skipif(not macapp.can_compile(), reason="the native launcher needs macOS and clang")
def test_native_launcher_runs_afterclass_in_this_python(tmp_path):
    exe = macapp.compile_launcher(tmp_path / "afterclass", sys.executable, arg="--help")
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.startswith("usage: afterclass")
    app = macapp.build(tmp_path / "afterclass.app", python=sys.executable)
    assert (app / "Contents/MacOS/afterclass").read_bytes()[:4] == bytes.fromhex("cffaedfe")  # Mach-O, not a script
    assert subprocess.run(["codesign", "--verify", str(app)]).returncode == 0


class FakeWindow:
    def __init__(self, title, url=None, **kw):
        self.title, self.url, self.kw, self.shown, self.destroyed = title, url, kw, 0, False

        class Events:
            def __init__(self):
                self.closed, self.loaded, self.shown = Hook(), Hook(), Hook()

        self.events = Events()

    def show(self):
        self.shown += 1

    def evaluate_js(self, code):
        self.js = [*getattr(self, "js", []), code]

    def destroy(self):
        self.destroyed = True


class Hook(list):
    def __iadd__(self, fn):
        self.append(fn)
        return self

    def fire(self):
        for fn in self:
            fn()


class FakeWebview:
    def __init__(self):
        self.windows = []

    def create_window(self, title, url=None, **kw):
        self.windows.append(FakeWindow(title, url, **kw))
        return self.windows[-1]


def lesson(tmp_path, name="L1"):
    folder = tmp_path / name
    (folder / "data").mkdir(parents=True)
    (folder / "index.html").write_text("<html></html>")
    (folder / "data/lesson.json").write_text('{"title": "Lesson one"}')
    return folder


def test_a_lesson_opens_once_in_its_own_window_with_a_server(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    web = FakeWebview()
    windows = gui.Windows(gui.Api(), webview=web)
    folder = lesson(tmp_path)
    first = windows.show(folder)
    assert first.title == "Lesson one" and first.url.startswith("http://127.0.0.1:") and first.url.endswith("/index.html")
    assert windows.show(folder) is first and first.shown == 1 and len(web.windows) == 1  # the same window again
    httpd = windows.pages[folder.resolve()][1]
    first.events.closed.fire()
    assert not windows.pages and httpd.socket.fileno() == -1  # its server stopped


def test_started_by_a_link_the_app_quits_with_the_lesson_window(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    web = FakeWebview()
    windows = gui.Windows(gui.Api(), webview=web)
    main = windows.new_lesson()
    assert main.kw["hidden"] is True
    page = windows.show(lesson(tmp_path))
    page.events.closed.fire()
    assert main.destroyed  # the hidden new-lesson window doesn't keep the app running unseen


def test_settings_window_and_bad_lesson_links(tmp_path, monkeypatch):
    notes = []
    monkeypatch.setattr(gui.ui, "notify", lambda title, msg, sound=None: notes.append(msg))
    web = FakeWebview()
    windows = gui.Windows(gui.Api(), webview=web)
    assert windows.show(None).url.endswith("/") and web.windows[0].title == "AfterClass · settings"
    windows.open_url(f"afterclass://open?folder={tmp_path}")  # not a lesson folder
    windows.open_url("https://example.com")
    assert len(notes) == 2 and len(web.windows) == 1
    web.windows[0].events.closed.fire()


def test_media_choice_is_passed_on():
    assert gui.build_args(form(media="move"))[0][-1] == "--move"
    assert gui.build_args(form(media="link"))[0][-1] == "--link"


def test_rerun_finds_files_that_were_moved_into_the_lesson(tmp_path):
    from pathlib import Path

    from afterclass import cli

    out = tmp_path / "lesson"
    (out / "media").mkdir(parents=True)
    (out / "media" / "talk.mp4").write_bytes(b"x")
    assert cli.reuse_moved(Path("/gone/talk.mp4"), out) == out / "media" / "talk.mp4"
    assert cli.reuse_moved(Path("/gone/other.mp4"), out) == Path("/gone/other.mp4")  # unknown: left for the error
    assert cli.reuse_moved(None, out) is None


def test_recording_and_slides_have_their_own_mode():
    args = gui.build_args(form(media="move", deck="/x/s.pdf", deck_media="copy"))[0]
    assert "--move" in args and args[-2:] == ["--deck-mode", "copy"]
    assert "--deck-mode" not in gui.build_args(form(deck_media="move"))[0]  # no slides: nothing to place


def test_notification_script(monkeypatch):
    import sys

    from afterclass import ui

    calls = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ui.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    ui.notify("afterclass: lesson ready", 'SPCS "Lesson 1" is ready')
    assert calls[0][:2] == ["osascript", "-e"]
    assert calls[0][2] == 'display notification "SPCS \\"Lesson 1\\" is ready" with title "afterclass: lesson ready" sound name "Glass"'


def test_model_suggestions_fit_the_memory():
    from afterclass import setup_ai

    big = [n for n, _, _ in setup_ai.choices(32, "lmstudio")]
    assert big[0] == "google/gemma-4-26b-a4b-qat" and "qwen/qwen3.6-35b-a3b" in big
    assert [n for n, _, _ in setup_ai.choices(16, "lmstudio")][0] == "google/gemma-4-12b-qat"
    assert [n for n, _, _ in setup_ai.choices(8, "lmstudio")] == ["google/gemma-4-e4b-qat"]
    assert all(n for n, _, _ in setup_ai.choices(32, "ollama"))  # models without an Ollama tag are skipped
    assert setup_ai.recommend(32, "ollama")[0] == "gemma4:26b"


def test_recommendation_uses_this_mac():
    from afterclass import setup_ai

    m2pro = {"chip": "Apple M2 Pro", "ram_gb": 32, "free_gb": 36, "bandwidth": 200}
    offer = setup_ai.choices(32, "lmstudio", m2pro)
    assert "words/s on your M2 Pro" in offer[0][2]
    assert setup_ai.words_per_second(3.8, 200) > setup_ai.words_per_second(30.7, 200) * 5  # MoE is much faster
    assert setup_ai.recommend(32, "lmstudio", m2pro)[0] == "google/gemma-4-26b-a4b-qat"
    tight = {**m2pro, "free_gb": 12}  # not enough disk for the big ones: recommend one that fits
    assert setup_ai.recommend(32, "lmstudio", tight)[0] == "google/gemma-4-12b-qat"
    assert "⚠ only 12 GB free disk" in setup_ai.choices(32, "lmstudio", tight)[0][2]


def test_opened_lessons_are_remembered_most_recent_first(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    windows = gui.Windows(gui.Api(), webview=FakeWebview())
    a, b = lesson(tmp_path, "A"), lesson(tmp_path, "B")
    for folder in (a, b, a):
        windows.show(folder).events.closed.fire()
    assert [r["path"] for r in gui.recent_lessons()] == [str(a.resolve()), str(b.resolve())]
    (b / "index.html").unlink()  # gone: no longer listed
    assert [r["title"] for r in gui.Api().recent()] == ["Lesson one"]


def test_recent_output_folders(tmp_path):
    dirs = [tmp_path / n for n in ("Physics", "Maths", "Art", "Music", "Latin", "Chemistry")]
    for d in dirs:
        d.mkdir()
    gui._save_state(out_dir=str(dirs[0]))  # the single folder remembered before: still offered
    parent = tmp_path.name  # every chip shows the parent folder too (output folders are often all "AfterClass")
    assert [d["label"] for d in gui.recent_out_dirs()] == [f"{parent}/Physics"]
    for d in dirs[1:] + [dirs[2]]:
        gui.remember_out_dir(d)
    assert [d["label"] for d in gui.recent_out_dirs()] == [f"{parent}/{n}" for n in ("Art", "Chemistry", "Latin", "Music", "Maths")]  # 5, most recent first
    assert gui.Api().defaults()["out_dir"] == str(dirs[2])
    dirs[5].rmdir()  # gone: no longer offered
    assert f"{parent}/Chemistry" not in [d["label"] for d in gui.recent_out_dirs()]
    twin = tmp_path / "2026" / "Art"
    twin.mkdir(parents=True)
    gui.remember_out_dir(twin)
    assert [d["label"] for d in gui.recent_out_dirs()][:2] == ["2026/Art", f"{tmp_path.name}/Art"]  # same name: with parent
    assert str(twin) not in [d["path"] for d in gui.Api().forget_out_dir(str(twin))]


def test_startup_opens_the_most_recent_lesson_else_the_new_lesson_window(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    monkeypatch.setattr(gui.time, "sleep", lambda s: None)
    windows = gui.Windows(gui.Api(), webview=FakeWebview())
    windows.new_lesson()
    windows.startup()
    assert windows.main_shown and not windows.pages
    gui.remember_lesson(lesson(tmp_path).resolve())
    windows = gui.Windows(gui.Api(), webview=FakeWebview())
    windows.new_lesson()
    windows.startup()
    assert not windows.main_shown and list(windows.pages) == [(tmp_path / "L1").resolve()]



def test_startup_opens_what_was_opened_last_a_course_or_a_lesson(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    monkeypatch.setattr(gui.time, "sleep", lambda s: None)
    smf, isto = tmp_path / "SMF", tmp_path / "ISTO"
    for course in (smf, isto):
        lesson(course, "Lesson 1"), lesson(course, "Lesson 2")
    alone = lesson(tmp_path / "other").resolve()

    def started():
        windows = gui.Windows(gui.Api(), webview=FakeWebview())
        windows.new_lesson()
        windows.startup()
        return list(windows.pages)

    gui.remember_lesson((isto / "Lesson 2").resolve())  # a lesson of ISTO, then SMF from Recent Courses
    gui.remember_course(smf.resolve())
    assert started() == [smf.resolve()]
    gui.remember_lesson(alone)  # a lesson on its own after that
    assert started() == [alone]
    gui.remember_course(isto.resolve())
    assert started() == [isto.resolve()]
    gui.remember_course(smf.resolve())
    import shutil
    shutil.rmtree(smf)  # gone: the most recent lesson that's still there
    assert started() == [alone]

class FakeLocal:
    """LM Studio that starts (and loads a model) when asked: detect / lms / subprocess.run stand-ins."""

    def __init__(self, monkeypatch, models=("gemma",), jit=True):
        from afterclass import setup_ai

        self.running, self.loaded, self.calls = False, [], []
        self.models, self.jit = list(models), jit
        monkeypatch.setattr(setup_ai, "lms_bin", lambda: "/bin/lms")
        monkeypatch.setattr(setup_ai.shutil, "which", lambda name: None)
        monkeypatch.setattr(setup_ai, "detect", self.detect)
        monkeypatch.setattr(setup_ai, "installed_models", lambda app: [(m, 5) for m in self.models])
        monkeypatch.setattr(setup_ai.subprocess, "run", self.run)
        monkeypatch.setattr(setup_ai.time, "sleep", lambda s: None)

    def detect(self, url="auto"):
        shown = self.models if self.jit else self.loaded
        return [{"name": "LM Studio", "url": "http://localhost:1234", "kind": "openai", "models": shown}] if self.running else []

    def run(self, cmd, **kw):
        self.calls.append(cmd[1:])
        if cmd[1:3] == ["server", "start"]:
            self.running = True
        if cmd[1:3] == ["server", "stop"]:
            self.running = False
        if cmd[1] == "load":
            self.loaded.append(cmd[2])


def test_start_and_stop_the_local_server(monkeypatch):
    from afterclass import setup_ai

    lms = FakeLocal(monkeypatch)
    assert setup_ai.apps_brief()[0] == {"app": "lmstudio", "name": "LM Studio", "installed": True, "running": False}
    r = setup_ai.start_server()
    assert r["ok"] and r["app"] == "lmstudio" and lms.calls == [["server", "start"]]
    assert setup_ai.start_server()["ok"] and len(lms.calls) == 1  # already running: nothing started again
    assert setup_ai.stop_server("lmstudio")["ok"] and not lms.running
    with pytest.raises(ValueError):
        setup_ai.stop_server("nope")


def test_start_loads_a_model_when_lm_studio_has_none_ready(monkeypatch):
    from afterclass import setup_ai

    lms = FakeLocal(monkeypatch, jit=False)
    assert setup_ai.start_server()["ok"] and lms.loaded == ["gemma"]
    lms = FakeLocal(monkeypatch, models=())
    r = setup_ai.start_server()
    assert not r["ok"] and "no model" in r["message"]


def test_nothing_installed_and_autostart_off(monkeypatch):
    from afterclass import setup_ai

    monkeypatch.setattr(setup_ai, "lms_bin", lambda: None)
    monkeypatch.setattr(setup_ai.shutil, "which", lambda name: None)
    monkeypatch.setattr(setup_ai, "detect", lambda url="auto": [])
    assert not setup_ai.start_server()["ok"]
    monkeypatch.setattr(setup_ai.threading, "Thread", lambda **kw: pytest.fail("autostart is off"))
    setup_ai.autostart()


def test_the_video_fallback_makes_the_window_fullscreen():
    class Window:
        toggled = 0

        def toggle_fullscreen(self):
            self.toggled += 1

    window, web = Window(), FakeWebview()
    web.active_window = lambda: window
    assert gui.PageApi(gui.Windows(gui.Api(), webview=web)).fullscreen() and window.toggled == 1


def test_lessons_are_documents_of_the_app(tmp_path):
    info = plistlib.loads((macapp.build(tmp_path / "afterclass.app", command=["/x"]) / "Contents/Info.plist").read_bytes())
    kind = info["UTExportedTypeDeclarations"][0]
    assert kind["UTTypeTagSpecification"]["public.filename-extension"] == ["afterclass"]
    assert "com.apple.package" in kind["UTTypeConformsTo"]  # Finder shows the lesson folder as one icon
    doc = info["CFBundleDocumentTypes"][0]
    assert doc["LSItemContentTypes"] == [kind["UTTypeIdentifier"]] and doc["LSHandlerRank"] == "Owner" and doc["LSTypeIsPackage"]


def test_convert_a_lesson_folder_to_a_document(tmp_path):
    from afterclass import cli

    a, b = lesson(tmp_path, "A"), lesson(tmp_path, "B")
    gui.remember_lesson(a.resolve())
    new = gui.convert_lesson(a)
    assert new == (tmp_path / "A.afterclass").resolve() and (new / "index.html").exists() and not a.exists()
    assert [r["path"] for r in gui.recent_lessons()] == [str(new)]  # the recent list follows the rename
    assert gui.convert_lesson(new) == new  # already one: unchanged
    lesson(tmp_path, "B.afterclass")
    with pytest.raises(gui.AfterclassError):
        gui.convert_lesson(b)  # never overwrites
    assert cli.main(["convert", str(b)]) == 1 and b.exists()


def test_double_clicked_lessons_open_in_their_window(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    windows = gui.Windows(gui.Api(), webview=FakeWebview())
    doc, old = lesson(tmp_path / "one", "A.afterclass"), lesson(tmp_path / "two", "B")  # each alone in its folder
    windows.open_files([str(doc), str(old / "index.html")])
    assert list(windows.pages) == [doc.resolve(), old.resolve()]
    for window, _ in list(windows.pages.values()):
        window.events.closed.fire()


def test_lessons_of_a_course_open_in_the_course_window(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    windows = gui.Windows(gui.Api(), webview=FakeWebview())
    course = tmp_path / "SMF" / "AfterClass"
    first, second = lesson(course, "Module 1.afterclass"), lesson(course, "Module 2.afterclass")
    windows.show(second)
    assert list(windows.pages) == [course.resolve()]
    window = windows.pages[course.resolve()][0]
    assert window.url.endswith("/index.html#L2")  # the course page opens that lesson's tab
    windows.show(first, t=75)  # the course window is open: it switches to the lesson there
    assert list(windows.pages) == [course.resolve()] and "afterclassOpen(\"Module 1.afterclass\", 75)" in window.js[-1]
    window.events.closed.fire()


def test_new_lesson_from_a_course(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "running_url", lambda folder: None)
    monkeypatch.setattr(gui.config, "config_path", lambda: tmp_path / "cfg" / "config.toml")
    windows = gui.Windows(gui.Api(), webview=FakeWebview())
    course = tmp_path / "SMF" / "AfterClass"
    lesson(course, "Module 1.afterclass"), lesson(course, "Module 2.afterclass")
    window = windows.show(course)
    page_api = window.kw["js_api"]
    page_api.new_lesson(into_course=True)  # ＋ Lesson: the new-lesson window, the course's folder chosen
    assert windows.main_shown and windows.api.defaults()["out_dir"] == str(course.resolve())
    page_api.new_lesson(into_course=True)  # the window is open already: it gets the folder
    assert "afterclassOutDir" in windows.main.js[-1]
    windows.lesson_built(lesson(course, "Module 3.afterclass"))  # built: the course shows the new tab
    assert "afterclassRefresh" in window.js[-1]
    window.events.closed.fire()


def test_lesson_files_open_in_finder_not_in_the_app(monkeypatch, tmp_path):
    runs = []
    monkeypatch.setattr(gui.subprocess, "run", lambda cmd, **kw: runs.append(cmd))
    api = gui.Api()
    api._out = tmp_path / "L.afterclass"
    api.reveal()
    assert runs[0][0] == "osascript" and runs[0][-1] == str(tmp_path / "L.afterclass")  # path as an argument
