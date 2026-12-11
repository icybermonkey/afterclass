"""`afterclass app`: a native window to start a new lesson (drop the video and slides, pick a folder, Run).

The window is pywebview (WebKit). It runs the normal command line pipeline in a subprocess and
streams its output, so the app and `afterclass <video> <out>` always behave the same. Lessons and the
settings open as windows of the same app (File menu, "Open lesson", afterclass:// links).
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from importlib.resources import files
from pathlib import Path

from . import APP_NAME, DISPLAY_NAME, config, ui
from .server import folder_from_url, lesson_folder, page_folder, running_url, start_in_background, stop
from .ui import AfterclassError

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
DECK_EXT = {".pdf", ".pptx", ".ppt", ".odp", ".key"}
STATE_FILE = "app.json"  # remembers the last output folder and recent lessons, next to config.toml
RECENT_MAX = 12
OUT_DIRS_MAX = 5  # recent output folders, offered as one-click choices
LESSON_EXT = ".afterclass"  # a lesson folder with this suffix is a document of the app (one icon in Finder)
AI_CHOICES = ("off", "auto", "local", "claude-code", "claude")


def safe_name(name):
    return re.sub(r'[\\/:*?"<>|]+', "-", name or "").strip(" .") or "lesson"


def output_folder(form):
    """Chosen folder + lesson name (default: the video's file name), as an AfterClass document."""
    name = form.get("name") or Path(form.get("video") or "lesson").stem
    return Path(form["out_dir"]).expanduser() / (safe_name(name) + LESSON_EXT)


SHOW_IN_FINDER = ["on run argv", 'tell application "Finder"', "activate",
                  "make new Finder window to (POSIX file (item 1 of argv) as alias)", "end tell", "end run"]


def show_files(folder):
    """The lesson's files in a Finder window. `open` would hand an .afterclass folder to the app itself."""
    script = [arg for line in SHOW_IN_FINDER for arg in ("-e", line)]
    subprocess.run(["osascript", *script, str(folder)], capture_output=True)


def convert_lesson(folder):
    """Make a lesson folder an AfterClass document: rename it to <name>.afterclass (Finder then shows one
    icon that opens the app) and follow the rename in the recent list. Returns the new path."""
    folder = lesson_folder(folder)
    if folder.suffix == LESSON_EXT:
        return folder
    target = folder.with_name(folder.name + LESSON_EXT)
    if target.exists():
        raise AfterclassError(f"{target} already exists")
    folder.rename(target)
    state = _load_state()
    if str(folder) in state.get("recent", []):
        _save_state(recent=[str(target) if f == str(folder) else f for f in state["recent"]])
    if state.get("last") == str(folder):
        _save_state(last=str(target))
    return target


def build_args(form):
    """The `afterclass` command line for the form. Returns (args, output folder)."""
    out = output_folder(form)
    args = [str(Path(form["video"]).expanduser()), str(out)]
    if form.get("deck"):
        args += ["--deck", str(Path(form["deck"]).expanduser())]
    if form.get("name"):
        args += ["--title", form["name"]]
    if form.get("language"):
        args += ["-l", form["language"]]
    ai = form.get("ai", "off")
    if ai not in AI_CHOICES:
        raise ValueError(f"unknown AI choice {ai}")
    if ai == "auto":
        args += ["--ai"]
    elif ai != "off":
        args += ["--ai", ai]
        if ai == "claude" and form.get("accept_cost"):
            args += ["-y"]  # the paid API only runs after this explicit checkbox
    mode = form.get("speakers")
    if mode is False or mode == "off":
        args += ["--no-speakers"]
    elif mode in ("lecture", "discussion"):
        args += ["--speakers", mode]
        n = form.get("num_speakers")
        if mode == "discussion" and n:
            if not str(n).isdigit() or not 2 <= int(n) <= 20:
                raise ValueError("number of speakers must be between 2 and 20")
            args += ["--num-speakers", str(int(n))]
    if form.get("media") in ("copy", "link", "move"):
        args += ["--" + form["media"]]
    if form.get("deck") and form.get("deck_media") in ("copy", "link", "move"):
        args += ["--deck-mode", form["deck_media"]]
    return args, out


def _state_path():
    return config.config_path().parent / STATE_FILE


def _load_state():
    try:
        return json.loads(_state_path().read_text())
    except (OSError, ValueError):
        return {}


def _save_state(**kw):
    state = {**_load_state(), **kw}
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))


def remember_lesson(folder):
    """Put a lesson folder first in the recent list (and make it the one the app opens next time)."""
    folder = str(folder)
    recent = [f for f in _load_state().get("recent", []) if f != folder]
    _save_state(recent=[folder, *recent][:RECENT_MAX], last=folder)


def remember_out_dir(path):
    """Put an output folder first in the recent folders (and keep it as the default for the next lesson)."""
    path = str(path)
    dirs = [d for d in _load_state().get("out_dirs", []) if d != path]
    _save_state(out_dirs=[path, *dirs][:OUT_DIRS_MAX], out_dir=path)


def forget_out_dir(path):
    state = _load_state()
    dirs = [d for d in state.get("out_dirs", []) if d != str(path)]
    _save_state(out_dirs=dirs, **({"out_dir": None} if state.get("out_dir") == str(path) else {}))


def recent_out_dirs():
    """The recent output folders that still exist, most recent first: [{path, label}]. The label is parent/name
    (output folders are often all called "AfterClass"), with more parents while two labels are the same."""
    state = _load_state()
    dirs = list(state.get("out_dirs", []))
    if state.get("out_dir") and state["out_dir"] not in dirs:
        dirs.append(state["out_dir"])  # remembered before the recent folders existed
    paths = [Path(d) for d in dirs if Path(d).is_dir()][:OUT_DIRS_MAX]

    def label(p, depth):
        parts = [x for x in p.parts if x != p.anchor]
        return "/".join(parts[-depth:]) if len(parts) > depth else str(p)

    depths = [2] * len(paths)
    while True:
        labels = [label(p, n) for p, n in zip(paths, depths)]
        clash = [i for i, l in enumerate(labels) if labels.count(l) > 1 and depths[i] < len(paths[i].parts)]
        if not clash:
            return [{"path": str(p), "label": l} for p, l in zip(paths, labels)]
        for i in clash:
            depths[i] += 1


def remember_course(folder):
    folder = str(folder)
    recent = [f for f in _load_state().get("courses", []) if f != folder]
    _save_state(courses=[folder, *recent][:RECENT_MAX], last=folder)  # the app opens it next time


def recent_courses():
    """The recent course folders that still have lessons: [{path, title}]."""
    from .course import Course, is_course

    return [{"path": f, "title": Course(Path(f)).title} for f in _load_state().get("courses", []) if is_course(Path(f))][:8]


def recent_lessons():
    """The recent lessons that still exist, most recent first: [{path, name, title}]."""
    out = []
    for f in _load_state().get("recent", []):
        try:
            folder = lesson_folder(f)
        except AfterclassError:
            continue
        out.append({"path": str(folder), "name": folder.name, "title": _title(folder)})
    return out


def _kind(path):
    p = Path(path)
    if p.is_dir():
        return "folder"
    ext = p.suffix.lower()
    return "video" if ext in VIDEO_EXT else "deck" if ext in DECK_EXT else None


def _cli(*args):
    return [sys.executable, "-m", f"{APP_NAME}.cli", *args]


class Api:
    """Methods the page calls via window.pywebview.api.*"""

    def __init__(self):
        self._window = None
        self._windows = None  # Windows: opens lessons and settings
        self._proc = None
        self._lines = []
        self._state = "idle"  # idle | running | done | failed | cancelled
        self._out = None
        self._started = 0.0
        self._finished = 0.0

    # --- form -----------------------------------------------------------------

    def defaults(self):
        cfg = config.load()
        last = _load_state().get("out_dir")
        return {"language": cfg["language"], "ai": "auto", "speakers": cfg["speakers"], "media": cfg["media"], "deck_media": cfg["deck_media"],
                "out_dir": last if last and Path(last).is_dir() else str(Path.home() / "Documents"),
                "out_dirs": recent_out_dirs(), "app": APP_NAME}

    def forget_out_dir(self, path):
        forget_out_dir(path)
        return recent_out_dirs()

    def choose(self, kind):
        import webview

        if kind == "folder":
            res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        else:
            types = (("Video (*.mp4;*.mov;*.m4v;*.mkv;*.webm;*.avi)",) if kind == "video"
                     else ("Slides (*.pdf;*.pptx;*.ppt;*.odp)",))
            res = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=types)
        return self.describe(res[0]) if res else None

    def describe(self, path):
        p = Path(path)
        size = p.stat().st_size if p.is_file() else 0
        return {"path": str(p), "name": p.name, "kind": _kind(p), "mb": round(size / 1e6)}

    def preview(self, form):
        if not form.get("out_dir"):
            return {"out": ""}
        out = output_folder(form)
        state = ("existing lesson: cached steps are reused" if (out / "data").is_dir()
                 else "not empty: choose another name" if out.exists() and any(out.iterdir()) else "new folder")
        return {"out": str(out), "state": state}

    # --- run --------------------------------------------------------------------

    def run(self, form):
        if self._state == "running":
            return {"error": "already running"}
        if not form.get("video") or not Path(form["video"]).is_file():
            return {"error": "choose the recording first"}
        if not form.get("out_dir") or not Path(form["out_dir"]).is_dir():
            return {"error": "choose an output folder"}
        try:
            args, out = build_args(form)
        except ValueError as e:
            return {"error": str(e)}
        remember_out_dir(form["out_dir"])
        self._lines, self._out, self._state = [], out, "running"
        self._started, self._finished = time.time(), 0.0
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"}
        self._proc = subprocess.Popen(_cli(*args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     bufsize=1, env=env, stdin=subprocess.DEVNULL)
        threading.Thread(target=self._read, daemon=True).start()
        return {"out": str(out), "command": f"{APP_NAME} " + " ".join(_quote(a) for a in args)}

    def _read(self):
        for line in self._proc.stdout:  # universal newlines: \r progress frames arrive as lines too
            self._lines.append(line.rstrip())
        code = self._proc.wait()
        if self._state == "running":
            self._state = "done" if code == 0 else "failed"
            if code == 0:
                remember_lesson(self._out)
                if self._windows is not None:
                    self._windows.lesson_built(self._out)
        self._finished = time.time()

    def poll(self, since=0):
        end = self._finished or time.time()
        return {"state": self._state, "lines": self._lines[since:], "next": len(self._lines),
                "elapsed": round(end - self._started) if self._started else 0, "out": str(self._out or "")}

    def cancel(self):
        if self._proc and self._state == "running":
            self._state = "cancelled"
            self._proc.terminate()
        return True

    def reset(self):
        if self._state != "running":
            self._lines, self._state, self._out, self._started = [], "idle", None, 0.0
        return True

    # --- after the run ---------------------------------------------------------------

    def open_lesson(self):
        if self._out:
            self._windows.show(self._out)
        return True

    def reveal(self):
        if self._out:
            show_files(self._out)
        return True

    def settings(self):
        self._windows.show(None)
        return True

    # --- recent lessons -------------------------------------------------------------

    def recent(self):
        return recent_lessons()

    def open_recent(self, path):
        self._windows.show(path)
        return True

    def open_other(self):
        self._windows.choose_lesson()
        return True


class PageApi:
    """window.pywebview.api.* of a lesson or settings window: what the browser would do with window.open."""

    def __init__(self, windows, folder=None):
        self._windows = windows
        self._folder = folder

    def settings(self):
        self._windows.show(None)
        return True

    def new_lesson(self, into_course=False):
        """The new-lesson window; from a course window with the course's folder as the output folder."""
        self._windows.show_main(self._folder if into_course and self._folder else None)
        return True

    def reveal(self, name=None):
        """The lesson's files in Finder (lesson pages don't know their folder: the window does). A course window
        names the lesson shown in its frame."""
        from .course import lessons_in

        lesson = next((f for f in lessons_in(self._folder) if f.name == name), None) if self._folder and name else None
        if lesson is not None:
            show_files(lesson)
        else:
            self._windows.show_files()
        return True

    def open_external(self, url):
        if str(url).startswith(("http://", "https://")):
            subprocess.run(["open", url])
        return True

    def fullscreen(self):
        """The page's video fallback when WebKit's fullscreen is off: the active window goes fullscreen."""
        window = self._windows.webview.active_window()
        if window is not None:
            window.toggle_fullscreen()
        return True


class Windows:
    """The app's windows: the new-lesson window, one per lesson and settings, all in this process.

    A lesson or the settings get their own local server on a thread (the same one `afterclass open`
    runs), which stops when the window closes. The app quits when the last window closes.
    """

    def __init__(self, api, webview=None):
        if webview is None:
            import webview
        self.webview = webview
        self.api = api
        api._windows = self
        self.main = None
        self.main_shown = False
        self.pages = {}  # folder (or None: settings) -> (window, server or None)
        self.lock = threading.Lock()
        self.opened_by_event = False  # started by a link or a double-clicked lesson: show only that
        self.reopening = False  # a lesson window closes to be opened again: don't quit

    def new_lesson(self):
        if self.main is None:
            self.main = self.webview.create_window(f"{DISPLAY_NAME} · new lesson", html=_page(), js_api=self.api,
                                                   width=860, height=780, min_size=(680, 600),
                                                   background_color="#151517", text_select=True,
                                                   hidden=not self.main_shown)
            self.api._window = self.main
            self.main.events.loaded += lambda: _bind_drop(self.main, self.api)
            self.main.events.closed += self._main_closed
        if self.main_shown:
            self.main.show()
        return self.main

    def show_main(self, out_dir=None):
        if out_dir is not None:
            remember_out_dir(out_dir)  # the default of a new window, first in the recent folders
        existing = self.main is not None
        self.main_shown = True
        window = self.new_lesson()
        if out_dir is not None and existing:
            window.evaluate_js(f"window.afterclassOutDir && afterclassOutDir({json.dumps(str(out_dir))})")

    def lesson_built(self, folder):
        """A lesson finished building: a course window of its folder shows it (a new tab)."""
        with self.lock:
            page = self.pages.get(Path(folder).resolve().parent)
        if page is not None:
            page[0].evaluate_js("window.afterclassRefresh && afterclassRefresh()")

    def _main_closed(self):
        self.main, self.main_shown = None, False

    def show(self, folder, t=None, jump=""):
        """Open (or bring to the front) the window of a lesson folder (at time t), a course folder (all lessons
        of a module), or the settings for None."""
        from .course import course_of

        try:
            key = page_folder(folder) if folder is not None else None
        except AfterclassError as e:
            ui.notify(f"{DISPLAY_NAME}: can't open the lesson", str(e), sound="Basso")
            return None
        course = key is not None and not (key / "data" / "lesson.json").exists()
        found = course_of(key) if key is not None and not course and key not in self.pages else None
        if found:  # a lesson of a course opens in its course window, on its tab
            remember_lesson(key)
            return self._show_in_course(found[0], key.name, found[1], t)
        jump = jump or (f"#t={ui.fmt_time(t)}" if t is not None else "")
        with self.lock:
            if key in self.pages:
                window = self.pages[key][0]
                window.show()
                if jump:
                    window.evaluate_js(f"location.hash = {json.dumps(jump)}")
                return window
            httpd, url = None, running_url(key) if key else None  # a terminal `afterclass open` serves it already
            if not url:
                httpd, url = start_in_background(key)
            window = self.webview.create_window(_title(key), url + jump, js_api=PageApi(self, key if course else None),
                                                width=1100 if course else 1280, height=820,
                                                min_size=(720, 480), background_color="#151517", text_select=True)
            self.pages[key] = (window, httpd)
        if key is not None and not course:
            remember_lesson(key)
        elif course:
            remember_course(key)
        window.events.shown += lambda: _allow_fullscreen(window)
        window.events.closed += lambda: self._page_closed(key)
        return window

    def _show_in_course(self, course, name, index, t=None):
        with self.lock:
            existing = self.pages.get(course)
        if existing is not None:
            window = existing[0]
            window.show()
            window.evaluate_js(f"window.afterclassOpen && afterclassOpen({json.dumps(name)}, {json.dumps(t)})")
            return window
        return self.show(course, jump=f"#L{index + 1}" + (f"&t={ui.fmt_time(t)}" if t is not None else ""))

    def _page_closed(self, key):
        with self.lock:
            _, httpd = self.pages.pop(key, (None, None))
            last = not self.pages
        if httpd:
            stop(httpd)  # with the lesson servers a course window started
        if last and self.main is not None and not self.main_shown and not self.reopening:
            # started by a link: the hidden new-lesson window would keep the app running unseen
            if self.api._state == "running":
                self.show_main()
            else:
                self.main.destroy()

    def choose_lesson(self):
        window = self.main if self.main_shown else next((w for w, _ in self.pages.values()), self.main)
        if window is None:
            return
        # an .afterclass lesson is a file to the dialog; an older lesson folder is picked by its index.html
        res = window.create_file_dialog(self.webview.FileDialog.OPEN, file_types=("Lessons (*.afterclass;*.html)",))
        if res:
            path = Path(res[0])
            self.show(path.parent if path.suffix == ".html" else path)

    def choose_course(self):
        """File → Open Course…: a folder with the lessons of a module (usually <module>/AfterClass)."""
        window = self.main if self.main_shown else next((w for w, _ in self.pages.values()), self.main)
        if window is None:
            return
        res = window.create_file_dialog(self.webview.FileDialog.FOLDER)
        if res:
            self.show(res[0] if isinstance(res, (list, tuple)) else res)

    def front_lesson(self):
        """The folder of the active lesson window, or None."""
        window = self.webview.active_window()
        with self.lock:
            return next((key for key, (w, _) in self.pages.items() if w is window and key is not None), None)

    def show_files(self):
        folder = self.front_lesson()
        if folder is not None:
            show_files(folder)

    def make_document(self):
        """File → Make Lesson a Document: rename the front lesson to .afterclass and reopen it."""
        folder = self.front_lesson()
        if folder is None or folder.suffix == LESSON_EXT or not (folder / "data" / "lesson.json").exists():
            return  # nothing, already one, or a course window
        target = folder.with_name(folder.name + LESSON_EXT)
        if target.exists():
            ui.notify(f"{DISPLAY_NAME}: can't convert the lesson", f"{target.name} already exists", sound="Basso")
            return
        window = self.pages[folder][0]
        closed = threading.Event()
        window.events.closed += closed.set
        self.reopening = True
        try:
            window.destroy()  # its server stops (_page_closed) before the folder is renamed
            closed.wait(5)
            try:
                target = convert_lesson(folder)
            except (OSError, AfterclassError) as e:
                ui.notify(f"{DISPLAY_NAME}: can't convert the lesson", str(e), sound="Basso")
                target = folder
            self.show(target)
        finally:
            self.reopening = False

    def open_files(self, paths):
        """Lessons double-clicked in Finder (an .afterclass folder, or a lesson's index.html)."""
        for p in map(Path, paths):
            self.show(p.parent if p.suffix == ".html" else p)

    def open_url(self, url):
        try:
            folder = folder_from_url(url)
        except AfterclassError as e:
            ui.notify(f"{DISPLAY_NAME}: can't open the lesson", str(e), sound="Basso")
            return
        self.show(folder)

    def menu(self):
        from webview.menu import Menu, MenuAction, MenuSeparator

        def later(fn, *args):  # menu actions must not block the UI thread
            return lambda: threading.Thread(target=fn, args=args, daemon=True).start()

        recent = [MenuAction(r["title"], later(self.show, r["path"])) for r in recent_lessons()[:8]]
        courses = [MenuAction(r["title"], later(self.show, r["path"])) for r in recent_courses()]
        return [Menu("File", [MenuAction("New Lesson", later(self.show_main)),
                              MenuAction("Open Lesson…", later(self.choose_lesson)),
                              *([Menu("Open Recent", recent)] if recent else []),
                              MenuAction("Open Course…", later(self.choose_course)),
                              *([Menu("Recent Courses", courses)] if courses else []),
                              MenuSeparator(),
                              MenuAction("Show Lesson Files", later(self.show_files)),
                              MenuAction("Make Lesson a Document", later(self.make_document)),
                              MenuSeparator(),
                              MenuAction("Reload Page", later(self.reload)),
                              MenuSeparator(),
                              MenuAction("Settings", later(self.show, None))])]

    def reload(self):
        window = self.webview.active_window()
        if window is not None:
            window.evaluate_js("location.reload()")

    def listen_for_links(self):
        """afterclass:// links (Info.plist CFBundleURLTypes) arrive as Apple Events: open them here."""
        try:
            import objc
            from Foundation import NSAppleEventManager, NSObject
        except ImportError:
            return
        windows = self

        class LinkHandler(NSObject):
            @objc.signature(b"v@:@@")
            def handle_withReply_(self, event, reply):
                url = event.paramDescriptorForKeyword_(DIRECT_OBJECT).stringValue()
                windows.opened_by_event = True
                threading.Thread(target=windows.open_url, args=(str(url),), daemon=True).start()

        self._link_handler = LinkHandler.alloc().init()
        NSAppleEventManager.sharedAppleEventManager().setEventHandler_andSelector_forEventClass_andEventID_(
            self._link_handler, "handle:withReply:", GET_URL, GET_URL)

    def listen_for_documents(self):
        """Double-clicked .afterclass lessons (Info.plist CFBundleDocumentTypes) reach the app delegate as
        application:openURLs:. pywebview's delegate doesn't handle it: add the method to its class."""
        try:
            import objc
            from webview.platforms.cocoa import BrowserView
        except ImportError:
            return
        windows = self

        def application_openURLs_(delegate, app, urls):
            paths = [str(u.path()) for u in urls if u.isFileURL()]
            if paths:
                windows.opened_by_event = True
                threading.Thread(target=windows.open_files, args=(paths,), daemon=True).start()

        objc.classAddMethods(BrowserView.AppDelegate, [
            objc.selector(application_openURLs_, selector=b"application:openURLs:", signature=b"v@:@@")])

    def startup(self):
        """Open what was opened last, a course or a lesson (else the most recent lesson, else the new-lesson
        window), unless the app was started by a link or a double-clicked lesson (then only that lesson)."""
        time.sleep(0.6)
        _add_shortcuts()
        with self.lock:
            opened = bool(self.pages)
        if opened or self.opened_by_event:
            return
        last = _load_state().get("last")
        if last and Path(last).is_dir() and self.show(last) is not None:
            return
        recent = recent_lessons()
        if not recent or self.show(recent[0]["path"]) is None:
            self.show_main()


GET_URL = int.from_bytes(b"GURL", "big")  # kInternetEventClass / kAEGetURL
DIRECT_OBJECT = int.from_bytes(b"----", "big")  # keyDirectObject


def _title(folder):
    if folder is None:
        return f"{DISPLAY_NAME} · settings"
    if not (folder / "data" / "lesson.json").exists():
        from .course import Course

        return f"{Course(folder).title} · all lessons"
    try:
        return json.loads((folder / "data" / "lesson.json").read_text(encoding="utf-8")).get("title") or folder.name
    except (OSError, ValueError):
        return folder.name


def _quote(s):
    return f"'{s}'" if any(c in s for c in " '\"$&;") else s


def _page():
    from .steps.render import icon_uri

    return files(APP_NAME).joinpath("web/new.html").read_text(encoding="utf-8").replace("__ICON__", icon_uri())


SHORTCUTS = {"New Lesson": "n", "Open Lesson…": "o", "Reload Page": "r", "Show Lesson Files": "R", "Settings": ","}


def _add_shortcuts():
    """⌘N, ⌘O, ⌘R, ⌘⇧R, ⌘, for the File menu (pywebview's menu items take no shortcuts; best effort, macOS only)."""
    try:
        from AppKit import NSApplication
        from PyObjCTools import AppHelper
    except ImportError:
        return

    def apply():
        for top in NSApplication.sharedApplication().mainMenu().itemArray():
            if top.submenu() and top.submenu().title() == "File":
                for item in top.submenu().itemArray():
                    if item.title() in SHORTCUTS:
                        item.setKeyEquivalent_(SHORTCUTS[item.title()])

    AppHelper.callAfter(apply)


def _allow_fullscreen(window):
    """Let the video go fullscreen: WKWebView has element fullscreen off unless asked (best effort, macOS only)."""
    try:
        from PyObjCTools import AppHelper
        from webview.platforms.cocoa import BrowserView
    except ImportError:
        return

    def apply():
        view = BrowserView.instances.get(window.uid)
        if view is None:
            return
        prefs = view.webview.configuration().preferences()
        if hasattr(prefs, "setElementFullscreenEnabled_"):  # macOS 12.3+
            prefs.setElementFullscreenEnabled_(True)
        else:
            prefs.setValue_forKey_(True, "fullScreenEnabled")

    AppHelper.callAfter(apply)


def _brand_app():
    """Dock icon and menu name 'AfterClass' instead of Python (best effort, macOS only)."""
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        info = NSBundle.mainBundle().infoDictionary()
        info["CFBundleName"] = DISPLAY_NAME
        icns = str(files(APP_NAME).joinpath("assets/afterclass.icns"))
        NSApplication.sharedApplication().setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(icns))
    except Exception:
        pass


def _bind_drop(window, api):
    """Files dropped on the new-lesson window: their full paths go to the form."""
    from webview.dom import DOMEventHandler

    def on_drop(event):
        for f in event.get("dataTransfer", {}).get("files", []):
            path = f.get("pywebviewFullPath")
            if path:
                info = api.describe(path)
                window.evaluate_js(f"window.afterclassDropped({json.dumps(info)})")

    doc = window.dom.document
    ignore = DOMEventHandler(lambda e: None, prevent_default=True, stop_propagation=True)
    doc.events.dragenter += ignore
    doc.events.dragover += DOMEventHandler(lambda e: None, prevent_default=True, stop_propagation=True, debounce=300)
    doc.events.drop += DOMEventHandler(on_drop, prevent_default=True, stop_propagation=True)


def main(argv=None):
    try:
        import webview  # noqa: F401
    except ImportError:
        print(f"{APP_NAME} app needs pywebview: uv tool install --reinstall --editable <repo>", file=sys.stderr)
        return 1

    api = Api()
    windows = Windows(api)
    windows.new_lesson()  # hidden until startup() knows the app wasn't started by a link
    windows.listen_for_links()
    windows.listen_for_documents()
    _brand_app()
    # private_mode off: the pages keep their localStorage (view, theme…) between starts
    windows.webview.start(windows.startup, menu=windows.menu(), private_mode=False)
    if api._proc and api._state == "running":  # app quit while running: stop the job too
        api._proc.terminate()
    return 0
