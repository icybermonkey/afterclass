"""Ask the lesson: offline search (BM25) over the transcript, slides and glossary, plus an optional
LLM answer that cites moments of the video. Questions beyond the lesson go online only on request."""

import math
import re
from collections import Counter

from .ai.schema import AskAnswer, ExplainAnswer, json_schema
from .steps.speakers import corrections, display_name, resolve
from .ui import AfterclassError, fmt_time

STOP = set("""a an and are as at be but by can do does for from how i in is it its me my of on or so that the
their them then there these they this to up us was we what when where which who why will with you your
der die das und ist ein eine einer zu den dem des im in mit von für auf nicht sich wir ich es wie was wo
wann warum
start started starting begin begins talk talks talking talked discuss discussed discussing explain explained
mention mentioned speak speaking lecture lesson part about please tell show find
anfangen beginnen sprechen reden erklären erklärt erkläre zeig zeige thema""".split())  # question phrasing
WORD = re.compile(r"[a-zA-Zäöüß0-9][a-zA-Zäöüß0-9\-_]*")

ASK_SYSTEM = """You help a student with one recorded lecture, using the lecture passages you are given
(transcript with times, slide text, glossary). Think about what the student wants, then answer in your own
words in 2-6 sentences, in the language of the question. Never answer with timestamps only:
- "Where/when is X discussed?": say when it starts and summarize what is said about X there.
- "What is X / explain X": explain it the way the lecture does, with its examples.
Put the start time (seconds) of the single most relevant passage into main_time and the times of other
passages you used into sources. If the passages do not answer the question, say so in one sentence,
set in_lesson to false and main_time to -1; never invent lecture content."""

GENERAL_SYSTEM = """You help a student with one recorded lecture. The lecture does not fully answer the
question, so answer from your general knowledge in 2-6 sentences, clearly marked as going beyond the lecture.
Relate it to the lecture passages where that helps: main_time = the most related passage (or -1),
sources = other related passages. Set in_lesson to false."""

WEB_SYSTEM = GENERAL_SYSTEM + " You may search the web; name your sources briefly in the answer."


SUFFIXES = ("ing", "ed", "es", "s", "e")  # graded/grading/grade -> grad (same rule in the page's search)


def stem(w):
    for suf in SUFFIXES:
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def words(text):
    return [stem(w) for w in (m.lower() for m in WORD.findall(text or "")) if w not in STOP and len(w) > 1]


def passages(lesson):
    """Searchable pieces: transcript paragraphs, slide texts, glossary entries."""
    corr = corrections(lesson.get("speaker_corrections") or {})
    out = []
    for c in lesson.get("cards", []):
        if c.get("kind") == "break":
            continue
        para = None
        for s in c.get("segments", []):
            who = resolve(s.get("speaker", ""), s["start"], corr)
            if para is None or s.get("para") or who != para["speaker"]:
                para = {"kind": "speech", "card": c["id"], "t": s["start"], "speaker": who, "text": s["text"]}
                out.append(para)
            else:
                para["text"] += " " + s["text"]
        slide = " ".join(x for x in (c.get("quick_title"), c.get("title"), c.get("text")) if x)
        if slide.strip():
            out.append({"kind": "slide", "card": c["id"], "t": c.get("start") or 0, "text": slide[:800]})
    starts = {c["id"]: c.get("start") or 0 for c in lesson.get("cards", [])}
    for g in (lesson.get("ai") or {}).get("glossary", []):
        out.append({"kind": "glossary", "card": g.get("card", 0), "t": starts.get(g.get("card"), 0),
                    "text": f"{g['term']}: {g['definition']}"})
    return out


class Index:
    """Plain BM25, no dependencies."""

    def __init__(self, items, k1=1.4, b=0.75):
        self.items, self.k1, self.b = items, k1, b
        self.docs = [Counter(words(p["text"])) for p in items]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lens) / max(len(self.lens), 1)
        df = Counter(w for d in self.docs for w in d)
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def search(self, query, k=8):
        q = list(dict.fromkeys(words(query)))
        scored = []
        for i, d in enumerate(self.docs):
            s, matched = 0.0, 0
            for w in q:
                if w in d:
                    matched += 1
                    tf = d[w]
                    s += self.idf[w] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg))
            if s > 0:
                s *= (matched / len(q)) ** 2  # passages with all the question's terms beat a lucky single word
                kind = self.items[i]["kind"]
                s *= 1.3 if kind == "slide" else 1.2 if kind == "glossary" else 1.0
                scored.append((s, i))
        scored.sort(reverse=True)
        return [{**self.items[i], "score": round(s, 2)} for s, i in scored[:k]]


ASKS_FOR_START = re.compile(r"\b(start|begin|first|introduc|anfang|beginn|zuerst|erstmal)", re.I)


def first_mention(index, query):
    """The moment to jump to: for "where do we start talking about X" the earliest strong hit,
    otherwise the best one. Works without any model."""
    hits = index.search(query, k=20)
    if not hits:
        return None
    if not ASKS_FOR_START.search(query):
        return hits[0]
    best = hits[0]["score"]
    strong = [h for h in hits if h["score"] >= 0.6 * best]
    return min(strong, key=lambda h: h["t"])


def speaker_label(lesson, sid):
    """The speaker's name: renamed on the page, else from the build, else Lecturer / Speaker X."""
    corr = corrections(lesson.get("speaker_corrections") or {})
    return display_name(sid, corr, lesson.get("speakers"), lesson.get("speaker_mode", "lecture"))


def context_for(lesson, index, question, t=None, k=8):
    hits = index.search(question, k=k)
    if t is not None:  # what is on screen right now, for questions like "explain this"
        near = [p for p in index.items if p["kind"] == "speech" and abs(p["t"] - t) <= 60]
        hits = hits + [p for p in near[:3] if p not in hits]
    lines = []
    for p in sorted(hits[:k + 6], key=lambda p: p["t"]):
        who = speaker_label(lesson, p.get("speaker"))
        label = {"slide": "SLIDE", "glossary": "GLOSSARY"}.get(p["kind"], who or "SPEECH")
        lines.append(f"[{p['t']:.0f}s = {fmt_time(p['t'])} | {label}] {p['text']}")
    chapters = "\n".join(f"- {c['title']}" for c in lesson.get("chapters", []))
    kind = "Discussion" if lesson.get("speaker_mode") == "discussion" else "Lecture"
    return hits, f"{kind}: {lesson.get('title')}\nChapters:\n{chapters}\n\nPassages:\n" + "\n".join(lines)


def answer(lesson, question, provider=None, model="", t=None, mode="lesson"):
    """mode: lesson (only lecture material) | general (general knowledge) | web (may search the web)."""
    index = Index(passages(lesson))
    hits, ctx = context_for(lesson, index, question, t)
    first = first_mention(index, question)

    def source(t_):
        """A time plus the passage text that starts there (for the grey, expandable sources)."""
        near = min(index.items, key=lambda p: abs(p["t"] - t_), default=None)
        text = near["text"][:200] if near and abs(near["t"] - t_) <= 5 else ""
        return {"t": round(t_, 1), "text": text}

    if provider is None:  # no model: the best moment and the search hits, said honestly
        main = first["t"] if first else None
        return {"answer": "", "main_time": main, "in_lesson": bool(hits), "provider": None,
                "sources": [source(h["t"]) for h in hits[:6] if h["t"] != main]}
    system = {"lesson": ASK_SYSTEM, "general": GENERAL_SYSTEM, "web": WEB_SYSTEM}[mode]
    prompt = f"{ctx}\n\nQuestion: {question}"
    if first and ASKS_FOR_START.search(question):
        prompt += f"\n(Search hint: the topic first appears at {first['t']:.0f}s = {fmt_time(first['t'])}.)"
    if t is not None:
        prompt += (f"\n(The student is watching {fmt_time(t)}. Use that only if the question says "
                   "'this', 'here' or 'now'.)")
    kwargs = {"web": True} if mode == "web" else {}
    data, usage = provider.run(system, prompt, json_schema(AskAnswer), model, **kwargs)
    try:
        result = AskAnswer.model_validate(data)
    except Exception:
        raise AfterclassError("the model's answer did not have the expected format")
    duration = lesson.get("duration") or 1e9
    main = result.main_time if 0 <= result.main_time <= duration else (first["t"] if first and result.in_lesson else None)
    extra = [] if main is None else [main]
    if main is not None and first and ASKS_FOR_START.search(question) and first["t"] < main - 30:
        main = first["t"]  # "where do we start…": the search knows the earliest strong match better
    times = sorted({round(x, 1) for x in [*result.sources, *extra] if 0 <= x <= duration and abs(x - main) > 2}
                   if main is not None else {round(x, 1) for x in result.sources if 0 <= x <= duration})
    return {"answer": result.answer, "main_time": round(main, 1) if main is not None else None,
            "sources": [source(x) for x in times[:6]], "in_lesson": result.in_lesson and mode == "lesson",
            "provider": provider.name, "model": usage.model or model}


# --- explaining a study card or a multiple-choice question ------------------------------------------

EXPLAIN_SYSTEM = """You are a patient tutor. A student is studying one recorded lecture with flash cards and
multiple-choice questions written from it. You get the lecture passages around the item (transcript with
times, slide text, glossary), the item itself with the correct answer, what the student answered, and the
conversation so far. Answer the student's last message.

For the first explanation of a multiple-choice question: only the options marked "(MISTAKE)", one "- " line
each with its letter, 1-2 sentences why it is right or wrong the way the lecture
explains it (with the time, e.g. "at 01:07:47"); skip the options the student got right. End with the key
idea in one sentence (never write the word MISTAKE). If the student was right, confirm why in 2-3 sentences. For a flash card: explain the answer and how it connects to the lecture; if the student says what
they thought, say what was right or missing in it. Follow-up questions: answer them directly.

Ground everything in the passages and say where it comes from ("the slide on X", "the lecturer's example of
Y"). Put the start time (seconds) of the best passage into main_time and others you used into sources. If the
passages don't cover something, say so and answer from general knowledge, marked as such, and set in_lesson
to false. If the stored answer itself looks wrong given the lecture, say so plainly. Never invent lecture
content. Be brief: at most about 150 words, no repetition. Answer in the language of the item, plain text,
no markdown headings."""

LETTERS = "ABCD"


def item_text(item, given):
    """The item, the correct answer and the student's answer, as the model reads it."""
    if item.get("options") is None:  # a flash card
        out = f"FLASH CARD\nQuestion: {item['q']}\nAnswer: {item['a']}"
        thought = str((given or {}).get("thought") or "").strip()[:1000]
        return out + (f"\nWhat the student thought: {thought}" if thought else "\n(The student only revealed the answer.)")
    fmt = item.get("format", "single")
    right = set(item.get("answers") or [])
    given = given or {}
    chosen = {str(x) for x in given.get("chosen") or []}
    marked = {str(k): v for k, v in (given.get("tf") or {}).items() if isinstance(v, bool)}
    if fmt == "order":  # put the steps in order: the right order, and the student's
        placed = [str(x) for x in given.get("order") or []]
        lines = ["ORDERING QUESTION (put the steps in the right order)", f"Question: {item['q']}", "Correct order:"]
        lines += [f"{k + 1}. {o}" for k, o in enumerate(item["options"])]
        lines.append("The student's order:")
        wrong = 0
        for k, o in enumerate(placed):
            ok = k < len(item["options"]) and item["options"][k] == o
            wrong += not ok
            lines.append(f"{k + 1}. {o}{'' if ok else ' (MISTAKE: wrong place)'}")
        lines.append(f"{wrong} step(s) in the wrong place." if wrong else "The student's order is correct.")
        if item.get("why"):
            lines.append(f"Stored explanation: {item['why']}")
        return "\n".join(lines)
    kind = {"single": "exactly one option is correct", "multi": "one or more options are correct",
            "kprim": "each statement is true or false"}.get(fmt, "")
    lines = [f"MULTIPLE-CHOICE QUESTION ({kind})", f"Question: {item['q']}"]
    wrong = 0
    for k, o in enumerate(item["options"]):
        if fmt == "kprim":
            said = marked.get(o)
            ok = said is (k in right)
            student = "not answered" if said is None else f"student said {'true' if said else 'false'}"
            lines.append(f"{k + 1}. {o} -> {'TRUE' if k in right else 'FALSE'}; {student}{'' if ok else ' (MISTAKE)'}")
        else:
            picked = o in chosen
            ok = picked == (k in right)
            lines.append(f"{LETTERS[k]}) {o} -> {'CORRECT' if k in right else 'incorrect'}; "
                         f"{'student chose it' if picked else 'student did not choose it'}{'' if ok else ' (MISTAKE)'}")
        wrong += not ok
    lines.append(f"The student made {wrong} mistake(s)." if wrong else "The student answered everything correctly.")
    if item.get("why"):
        lines.append(f"Stored explanation: {item['why']}")
    return "\n".join(lines)


def explain_context(lesson, item, k=8):
    """Lecture passages for an item: the moment it points at (and the slide shown then), plus search hits."""
    index = Index(passages(lesson))
    t = float(item.get("t") or 0)
    query = " ".join([item["q"], item.get("a", ""), *(item.get("options") or [])])
    hits = index.search(query, k=k)
    near = [p for p in index.items if p["kind"] == "speech" and t - 20 <= p["t"] <= t + 150][:6]
    slide = [p for p in index.items if p["kind"] == "slide" and p["t"] <= t + 1]
    chosen = hits + [p for p in near + slide[-1:] if p not in hits]
    lines = []
    for p in sorted(chosen, key=lambda p: p["t"]):
        label = {"slide": "SLIDE", "glossary": "GLOSSARY"}.get(p["kind"]) or speaker_label(lesson, p.get("speaker")) or "SPEECH"
        lines.append(f"[{p['t']:.0f}s = {fmt_time(p['t'])} | {label}] {p['text']}")
    chapters = "\n".join(f"- {c['title']}" for c in lesson.get("chapters", []))
    return chosen, (f"Lecture: {lesson.get('title')}\nChapters:\n{chapters}\n\nThe item points at "
                   f"{t:.0f}s = {fmt_time(t)}.\n\nPassages:\n" + "\n".join(lines))


def clean_chat(chat, limit=12):
    """The conversation so far from the page: [{role: student|tutor, text}], the last few turns."""
    out = []
    for m in chat if isinstance(chat, list) else []:
        if isinstance(m, dict) and m.get("role") in ("student", "tutor") and str(m.get("text") or "").strip():
            out.append({"role": m["role"], "text": str(m["text"]).strip()[:3000]})
    return out[-limit:]


def explain(lesson, item, given, chat, message, provider, model=""):
    """Explain a study item to the student (why their answer is wrong), or answer a follow-up question.
    Returns {answer, main_time, sources: [{t, text}], in_lesson, provider, model}."""
    if provider is None:
        raise AfterclassError("no model to explain it: start a local model, or allow online answers in the settings")
    shown, ctx = explain_context(lesson, item)
    convo = "\n".join(f"{'Student' if m['role'] == 'student' else 'Tutor'}: {m['text']}" for m in clean_chat(chat))
    message = str(message or "").strip()[:2000] or (
        "Why is my answer wrong?" if item.get("options") is not None else "Explain this answer to me.")
    prompt = (f"{ctx}\n\n{item_text(item, given)}\n\n" + (f"Conversation so far:\n{convo}\n\n" if convo else "")
              + f"Student: {message}")
    data, usage = provider.run(EXPLAIN_SYSTEM, prompt, json_schema(ExplainAnswer), model, brief=True)
    try:
        result = ExplainAnswer.model_validate(data)
    except Exception:
        raise AfterclassError("the model's answer did not have the expected format")

    def near(t_):  # only moments of passages the model was shown (it may write 0 or a made-up time for "none")
        p = min(shown, key=lambda p: abs(p["t"] - t_), default=None) if t_ >= 0 else None
        return p if p is not None and abs(p["t"] - t_) <= 10 else None

    def source(t_):
        p = near(t_)
        return {"t": round(t_, 1), "text": p["text"][:200] if p else ""}

    main = result.main_time if near(result.main_time) else None
    times = sorted({round(x, 1) for x in result.sources if near(x) and (main is None or abs(x - main) > 2)})
    text = re.sub(r"\s*\((?:MISTAKE|mistake)\)", "", result.answer).strip()  # the marker from the prompt, echoed
    return {"answer": text, "main_time": round(main, 1) if main is not None else None,
            "sources": [source(x) for x in times[:6]], "in_lesson": result.in_lesson,
            "provider": provider.name, "model": usage.model or model}
