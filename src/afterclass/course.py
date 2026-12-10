"""The course: all lessons of one AfterClass folder (usually <module>/AfterClass/) studied together.

Search and Ask across every lesson, one dictionary from all glossaries, the study cards of every lesson with
a quiz, and all stars and notes. Quiz progress is kept in each lesson's notes/ (shared with the lesson page's
Study tab); the course keeps its Ask history in <folder>/.afterclass-course/ and writes <folder>/index.html
(works from file:// too).
"""

import html
import json
import re
from importlib.resources import files
from pathlib import Path

from . import ask
from .ai.schema import CourseAnswer, json_schema
from .steps import study
from .steps.ai import term_key
from .steps.speakers import corrections
from .ui import AfterclassError, fmt_time

COURSE_DIR = ".afterclass-course"
PAGE_MARK = '<meta name="afterclass-course">'

COURSE_SYSTEM = """You help a student prepare for an exam with the recorded lectures of a course, using the
passages you are given. Each passage is marked [L<n> | <seconds>s = <time> | <kind>]: lesson n, the moment in
that lesson. Answer in your own words in 2-8 sentences, in the language of the question, and say in which
lessons it comes up ("Lesson 3 explains …, lesson 5 comes back to it …"):
- "Was X mentioned / where is X discussed?": say in which lessons and what is said there; if the passages don't
  mention it, say plainly that it is not covered.
- "What is X / explain X": explain it the way the lectures do, with their examples.
Put the single most relevant passage into main (lesson number and start time) and the other passages you used
into sources. If the passages do not answer the question, say so in one sentence, set in_course to false and
main.lesson to -1; never invent lecture content."""

COURSE_GENERAL = """You help a student with the recorded lectures of a course. The lectures do not fully
answer the question, so answer from your general knowledge in 2-8 sentences, clearly marked as going beyond
the course. Relate it to the passages where that helps (main = the most related passage, lesson -1 if none;
sources = other related passages). Set in_course to false."""


def _natural(name):
    """'Module 2' before 'Module 10'."""
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", name)]


def is_lesson(folder):
    folder = Path(folder)
    return (folder / "index.html").is_file() and (folder / "data" / "lesson.json").is_file()


def lessons_in(folder):
    """The lesson folders directly inside folder, in natural order."""
    folder = Path(folder)
    try:
        subs = [p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return []
    return sorted((p for p in subs if (p / "data" / "lesson.json").is_file()), key=lambda p: _natural(p.name))


def is_course(folder):
    folder = Path(folder)
    return folder.is_dir() and not is_lesson(folder) and bool(lessons_in(folder))


def course_of(lesson):
    """(course folder, index) when a lesson folder lies in a course (its parent has lessons), else None."""
    lesson = Path(lesson).resolve()
    if not is_lesson(lesson) or not is_course(lesson.parent):
        return None
    names = [p.name for p in lessons_in(lesson.parent)]
    # a lesson alone in its folder is just a lesson
    return (lesson.parent, names.index(lesson.name)) if len(names) > 1 and lesson.name in names else None


def course_folder(folder):
    """The resolved course folder, or AfterclassError if it isn't one."""
    folder = Path(folder).expanduser().resolve()
    if not is_course(folder):
        raise AfterclassError(f"{folder} has no lesson folders (expected e.g. <module>/AfterClass/ with one folder "
                              "per lesson)")
    return folder


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


card_id = study.card_id
clean_progress = study.clean_progress


class Course:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._sig, self._list, self._index = None, [], None

    @property
    def title(self):
        """The module's name: the parent of an 'AfterClass' folder, else the folder itself."""
        name = self.folder.name
        return self.folder.parent.name if name.lower() in ("afterclass", "afterclasses", "lessons") else name

    @property
    def data_dir(self):
        return self.folder / COURSE_DIR

    def _signature(self):
        sig = []
        for f in lessons_in(self.folder):
            for p in (f / "data" / "lesson.json", f / "notes" / "notes.json", f / "data" / study.STUDY_FILE,
                      f / "data" / study.QUIZ_FILE):
                try:
                    sig.append((str(p), p.stat().st_mtime))
                except OSError:
                    sig.append((str(p), None))
        return tuple(sig)

    def lessons(self):
        """[{name, folder, lesson, notes, study, title}], re-read when a lesson's files change."""
        sig = self._signature()
        if self._sig == sig:
            return self._list
        out = []
        for f in lessons_in(self.folder):
            lesson = _read(f / "data" / "lesson.json", None)
            if not isinstance(lesson, dict):
                continue
            notes = _read(f / "notes" / "notes.json", {})
            notes = notes if isinstance(notes, dict) else {}
            lesson["speaker_corrections"] = corrections(notes)
            title = notes.get("title") or (lesson.get("ai") or {}).get("title") or lesson.get("title") or f.name
            out.append({"name": f.name, "folder": f, "lesson": lesson, "notes": notes, "title": title,
                        "study": study.load(f), "quiz": study.load(f, "quiz")})
        self._sig, self._list, self._index = sig, out, None
        return out

    # --- search -------------------------------------------------------------

    def passages(self):
        """Every searchable piece of every lesson (transcript, slides, glossary, your notes), with its lesson."""
        out = []
        for i, L in enumerate(self.lessons()):
            for p in ask.passages(L["lesson"]):
                out.append({**p, "lesson": i})
            starts = {str(c["id"]): c.get("start") or 0 for c in L["lesson"].get("cards", [])}
            for cid, text in (L["notes"].get("notes") or {}).items():
                if isinstance(text, str) and text.strip() and cid in starts:
                    out.append({"kind": "note", "card": int(cid), "t": starts[cid], "text": text.strip(), "lesson": i})
        return out

    def index(self):
        self.lessons()
        if self._index is None:
            self._index = ask.Index(self.passages())
        return self._index

    def search(self, query, k=40):
        return self.index().search(query, k=k)

    # --- dictionary ---------------------------------------------------------

    def dictionary(self):
        """All glossaries merged A-Z: [{term, defs: [{lesson, text, t}], hits: [{lesson, n, times}]}].
        hits are every passage (transcript or slide) that names the term, in every lesson."""
        lessons = self.lessons()
        entries = {}
        for i, L in enumerate(lessons):
            starts = {c["id"]: c.get("start") or 0 for c in L["lesson"].get("cards", [])}
            for g in (L["lesson"].get("ai") or {}).get("glossary", []):
                if not g.get("term"):
                    continue
                e = entries.setdefault(term_key(g["term"]), {"term": g["term"].strip(), "defs": [], "hits": []})
                e["defs"].append({"lesson": i, "text": g.get("definition", ""), "t": starts.get(g.get("card"), 0)})
        texts = [(p["lesson"], p["t"], p["text"].lower()) for p in self.index().items if p["kind"] in ("speech", "slide")]
        for e in entries.values():
            pattern = _term_pattern(e["term"])
            per = {}
            for li, t, text in texts:
                if pattern.search(text):
                    per.setdefault(li, []).append(t)
            e["hits"] = [{"lesson": li, "n": len(ts), "times": sorted(set(ts))[:12]} for li, ts in sorted(per.items())]
        return sorted(entries.values(), key=lambda e: e["term"].lower())

    # --- study cards and notes ----------------------------------------------

    def cards(self):
        out = []
        for i, L in enumerate(self.lessons()):
            for c in (L["study"] or {}).get("cards", []):
                out.append({"id": card_id(L["name"], c["q"]), "lesson": i, "q": c["q"], "a": c["a"],
                            "t": c.get("t") or 0, "kind": c.get("kind", "concept")})
        return out

    def quiz(self):
        """The multiple-choice questions of every lesson."""
        out = []
        for i, L in enumerate(self.lessons()):
            out += [{**x, "lesson": i} for x in study.quiz_for(L["folder"])] if L["quiz"] else []
        return out

    def notes(self):
        """Your stars and notes of every lesson, in lesson and time order."""
        out = []
        for i, L in enumerate(self.lessons()):
            stars, notes = L["notes"].get("stars") or {}, L["notes"].get("notes") or {}
            for c in L["lesson"].get("cards", []):
                cid = str(c["id"])
                if stars.get(cid) or (notes.get(cid) or "").strip():
                    out.append({"lesson": i, "card": c["id"], "t": c.get("start") or 0,
                                "title": c.get("quick_title") or c.get("title") or "", "star": bool(stars.get(cid)),
                                "note": (notes.get(cid) or "").strip(),
                                "chapter": _chapter_of(L["lesson"], c["id"])})
        return out

    # --- the page -----------------------------------------------------------

    def payload(self):
        lessons = []
        for L in self.lessons():
            les, ai = L["lesson"], L["lesson"].get("ai") or {}
            starts = {c["id"]: c.get("start") or 0 for c in les.get("cards", [])}
            st = L["study"] or {}
            lessons.append({"name": L["name"], "title": L["title"], "summary": ai.get("summary") or "",
                            "duration": les.get("duration") or 0, "has_ai": bool(ai),
                            "chapters": [{"title": ch["title"], "t": starts.get(ch["card"], 0)} for ch in les.get("chapters", [])],
                            "study": len(st.get("cards") or []),
                            "study_stale": bool(st) and st.get("input") != study.digest(les),
                            "quiz": len((L["quiz"] or {}).get("questions") or []),
                            "quiz_stale": bool(L["quiz"]) and L["quiz"].get("input") != study.digest(les),
                            "media": les.get("media") or "",
                            # [start, slide image, lecturer's PDF page]: the slide on screen at a moment
                            "slides": [[round(c.get("start") or 0, 1), c.get("image") or "", c.get("deck_image") or ""]
                                       for c in les.get("cards", []) if c.get("image") or c.get("deck_image")]})
        passages = [[p["lesson"], round(p["t"], 1), p["kind"], p["text"]] for p in self.index().items]
        return {"title": self.title, "folder": str(self.folder), "lessons": lessons, "passages": passages,
                "dictionary": self.dictionary(), "cards": self.cards(), "quiz": self.quiz(), "notes": self.notes(),
                "stop": sorted(ask.STOP)}

    def page(self):
        template = files("afterclass").joinpath("web/course.html").read_text(encoding="utf-8")
        from .steps.render import _safe, icon_uri, with_study_js

        return (with_study_js(template).replace("__TITLE__", html.escape(self.title))
                .replace("/*COURSE_DATA*/", _safe(json.dumps(self.payload(), ensure_ascii=False)))
                .replace("__ICON__", icon_uri()))

    def write_page(self):
        """Write <folder>/index.html (the course page from file://). Never overwrites a page that isn't ours.
        Returns True if it wrote."""
        out = self.folder / "index.html"
        if out.exists():
            try:
                old = out.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return False
            if PAGE_MARK not in old[:2000]:
                return False
        else:
            old = None
        page = self.page()
        if page == old:
            return False
        from .server import atomic_write

        atomic_write(out, page)
        return True

    # --- Ask ----------------------------------------------------------------

    def context(self, question, k=16):
        hits = self.search(question, k=k)
        lessons = self.lessons()
        lines = []
        for p in sorted(hits, key=lambda p: (p["lesson"], p["t"])):
            les = lessons[p["lesson"]]["lesson"]
            label = {"slide": "SLIDE", "glossary": "GLOSSARY", "note": "STUDENT NOTE"}.get(p["kind"]) or (
                ask.speaker_label(les, p.get("speaker")) or "SPEECH")
            lines.append(f"[L{p['lesson'] + 1} | {p['t']:.0f}s = {fmt_time(p['t'])} | {label}] {p['text']}")
        head = "\n".join(f"L{i + 1}: {L['title']}" for i, L in enumerate(lessons))
        return hits, f"Course: {self.title}\nLessons:\n{head}\n\nPassages:\n" + "\n".join(lines)

    def _moment(self, lesson, t):
        """A {lesson, t, text} source, or None when it isn't a real moment of the course."""
        lessons = self.lessons()
        if not (0 <= lesson < len(lessons)):
            return None
        duration = lessons[lesson]["lesson"].get("duration") or 1e9
        if not (0 <= t <= duration):
            return None
        near = [p for p in self.index().items if p["lesson"] == lesson and abs(p["t"] - t) <= 5]
        text = min(near, key=lambda p: abs(p["t"] - t))["text"][:200] if near else ""
        return {"lesson": lesson, "t": round(t, 1), "text": text}

    def answer(self, question, provider=None, model="", mode="lesson"):
        """mode: lesson (course material only) | general (general knowledge). Without a provider: the search hits."""
        hits, ctx = self.context(question)
        found = [{"lesson": h["lesson"], "t": round(h["t"], 1), "text": h["text"][:200], "kind": h["kind"]}
                 for h in hits[:12]]
        if provider is None:
            return {"answer": "", "main": found[0] if found else None, "sources": found[1:], "in_course": bool(found),
                    "provider": None}
        system = COURSE_SYSTEM if mode == "lesson" else COURSE_GENERAL
        data, usage = provider.run(system, f"{ctx}\n\nQuestion: {question}", json_schema(CourseAnswer), model)
        try:
            result = CourseAnswer.model_validate(data)
        except Exception:
            raise AfterclassError("the model's answer did not have the expected format")
        main = self._moment(result.main.lesson - 1, result.main.time) if result.main.lesson > 0 else None
        if main is None and result.in_course and found:
            main = found[0]
        seen, sources = {(main["lesson"], main["t"]) if main else None}, []
        for s in result.sources:
            m = self._moment(s.lesson - 1, s.time)
            if m and (m["lesson"], m["t"]) not in seen:
                seen.add((m["lesson"], m["t"]))
                sources.append(m)
        return {"answer": result.answer, "main": main, "sources": sources[:8],
                "in_course": result.in_course and mode == "lesson", "provider": provider.name,
                "model": usage.model or model}

    # --- the course's own files -----------------------------------------------

    @property
    def chat_path(self):
        return self.data_dir / "chat.json"

    def progress(self):
        """Quiz progress of every lesson (kept in each lesson's notes/, shared with the lesson page)."""
        out = {}
        for L in self.lessons():
            out.update(study.load_progress(L["folder"]))
        return out

    def save_progress(self, progress, forget=()):
        """Split the course's progress into its lessons and merge it there. Returns the merged progress of all."""
        progress = clean_progress(progress)
        out = {}
        for L in self.lessons():
            ids = study.item_ids(L["folder"])
            if ids:
                out |= study.save_progress(L["folder"], {k: v for k, v in progress.items() if k in ids},
                                           [k for k in forget if k in ids])
        return out


def _term_pattern(term):
    """The term (and an abbreviation in brackets, 'Three Lines of Defense (3LoD)') as whole words."""
    term = term.lower()
    names = [re.sub(r"\(.*?\)", "", term).strip()] + re.findall(r"\(([^)]+)\)", term)
    alts = []
    for n in names:
        n = n.strip()
        if len(n) < 2:
            continue
        words = [re.escape(w) for w in n.split()]
        alts.append(r"\s+".join(words[:-1] + [words[-1] + r"(?:s|es|e)?"]))  # simple plural
    return re.compile(r"(?<![\w-])(?:" + "|".join(alts) + r")(?![\w-])") if alts else re.compile(r"(?!x)x")


def _chapter_of(lesson, card):
    title = ""
    for ch in lesson.get("chapters", []):
        if ch["card"] <= card:
            title = ch["title"]
    return title
