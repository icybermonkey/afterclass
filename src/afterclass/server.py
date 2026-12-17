"""`afterclass open <folder>` and `afterclass settings`: a small local server (127.0.0.1 only, offline).

It serves the lesson folder (with HTTP range requests so the video seeks), keeps notes and the Ask
history in <folder>/notes/, edits the global settings, and answers Ask questions.

Security: binds to 127.0.0.1; rejects foreign Host headers (DNS rebinding) and foreign Origins; API calls
need the X-Afterclass header, which other websites can't send without a CORS approval this server never gives.
"""

import argparse
import json
import mimetypes
import posixpath
import re
import socket
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from . import APP_NAME, DISPLAY_NAME, OLD_NAME, config, ui
from .ui import AfterclassError

BASE_PORT = 8476
NOTES = "notes"
API_HEADER = "X-Afterclass"
MAX_BODY = 2_000_000


def atomic_write(path, text):
    """Write via a temp file + rename, so cloud sync never picks up a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def clean_notes(data):
    """Only the known shapes: {stars: {id: true}, notes: {id: text}, speakers: {id: name},
    speaker_fix: {start: id}, speaker_merge: {id: id}, title?: text}."""
    if not isinstance(data, dict):
        raise ValueError("notes must be an object")
    out = {}
    for key, kind in (("stars", bool), ("notes", str), ("speakers", str), ("speaker_fix", str), ("speaker_merge", str)):
        part = data.get(key) or {}
        if not isinstance(part, dict):
            raise ValueError(f"{key} must be an object")
        out[key] = {str(k)[:12]: (v if kind is bool else str(v)[:20000]) for k, v in part.items()
                    if isinstance(v, kind) and (kind is not bool or v)}
    if isinstance(data.get("title"), str) and data["title"].strip():
        out["title"] = data["title"].strip()[:200]  # the lesson renamed on the page
    return out


class App:
    def __init__(self, folder=None):
        from .course import Course, is_course

        self.folder = Path(folder).resolve() if folder else None
        self.lock = threading.Lock()
        self._lesson = (None, None)
        # A course folder (all lessons of a module) instead of one lesson
        self.course = Course(self.folder) if self.folder and is_course(self.folder) else None
        self.jobs = {}  # course: study cards being written, per lesson name
        self.lesson_servers = {}  # course: lesson folder -> (server or None, page URL), shown in the course's frame
        self.servers_lock = threading.Lock()

    def lesson(self):
        path = self.folder / "data" / "lesson.json"
        mtime = path.stat().st_mtime
        if self._lesson[0] != mtime:
            self._lesson = (mtime, json.loads(path.read_text(encoding="utf-8")))
        return self._lesson[1]

    @property
    def notes_path(self):
        return self.folder / NOTES / "notes.json"

    @property
    def chat_path(self):
        return self.folder / NOTES / "chat.json"


def providers_status():
    from .ai.registry import PROVIDERS, is_online

    out = []
    for name, p in PROVIDERS.items():
        ok, why = p.available()
        out.append({"name": name, "label": p.label, "online": is_online(p), "available": ok, "why": why,
                    "detail": p.describe() if ok and name == "local" else ""})
    return out


def settings_payload():
    from .config import CHOICES, DEFAULTS, HELP, KEY_ENV, SUGGESTIONS, get_secret, mask
    from . import voices
    from .setup_ai import status

    keys = {}
    for provider in KEY_ENV:
        value, source = get_secret(provider)
        keys[provider] = {"set": bool(value), "masked": mask(value) if value else "", "source": source or ""}
    return {"values": config.load(), "defaults": DEFAULTS, "choices": CHOICES, "help": HELP, "keys": keys,
            "suggestions": SUGGESTIONS, "voices": voices.people(),
            "local": status(), "providers": providers_status(), "config_path": str(config.config_path())}


def learn_voices(folder, notes):
    """Known voices (opt-in): remember the people named on the page. Never fails the notes save."""
    from . import voices

    try:
        voices.learn(folder, notes)
    except (AfterclassError, OSError, ValueError, KeyError) as e:
        ui.warn(f"known voices: {e}")


ONLINE_MODELS = {  # what the Ask box offers for Claude; local models come from LM Studio / Ollama
    "claude-code": [("opus", "Claude Code · Opus"), ("sonnet", "Claude Code · Sonnet")],
    "claude": [("claude-opus-5-5", "Claude API · Opus 5.5"), ("claude-sonnet-5-5", "Claude API · Sonnet 5.5")],
}


def model_options():
    """Everything the Ask box's model picker can offer, with what is available right now."""
    from .ai.registry import PROVIDERS
    from .setup_ai import status

    cfg = config.load()
    opts = [{"provider": "auto", "model": "", "label": "Automatic (local first)", "online": False, "available": True}]
    for a in status()["apps"]:
        if not a["running"]:
            continue
        names = list(dict.fromkeys(a["loaded"] + [m["name"] for m in a["models"]]))
        opts += [{"provider": "local", "model": n, "label": f"{n} · {a['name']}", "online": False, "available": True}
                 for n in names]
    for name, models in ONLINE_MODELS.items():
        ok = PROVIDERS[name].available()[0]
        opts += [{"provider": name, "model": m, "label": label, "online": True, "available": ok} for m, label in models]
    return {"options": opts, "current": {"provider": cfg["ask_provider"], "model": cfg["ask_model"]}}


def speakers_payload(app, action, body):
    """Speaker fixes that need the voice fingerprints: similar sentences, split one speaker, regroup all, known people.
    The page saves the outcome itself (PUT /api/notes); only regroup writes, because it relabels the lesson."""
    from .steps import speakers

    if action == "regroup":
        mode, n = body.get("mode"), body.get("n")
        if n is not None and not (isinstance(n, int) and 2 <= n <= 20):
            raise ValueError("number of people must be between 2 and 20")
        with app.lock:
            return {"speakers": speakers.regroup(app.folder, mode, n if mode == "discussion" else None)}
    starts = [float(x) for x in body.get("starts") or [] if isinstance(x, (int, float))]
    if action == "known":  # the known people (opt-in), the ones who sound like these sentences first
        from . import voices as known

        if not known.enabled():
            return {"enabled": False, "people": []}
        try:
            voices = speakers.load_voices(app.folder)
        except AfterclassError:
            voices = {}
        embs = [voices[k] for k in map(speakers.key, starts) if k in voices]
        return {"enabled": True, "people": known.ranked(embs, exclude=app.folder)}
    voices = speakers.load_voices(app.folder)
    if action == "similar":
        candidates = [float(x) for x in body.get("candidates") or [] if isinstance(x, (int, float))]
        return {"starts": speakers.similar(voices, starts, candidates)}
    if action == "split":
        wanted = set(map(speakers.key, starts))
        segs = [s for c in app.lesson()["cards"] for s in c["segments"] if speakers.key(s["start"]) in wanted]
        keep, move = speakers.split(voices, segs)
        return {"keep": keep, "move": move}
    raise KeyError(f"unknown speaker action {action}")


def ask_provider(mode, body):
    """(provider or None, model) for an Ask in this mode, or ({needs_confirm…}, None) when the page has to ask
    before going online. mode: search (no model) | lesson (local first, online per the settings) |
    general / web (always online, always started by a click)."""
    from .ai.registry import PROVIDERS, is_online, pick

    cfg = config.load()
    provider = None
    if mode == "search":
        pass
    elif mode == "lesson":
        provider = pick(cfg["ask_provider"])
        if is_online(provider):
            if cfg["allow_online"] == "off":
                provider = None  # offline search only
            elif cfg["allow_online"] == "ask" and not body.get("confirm_online"):
                return {"needs_confirm": True, "provider": provider.name, "label": provider.label}, None
    else:  # general knowledge or web: always an online model, always started by a click in the page
        if cfg["allow_online"] == "off":
            raise PermissionError("online answers are turned off in the settings")
        if mode == "web" and cfg["allow_web"] == "off":
            raise PermissionError("web search is turned off in the settings")
        name = cfg["ask_provider"] if cfg["ask_provider"] in ("claude", "claude-code") else (
            "claude" if config.get_secret("claude")[0] else "claude-code")
        provider = PROVIDERS[name]
    if provider is not None:
        ok, why = provider.available()
        if not ok:
            if mode == "lesson":
                provider = None
            else:
                raise AfterclassError(why)
    # The model picked in the Ask box (ask_model) belongs to the provider picked there (ask_provider)
    model = (cfg["ask_model"] if provider and provider.name == cfg["ask_provider"] else "") or (
        provider.default_model if provider else "")
    return provider, model


def _question(body, modes):
    question = str(body.get("question", "")).strip()[:2000]
    if not question:
        raise ValueError("empty question")
    mode = body.get("mode", "lesson")
    if mode not in modes:
        raise ValueError("unknown mode")
    return question, mode


def _remember(path, lock, entry):
    with lock:
        chat = read_json(path, [])
        chat = (chat + [entry])[-200:]
        atomic_write(path, json.dumps(chat, ensure_ascii=False, indent=1))


def ask_payload(app, body):
    from . import ask
    from .ai import cancel
    from .ai.registry import is_online

    question, mode = _question(body, ("lesson", "general", "web", "search"))
    t = body.get("t")
    t = float(t) if isinstance(t, (int, float)) else None
    # speakers renamed and corrected on the page, so "what did Mia propose?" works
    lesson = {**app.lesson(), "speaker_corrections": read_json(app.notes_path, {})}
    provider, model = ask_provider(mode, body)
    if isinstance(provider, dict):
        return provider  # needs a click before going online
    try:
        with cancel.asking(str(body.get("id") or "")[:64]):
            result = ask.answer(lesson, question, provider, model, t, "lesson" if mode == "search" else mode)
    except cancel.Cancelled:
        return {"cancelled": True}  # stopped from the page: nothing to keep in the chat
    result["mode"] = mode
    result["online"] = bool(provider and is_online(provider))
    entry = {"q": question, **{k: result.get(k) for k in ("answer", "main_time", "sources", "in_lesson", "provider",
                                                           "model", "mode", "online")}}
    _remember(app.chat_path, app.lock, entry)
    return result


def explain_payload(app, folder, lesson, body):
    """Why is my answer wrong? A study item of the lesson in `folder` (found by id, so the page can't change the
    question or its answer), what the student answered, the conversation so far and the new message."""
    from . import ask
    from .ai import cancel
    from .ai.registry import is_online
    from .steps import study

    items = study.quiz_for(folder) if body.get("kind") == "quiz" else study.cards_for(folder)
    item = next((x for x in items if x["id"] == str(body.get("id") or "")), None)
    if item is None:
        raise KeyError("no such card or question (written anew meanwhile?)")
    provider, model = ask_provider("lesson", body)
    if isinstance(provider, dict):
        return provider  # needs a click before going online
    given = body.get("given") if isinstance(body.get("given"), dict) else {}
    try:
        with cancel.asking(str(body.get("req") or "")[:64]):
            result = ask.explain(lesson, item, given, body.get("chat"), body.get("message"), provider, model)
    except cancel.Cancelled:
        return {"cancelled": True}
    result["online"] = bool(provider and is_online(provider))
    return result


# --- the course page (all lessons of a module) ---------------------------------------------


def course_ask_payload(app, body):
    from .ai import cancel
    from .ai.registry import is_online

    question, mode = _question(body, ("lesson", "general", "search"))
    provider, model = ask_provider(mode, body)
    if isinstance(provider, dict):
        return provider
    try:
        with cancel.asking(str(body.get("id") or "")[:64]):
            result = app.course.answer(question, provider, model, "lesson" if mode == "search" else mode)
    except cancel.Cancelled:
        return {"cancelled": True}
    result["mode"] = mode
    result["online"] = bool(provider and is_online(provider))
    if provider is not None:
        _remember(app.course.chat_path, app.lock,
                  {"q": question, **{k: result.get(k) for k in ("answer", "main", "sources", "in_course", "provider",
                                                                "model", "mode", "online")}})
    return result


def course_lesson(app, body):
    """The lesson folder a course request names (by folder name)."""
    name = str(body.get("lesson") or "")
    for L in app.course.lessons():
        if L["name"] == name:
            return L
    raise KeyError(f"no lesson {name!r} in this course")


def study_payload(app, body):
    """Course page: study cards for one of its lessons (see start_study)."""
    L = course_lesson(app, body)
    def after():
        from .steps.render import refresh

        refresh(L["folder"])  # the lesson's own page shows them too
        app.course.write_page()
    return start_study(app, L["folder"], L["lesson"], body, after=after)


def lesson_study(app):
    """Lesson page: its flash cards and multiple-choice questions, how well you know them, and running jobs."""
    from .steps import study

    lesson, name = app.lesson(), app.folder.name
    return {"cards": study.cards_for(app.folder), "quiz": study.quiz_for(app.folder),
            "progress": study.load_progress(app.folder),
            "jobs": {k.split(":", 1)[1]: v for k, v in app.jobs.items() if k.startswith(name + ":")},
            "stale": {k: study.stale(app.folder, lesson, k) for k in ("cards", "quiz")}}


def start_study(app, folder, lesson, body, after=None):
    """Write flash cards (body kind "cards") or multiple-choice questions (kind "quiz") for a lesson in the
    background (it takes minutes); the page polls for the job, kept under "<lesson>:<kind>". Online models need
    a click that confirms it (with the cost for the API). after(): runs when it worked."""
    from .ai.registry import is_online
    from .steps import study

    kind = body.get("kind", "cards")
    if kind not in ("cards", "quiz"):
        raise ValueError("kind must be cards or quiz")
    fmt = body.get("format") or config.load()["quiz_format"]
    if fmt not in study.QUIZ_FORMATS:
        raise ValueError(f"format must be one of {', '.join(study.QUIZ_FORMATS)}")
    topic = str(body.get("topic") or "").strip()[:500]
    try:
        n = min(max(int(body.get("n") or 8), 1), 30)
    except (TypeError, ValueError):
        n = 8
    # one job per lesson, kind and format (more on a topic is its own job), so formats can be written side by side
    key = f"{folder.name}:{kind}" + (f":{fmt}" if kind == "quiz" else "") + (":more" if topic else "")
    L = {"name": key, "folder": folder, "lesson": lesson}
    provider, model = study.choose(config.load(), kind)
    if is_online(provider) and not body.get("confirm_online"):
        est = study.estimate(provider, L["lesson"], model, kind, fmt)
        return {"needs_confirm": True, "provider": provider.name, "label": provider.label,
                "cost_usd": est.cost_usd if est else None}
    with app.lock:
        if app.jobs.get(L["name"], {}).get("state") == "running":
            return {"jobs": app.jobs}
        app.jobs[L["name"]] = {"state": "running", "provider": provider.label, "kind": kind, "format": fmt,
                               "topic": topic, "lesson": folder.name, "id": "study:" + key}
    info = {k: app.jobs[L["name"]][k] for k in ("kind", "format", "topic", "lesson", "id")}

    def work():
        from .ai import cancel
        try:
            with cancel.asking(info["id"]):  # its Cancel button: POST /api/ask/cancel {id}
                cards, _ = study.run(L["folder"], provider, model, kind, fmt, topic, n)
            job = {"state": "done", "n": len(cards), **info}
        except cancel.Cancelled:
            job = {"state": "cancelled", **info}
        except Exception as e:  # reported on the page
            job = {"state": "failed", "error": str(e)[:300], **info}
        if after and job["state"] == "done":
            try:
                after()  # before "done": the page reloads what this wrote
            except (OSError, ValueError):
                pass
        with app.lock:
            app.jobs[L["name"]] = job

    threading.Thread(target=work, daemon=True).start()
    return {"jobs": app.jobs}


def open_lesson_server(app, folder, t=None):
    """A lesson shown inside the course page: its own server (same code as `afterclass open`) on a thread of
    this process, kept until the course stops. Reuses a server that already serves it. Returns {"url"}."""
    with app.servers_lock:
        httpd, url = app.lesson_servers.get(folder, (None, None))
        if not url:
            url = running_url(folder)
            if not url:
                httpd, url = start_in_background(folder)
            app.lesson_servers[folder] = (httpd, url)
    return {"url": url + (f"#t={ui.fmt_time(t)}" if t is not None else "")}


def stop(httpd, shutdown=True):
    """Stop a server and the lesson servers its course started."""
    app = httpd.RequestHandlerClass.app
    with app.servers_lock:
        servers, app.lesson_servers = list(app.lesson_servers.values()), {}
    for lesson_httpd, _ in servers:
        if lesson_httpd is not None:
            lesson_httpd.shutdown()
            lesson_httpd.server_close()
    if shutdown:
        httpd.shutdown()
    httpd.server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}"
    app: App = None

    def log_message(self, *args):  # quiet; errors are reported as JSON
        pass

    # --- guards -------------------------------------------------------------

    def _origin_ok(self):
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in allowed:
            return False
        origin = self.headers.get("Origin")
        return origin is None or urllib.parse.urlparse(origin).netloc in allowed

    def _guard(self, api):
        if not self._origin_ok():
            self._json({"error": "forbidden"}, 403)
            return False
        if api and self.headers.get(API_HEADER) != "1":
            self._json({"error": "missing header"}, 403)
            return False
        return True

    # --- responses ----------------------------------------------------------

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _file(self, path):
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if m and size:
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            elif m.group(2):  # suffix range: the last N bytes
                start = max(size - int(m.group(2)), 0)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the browser cancelled (seeking)

    def _static(self, urlpath):
        if urlpath in ("/", "/settings") and (self.app.folder is None or urlpath == "/settings"):
            from .steps.render import icon_uri

            page = files("afterclass").joinpath("web/settings.html").read_text(encoding="utf-8").replace("__ICON__", icon_uri()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        if self.app.folder is None:
            return self._json({"error": "not found"}, 404)
        if self.app.course is not None:  # the course page, always fresh; the lessons open in their own servers
            if urlpath not in ("/", "/index.html"):
                media = self._course_media(urlpath)  # a lesson's video, for the study views' inline player
                return self._file(media) if media else self._json({"error": "not found"}, 404)
            page = self.app.course.page().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(page)
            return
        rel = posixpath.normpath(urllib.parse.unquote(urlpath)).lstrip("/") or "index.html"
        if rel.startswith("..") or "/../" in f"/{rel}/" or rel.split("/")[0] in ("notes",):
            return self._json({"error": "not found"}, 404)
        path = self.app.folder / rel  # symlinks inside the folder (e.g. --link media) are followed
        if not path.is_file():
            return self._json({"error": "not found"}, 404)
        self._file(path)

    def _study_api(self, method, path):
        """The lesson page's Study tab."""
        from .steps import study
        from .steps.render import refresh

        app = self.app
        if path == "/api/study" and method == "GET":
            return self._json(lesson_study(app))
        if path == "/api/study" and method == "POST":
            r = start_study(app, app.folder, app.lesson(), self._body(), after=lambda: refresh(app.folder))
            return self._json(r if r.get("needs_confirm") else lesson_study(app))
        if path == "/api/study/explain" and method == "POST":
            lesson = {**app.lesson(), "speaker_corrections": read_json(app.notes_path, {})}
            return self._json(explain_payload(app, app.folder, lesson, self._body()))
        if path == "/api/study/progress" and method == "PUT":
            with app.lock:
                progress, forget = study.progress_body(self._body())
                return self._json({"progress": study.save_progress(app.folder, progress, forget)})
        return self._json({"error": "not found"}, 404)

    def _course_media(self, urlpath):
        """A lesson's video (/<lesson folder>/media/<file>) or slide image (/<lesson>/slides|deck/<file>.jpg|png)
        in this course, or None. Nothing else of the lessons is served."""
        from .course import lessons_in

        parts = urllib.parse.unquote(urlpath).lstrip("/").split("/")
        if len(parts) != 3 or parts[1] not in ("media", "slides", "deck") or parts[2] in ("", ".", ".."):
            return None
        if parts[1] != "media" and not parts[2].lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            return None
        lesson = next((f for f in lessons_in(self.app.folder) if f.name == parts[0]), None)
        if lesson is None:
            return None
        path = lesson / parts[1] / parts[2]  # a symlinked video (--link) is followed, like `afterclass open` does
        return path if path.is_file() else None

    def _course_api(self, method, path):
        from .steps import study

        app = self.app
        if path == "/api/course" and method == "GET":
            return self._json(app.course.payload())
        if path == "/api/course/ask" and method == "POST":
            return self._json(course_ask_payload(app, self._body()))
        if path == "/api/course/chat" and method == "DELETE":
            with app.lock:
                atomic_write(app.course.chat_path, "[]")
            return self._json({"ok": True})
        if path == "/api/course/progress" and method == "PUT":
            progress, forget = study.progress_body(self._body())
            with app.lock:
                return self._json({"progress": app.course.save_progress(progress, forget)})
        if path == "/api/course/study" and method == "POST":
            return self._json(study_payload(app, self._body()))
        if path == "/api/course/explain" and method == "POST":
            body = self._body()
            folder = Path(course_lesson(app, body)["folder"])
            lesson = {**read_json(folder / "data" / "lesson.json", {}),
                      "speaker_corrections": read_json(folder / "notes" / "notes.json", {})}
            return self._json(explain_payload(app, folder, lesson, body))
        if path == "/api/course/jobs" and method == "GET":
            return self._json({"jobs": app.jobs})
        if path == "/api/course/open" and method == "POST":
            body = self._body()
            t = body.get("t")
            t = float(t) if isinstance(t, (int, float)) else None
            return self._json(open_lesson_server(app, course_lesson(app, body)["folder"], t))
        return self._json({"error": "not found"}, 404)

    # --- routing ------------------------------------------------------------

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        api = url.path.startswith("/api/")
        if not self._guard(api):
            return
        if not api:
            return self._static(url.path)
        self._api("GET", url.path)

    def do_PUT(self):
        self._api_entry("PUT")

    def do_POST(self):
        self._api_entry("POST")

    def do_DELETE(self):
        self._api_entry("DELETE")

    def do_OPTIONS(self):  # never approve cross-origin requests
        self.send_response(403)
        self.end_headers()

    def _api_entry(self, method):
        url = urllib.parse.urlparse(self.path)
        if not url.path.startswith("/api/"):
            return self._json({"error": "not found"}, 404)
        if self._guard(True):
            self._api(method, url.path)

    def _api(self, method, path):
        app = self.app
        try:
            if path == "/api/who" and method == "GET":  # lets a second `afterclass open` reuse this server
                return self._json({"app": APP_NAME, "folder": str(app.folder) if app.folder else None})
            if path == "/api/state" and method == "GET":
                from .setup_ai import apps_brief

                data = {"settings": config.load(), "providers": providers_status(), "local_apps": apps_brief(),
                        "server": True}
                if app.course is not None:
                    data["progress"] = app.course.progress()
                    data["chat"] = read_json(app.course.chat_path, [])
                    data["jobs"] = app.jobs
                elif app.folder:
                    data["notes"] = read_json(app.notes_path, {})
                    data["chat"] = read_json(app.chat_path, [])
                return self._json(data)
            if path == "/api/notes" and method == "PUT" and app.folder and app.course is None:
                notes = clean_notes(self._body())
                with app.lock:
                    atomic_write(app.notes_path, json.dumps(notes, ensure_ascii=False, indent=1))
                    learn_voices(app.folder, notes)
                return self._json({"ok": True})
            if path == "/api/chat" and method == "DELETE" and app.folder and app.course is None:
                with app.lock:
                    atomic_write(app.chat_path, "[]")
                return self._json({"ok": True})
            if path == "/api/models" and method == "GET":
                return self._json(model_options())
            if path == "/api/settings" and method == "GET":
                return self._json(settings_payload())
            if path == "/api/settings" and method == "PUT":
                cfg = config.load()
                for k, v in self._body().items():
                    cfg[k] = config.coerce(k, v)
                config.save(cfg)
                return self._json(settings_payload())
            if path == "/api/voices/rename" and method == "POST":  # a known person, in all their lessons
                from . import voices

                body = self._body()
                old, new = str(body.get("old") or "").strip(), str(body.get("new") or "").strip()[:60]
                if body.get("dry_run"):
                    return self._json({"lessons": len(voices.lessons_of(old, exclude=app.folder)) if old else 0})
                if not old or not new:
                    raise ValueError("old and new name needed")
                with app.lock:
                    return self._json({"lessons": voices.rename(old, new)})
            if path == "/api/voices/forget" and method == "POST":
                from . import voices

                name = self._body().get("name")
                voices.forget(str(name) if name else None)  # no name: everyone
                return self._json(settings_payload())
            if path.startswith("/api/keys/") and method in ("POST", "DELETE"):
                provider = path.rsplit("/", 1)[-1]
                if provider not in config.KEY_ENV:
                    return self._json({"error": "unknown provider"}, 404)
                if method == "DELETE":
                    config.delete_secret(provider)
                else:
                    key = str(self._body().get("key", "")).strip()
                    if not key:
                        raise ValueError("empty key")
                    config.set_secret(provider, key)
                return self._json(settings_payload())  # masked only, never the key itself
            if path in ("/api/local/start", "/api/local/stop") and method == "POST":
                from .setup_ai import start_server, stop_server

                which = self._body().get("app") or None
                result = start_server(which) if path.endswith("start") else stop_server(which)
                from .ai.registry import PROVIDERS

                PROVIDERS["local"]._checked = 0  # look again now, not in a few seconds
                return self._json({**result, "providers": providers_status()})
            if path == "/api/ask/cancel" and method == "POST":
                from .ai.cancel import cancel

                return self._json({"stopped": cancel(str(self._body().get("id") or ""))})
            if path.startswith("/api/course") and app.course is not None:
                return self._course_api(method, path)
            if path == "/api/ask" and method == "POST" and app.folder and app.course is None:
                return self._json(ask_payload(app, self._body()))
            if path.startswith("/api/study") and app.folder and app.course is None:
                return self._study_api(method, path)
            if path.startswith("/api/speakers/") and method == "POST" and app.folder and app.course is None:
                return self._json(speakers_payload(app, path.rsplit("/", 1)[-1], self._body()))
            return self._json({"error": "not found"}, 404)
        except PermissionError as e:
            return self._json({"error": str(e)}, 403)
        except (ValueError, KeyError) as e:
            return self._json({"error": str(e)}, 400)
        except AfterclassError as e:
            return self._json({"error": str(e)}, 502)


def free_port(start=BASE_PORT, tries=50):
    for port in range(start, start + tries):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def make_server(folder=None, port=None):
    app = App(folder)
    if app.course is not None:
        try:
            app.course.write_page()  # the folder's index.html (for file://) shows the current lessons
        except OSError as e:
            ui.warn(f"couldn't write the course page into the folder: {e}")
    elif folder is not None:
        from .steps.render import refresh

        try:
            refresh(Path(folder))  # a lesson built by an older afterclass gets the current page
        except (OSError, ValueError) as e:
            ui.warn(f"kept the old page, couldn't refresh it: {e}")
    handler = type("AfterclassHandler", (Handler,), {"app": app})
    try:
        return ThreadingHTTPServer(("127.0.0.1", port if port is not None else free_port()), handler)
    except OSError:
        raise AfterclassError(f"port {port} is already in use (another `{APP_NAME} open` or `{APP_NAME} settings`?). "
                         "Leave out --port to use the next free one.")


def running_url(folder, start=BASE_PORT, tries=50):
    """The page URL of a `afterclass open` already serving this folder, if there is one."""
    import urllib.request

    for port in range(start, start + tries):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/who", headers={API_HEADER: "1"})
        try:
            with urllib.request.urlopen(req, timeout=0.5) as r:
                if json.load(r).get("folder") == str(folder):
                    return f"http://127.0.0.1:{port}/index.html"
        except Exception:
            continue
    return None


def lesson_folder(folder):
    """The resolved lesson folder, or AfterclassError if it isn't one."""
    folder = Path(folder).expanduser().resolve()
    if not (folder / "index.html").exists() or not (folder / "data" / "lesson.json").exists():
        raise AfterclassError(f"{folder} is not a {APP_NAME} lesson folder (no index.html / data/lesson.json)")
    return folder


def page_folder(folder):
    """A lesson folder or a course folder (a module's AfterClass folder with its lessons), resolved."""
    from .course import is_course

    path = Path(folder).expanduser().resolve()
    return path if is_course(path) else lesson_folder(path)


def start_in_background(folder=None):
    """Serve on a daemon thread (the Mac app's windows). Returns (server, page URL)."""
    from .setup_ai import autostart

    httpd = make_server(folder)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    autostart()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/" + ("index.html" if folder else "")


def serve(folder=None, port=None, browser=True, alone=False):
    """alone: a lesson of a course opens on its own instead of inside its course."""
    jump = ""
    if folder is not None:
        folder = page_folder(folder)
        from .course import course_of

        found = None if alone else course_of(folder)
        if found:
            ui.info(f"{folder.name} is part of the course in {found[0]}: opening it there (--alone: just the lesson)")
            folder, jump = found[0], f"#L{found[1] + 1}"
        url = running_url(folder) if port is None else None
        if url:
            ui.info(f"already open: {url}")
            if browser:
                subprocess.run(["open", url + jump])
            return 0
    httpd = make_server(folder, port)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/" + ("index.html" if folder else "")
    what = ("the course " if httpd.RequestHandlerClass.app.course else "the lesson ") + str(folder) if folder else "the settings"
    ui.title(f"{APP_NAME} is serving {what}")
    ui.info(f"open: {url}")
    ui.explain("Only this Mac can reach it. Notes are saved in the lesson's notes/ folder"
               + (", the course's Ask history in .afterclass-course/" if httpd.RequestHandlerClass.app.course else "") + ". Ctrl+C to stop.")
    from .setup_ai import autostart

    autostart()
    if browser:
        subprocess.run(["open", url + jump])
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
        ui.info("stopped")
    finally:
        stop(httpd, shutdown=False)
    return 0


def folder_from_url(url):
    """afterclass://open?folder=/path/to/lesson → Path (the "Open in afterclass" button of a page opened as a file)."""
    u = urllib.parse.urlparse(url)
    folder = urllib.parse.parse_qs(u.query).get("folder", [""])[0]
    if u.scheme not in (APP_NAME, OLD_NAME) or u.netloc != "open" or not folder.startswith("/"):
        raise AfterclassError(f"not a {APP_NAME} link: {url}")
    return Path(folder)


def open_url(url):
    """Started by the Mac app's link helper, without a terminal: report problems as a notification."""
    try:
        return serve(folder_from_url(url))
    except AfterclassError as e:
        ui.notify(f"{DISPLAY_NAME}: can't open the lesson", str(e), sound="Basso")
        raise


def serve_main(argv):
    if argv[0] == "open-url":
        return open_url(argv[1] if len(argv) > 1 else "")
    p = argparse.ArgumentParser(prog=f"{APP_NAME} {argv[0]}")
    if argv[0] in ("open", "course"):
        p.description = ("Open a lesson page with notes saved in its folder, settings and Ask. A folder with several "
                         "lessons (e.g. <module>/AfterClass) opens the course page: search, Ask, dictionary and study "
                         "cards across all its lessons.")
        p.add_argument("folder", type=Path, help="a lesson folder, or a folder of lessons (the course)")
        p.add_argument("--alone", action="store_true", help="a lesson of a course: open just the lesson, not its course")
    else:
        p.description = "Open the global settings page."
    p.add_argument("--port", type=int, help=f"port (default: the first free one from {BASE_PORT})")
    p.add_argument("--no-browser", action="store_true", help="don't open the browser")
    a = p.parse_args(argv[1:])
    return serve(getattr(a, "folder", None), a.port, not a.no_browser, getattr(a, "alone", False))
