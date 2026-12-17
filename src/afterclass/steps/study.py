"""Study material written by a model from one lesson: flash cards (a question, a short answer) and multiple-choice
questions (4 options, one correct, with an explanation).

Generated once per lesson (`afterclass study <folder>`, the course page or the lesson's Study tab) and cached in
data/study.json and data/quiz.json, each item linked to the moment of the lecture it comes from. How well you know
each one is kept in notes/study-progress.json, shared by the lesson page and the course page.
"""

import hashlib
import json
import math
import random
import re
import threading
from pathlib import Path

from pydantic import ValidationError

from ..ai.schema import MultiQuizResult, OrderResult, QuizResult, StudyResult, json_schema
from ..ui import AfterclassError, fmt_time, info
from .ai import LANG_NAMES

STUDY_FILE = "study.json"  # flash cards
QUIZ_FILE = "quiz.json"  # multiple-choice questions
PROGRESS_FILE = "study-progress.json"  # in notes/: how well you know each item (never touched by a rebuild)
KINDS = ("definition", "concept", "compare", "apply")

SYSTEM = """You write study material for a student preparing for an exam, from one recorded university
lecture. You get the lecture as numbered cards in time order; each card is one slide or screen with the slide
text and what was said. Base everything on this material only, never on outside knowledge.
The SLIDES are the main source: the lecturer hands them out and the exam is built on them. About 80% of what you
write must test something that is on a slide (source: slide); use the SPEECH for the explanation, examples and
context of that slide's point. Something only said, not on a slide (source: lecture), only when the lecturer
stresses it as important or it explains a slide.
For each item give quote: 3-12 words copied exactly from the SLIDE or SPEECH of its card where it is covered (the
spoken explanation when there is one), so the student can jump to that moment.
Write in {language}. Keep technical terms as the lecturer uses them."""

TASK = """Lesson: {title}
{summary}
{focus}Create {n} flashcards that cover the important points of {scope}, in lecture order. Mix the kinds:
- definition: "What is X?" for the key terms
- concept: why or how something works, its purpose, its parts
- compare: the difference or relation between two things the lecture contrasts
- apply: a short scenario where the student has to use what was taught
question: one clear question an exam could ask. answer: 1-4 sentences, the way the lecture explains it,
with its examples where they help. card: the id of the card where the lecture covers it.
Skip organisational talk (dates, grading, breaks).

Cards:
{cards}"""

QUIZ_FORMATS = ("single", "multi", "kprim", "order")  # one correct of 4 | any number of 4 correct | 4 statements true/false | 3-6 steps in order

QUIZ_RULES = {
    "single": """Each question has exactly 4 options and exactly ONE correct option.
question: the question. options: the 4 options as plain text, without letters. correct: the index (0-3) of the
correct option. explanation: 1-3 sentences why it is correct, the way the lecture says it.
All 4 options are about equally long (within a few words of each other) and equally specific, so the
correct one can't be spotted by its length, detail or careful wording; vary which option is the longest.""",
    "multi": """Each question has exactly 4 options, and one, two, three or all four of them are correct. How many is
given below for each question: follow it exactly, so a student can't guess from a pattern. Ask "Which of these are
correct?" or similar, never say how many.
{counts}
question: the question. options: the 4 options as plain text, without letters. correct: the indexes (0-3) of
ALL correct options. explanation: 1-3 sentences why, the way the lecture says it.
All 4 options are about equally long (within a few words of each other) and equally specific, so the
correct ones can't be spotted by their length, detail or careful wording; vary which option is the longest.""",
    "kprim": """Each question is a short stem with exactly 4 statements, and the student judges each statement true or
false according to the lecture (K-prim). Any number of them (none to all four) may be true; vary it.
question: the stem, e.g. "Which statements about X are true?". options: the 4 statements as plain text.
correct: the indexes (0-3) of the TRUE statements (an empty list if none is true). explanation: 1-3 sentences
on what is right and wrong, the way the lecture says it.""",
    "order": """Each question asks the student to put 3 to 6 steps in the right order. Only use a real sequence the lecture
teaches (stages of a model, steps of a process, the parts of a message in their order), never a list whose order
is a matter of taste. Every step must have exactly one correct place; steps are short (2-12 words) and about
equally long, so the order can't be guessed from the wording.
question: what to put in order (you may set it in a short scenario). steps: the steps IN THE CORRECT ORDER, plain
text without numbers. explanation: 1-3 sentences why this is the order, the way the lecture says it.""",
}

QUIZ_TASK = """Lesson: {title}
{summary}
Create {n} multiple-choice exam questions that cover the important points of {scope}, in lecture order.
{focus}{rules}
- the wrong options are plausible: terms, numbers or ideas from the same lecture that a student could confuse
- all options are about equally long and specific; no "all of the above", "none of the above" or jokes
- mix recall (what is X), understanding (why / which is true) and application (a short scenario)
card: the id of the card where the lecture covers it. Skip organisational talk (dates, grading, breaks).

Cards:
{cards}"""

def card_lines(lesson, cards=None):
    """The lecture as text for the prompt (from data/lesson.json)."""
    lines = []
    for c in cards if cards is not None else lesson.get("cards", []):
        if c.get("kind") == "break":
            continue
        title = c.get("quick_title") or c.get("title") or ""
        lines.append(f"[card {c['id']} | {fmt_time(c.get('start') or 0)}] {title}".rstrip())
        if c.get("text") and c.get("kind") == "slide":
            lines.append("SLIDE: " + " ".join(c["text"].split())[:1500])
        speech = " ".join(s["text"] for s in c.get("segments", []))
        if speech:
            lines.append("SPEECH: " + speech)
    return lines


def digest(lesson):
    """Content fingerprint (transcript + slide text), the same one the AI step keeps in data/ai.json."""
    content = ("\n".join(s["text"] for c in lesson.get("cards", []) for s in c.get("segments", []))
               + "".join(c.get("text") or "" for c in lesson.get("cards", [])))
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def _split(lesson, limit):
    """The cards in parts that fit the model's context (one part when it fits or the limit is unknown)."""
    cards = [c for c in lesson.get("cards", []) if c.get("kind") != "break"]
    if not limit:
        return [cards]
    budget = max(limit - 5000, 2000) * 3  # characters of cards per part
    sizes = [sum(len(x) for x in card_lines(lesson, [c])) for c in cards]
    n = max(math.ceil(sum(sizes) / budget), 1)
    target = sum(sizes) / n
    parts, current, size = [], [], 0
    for c, s in zip(cards, sizes):
        if current and (size + s > budget or size >= target):
            parts.append(current)
            current, size = [], 0
        current.append(c)
        size += s
    return parts + ([current] if current else [])


def _counts(n):
    """How many options are correct in each of n several-correct questions: 1-4 equally often, in random order
    (left to themselves, models make most of them have 3)."""
    counts = [1 + k % 4 for k in range(n)]
    random.shuffle(counts)
    return "Correct options per question, in order: " + ", ".join(f"Q{k + 1}: {c}" for k, c in enumerate(counts))


CLAUDE_ALIASES = ("opus", "sonnet", "haiku", "fable")  # model names Claude Code understands


def _fits(provider, model):
    """A Claude Code alias only for Claude Code, a claude-* id only for Claude (API or Code), other names only
    for local models: a setting meant for one provider never reaches another."""
    m = model.lower()
    claude = m in CLAUDE_ALIASES or m.startswith("claude-")
    if provider.name == "claude-code":
        return claude
    if provider.name == "claude":
        return m.startswith("claude-")
    return not claude


def choose(cfg, kind, ai=None, ai_model=None):
    """(provider, model) that writes flash cards (kind cards) or questions (kind quiz): --ai / --ai-model when
    given, else the study settings (study_provider, study_model / quiz_model), else the general AI setting."""
    from ..ai import registry

    own = not ai and bool(cfg["study_provider"])
    provider = registry.pick(cfg["study_provider"] if own else ai or cfg["ai_provider"])
    ok, why = provider.available()
    if not ok:
        raise AfterclassError(why)
    model = ai_model
    if not model:
        model = (cfg["quiz_model"] if kind == "quiz" else cfg["study_model"]) if own else cfg["ai_model"]
        if model and not _fits(provider, model):
            model = ""
    model = model or provider.default_model
    if provider.name == "local":
        model = provider.pick_model(model)
    return provider, model


def topic_cards(lesson, topic, keep=24):
    """The cards of the lecture that are about a topic (words in common with it), with a neighbour on each side,
    in lecture order; all of them when nothing matches."""
    from ..ask import words
    cards = [c for c in lesson.get("cards", []) if c.get("kind") != "break"]
    want = set(words(topic))
    if not want:
        return cards
    score = [len(want & set(words((c.get("title") or "") + " " + (c.get("text") or "") + " "
                                      + " ".join(s["text"] for s in c.get("segments", []))))) for c in cards]
    best = sorted((i for i, s in enumerate(score) if s), key=lambda i: -score[i])[:keep]
    if not best:
        return cards
    take = {j for i in best for j in (i - 1, i, i + 1) if 0 <= j < len(cards)}
    return [c for i, c in enumerate(cards) if i in take]


def focus_text(topic, context=""):
    """The extra instruction for writing more items on one topic (and the course's background case, if any)."""
    out = ""
    if context:
        out += ("Case background (a company the course uses in its exercises; use it for short scenarios when the "
                "topic asks for it, but test only what the lecture teaches):\n" + context.strip()[:24000] + "\n\n")
    if topic:
        out += (f"FOCUS: write every item about this topic only: {topic.strip()[:500]}\n"
                "Don't repeat questions a student has already seen in the usual set: vary the angle and examples.\n")
    return out


def prompts(lesson, limit=None, kind="cards", fmt="single", topic="", n=None, context=""):
    """[(system, prompt, card ids)] for the whole lecture, or one per part when the context is small. With a topic:
    only the cards about it, n items (more questions on one topic, added to the set)."""
    system = SYSTEM.format(language=LANG_NAMES.get(lesson.get("language", "en"), lesson.get("language", "en")))
    ai = lesson.get("ai") or {}
    title = ai.get("title") or lesson.get("title") or ""
    summary = f"Summary: {ai['summary']}\n" if ai.get("summary") else ""
    task, whole_n, part_n = (QUIZ_TASK, "10-20", "4-8") if kind == "quiz" else (TASK, "15-30", "6-12")
    focus = focus_text(topic, context)
    if topic:
        lesson = {**lesson, "cards": topic_cards(lesson, topic)}
        whole_n = part_n = str(n or 8)
    parts = _split(lesson, limit)
    out = []
    for k, cards in enumerate(parts, 1):
        whole = len(parts) == 1
        rules = QUIZ_RULES.get(fmt, "") if kind == "quiz" else ""
        if "{counts}" in rules:
            rules = rules.replace("{counts}", _counts(20))
        prompt = task.format(title=title, summary=summary, n=whole_n if whole else part_n, rules=rules, focus=focus,
                             scope="the whole lecture" if whole else f"part {k} of {len(parts)} of the lecture",
                             cards="\n".join(card_lines(lesson, cards)))
        out.append((system, prompt, {c["id"] for c in cards}))
    return out


def _card(c, starts, ids):
    """A card id the model named, or the nearest one of its part."""
    return c if c in starts else min(ids, key=lambda i: abs(i - c), default=0)


def _locate(lesson, card, quote, text):
    """(card, t): the moment an item is said. A slide often stays up for minutes and models sometimes name a
    neighbouring card, so the speech of the named card and its 2 neighbours on each side is scored by the words
    it shares with the quote (strongly) and with the item's own text; the best segment wins. A quote that is
    only on the slide (nothing said matches it) means the moment the slide appears."""
    from ..ask import words

    cards = [c for c in lesson.get("cards", []) if c.get("kind") != "break"]
    at = next((k for k, c in enumerate(cards) if c["id"] == card), None)
    if at is None:
        return card, 0
    start = lambda c: c.get("start") or 0
    q, t = set(words(quote)), set(words(text))
    best, best_score = None, 0.0
    for k in range(max(at - 2, 0), min(at + 3, len(cards))):
        segs = cards[k].get("segments", [])
        def fit(w):
            return (3 * len(q & w) / len(q) if q else 0) + (len(t & w) / len(t) if t else 0)

        for j, s in enumerate(segs):
            own = set(words(s["text"]))
            both = own | set(words(segs[j + 1]["text"])) if j + 1 < len(segs) else own
            score = fit(own) + 0.3 * (fit(both) - fit(own))  # a quote may run on into the next segment
            score -= 0.05 * abs(k - at)  # the named card wins a tie
            if score > best_score:
                best, best_score = (cards[k]["id"], max(s["start"] - 2, start(cards[k]))), score
    if q:
        slide = max(((c, len(q & set(words(c.get("text") or ""))) / len(q))
                     for c in cards[max(at - 2, 0):at + 3] if c.get("kind") == "slide"), key=lambda x: x[1], default=None)
        if slide and slide[1] >= 0.6 and best_score < 1.5:  # on a slide, not (clearly) said: when the slide comes up
            return slide[0]["id"], start(slide[0])
    if best and best_score >= 0.9:
        return best
    return card, start(cards[at])


def _src(source):
    return "lecture" if str(source).lower().startswith(("lecture", "speech", "said")) else "slide"


def _cards_from(data, lesson, starts, ids):
    out = []
    for c in StudyResult.model_validate(data).cards:
        q, a = " ".join(c.question.split()), " ".join(c.answer.split())
        if q and a:
            card, t = _locate(lesson, _card(c.card, starts, ids), c.quote, q + " " + a)
            out.append({"q": q[:500], "a": a[:2000], "card": card, "t": t, "src": _src(c.source),
                        "kind": c.kind if c.kind in KINDS else "concept"})
    return out


def _questions_from(data, lesson, starts, ids, fmt="single"):
    """Valid questions only (4 different options, the answers in range; single: exactly one, multi: at least
    one), options shuffled so the right answer isn't always the first. Stored with answers: [indexes]."""
    out = []
    if fmt == "order":
        for x in OrderResult.model_validate(data).questions:
            q = " ".join(x.question.split())
            steps = [" ".join(o.split())[:300] for o in x.steps]
            if not q or not 3 <= len(steps) <= 6 or not all(steps) or len({o.lower() for o in steps}) != len(steps):
                continue
            why = " ".join(x.explanation.split())[:1000]
            card, t = _locate(lesson, _card(x.card, starts, ids), x.quote, f"{q} {' '.join(steps)} {why}")
            out.append({"q": q[:500], "options": steps, "format": "order", "answers": list(range(len(steps))),
                        "src": _src(x.source), "why": why, "card": card, "t": t})
        return out
    result = (QuizResult if fmt == "single" else MultiQuizResult).model_validate(data)
    for x in result.questions:
        q = " ".join(x.question.split())
        options = [" ".join(o.split()) for o in x.options]
        answers = {x.correct} if fmt == "single" else set(x.correct)
        if (not q or len(options) != 4 or not all(options) or len({o.lower() for o in options}) != 4
                or not all(isinstance(a, int) and 0 <= a < 4 for a in answers) or (fmt != "kprim" and not answers)):
            continue
        order = list(range(4))
        random.shuffle(order)
        why = " ".join(x.explanation.split())[:1000]
        right = " ".join(options[a] for a in answers)
        card, t = _locate(lesson, _card(x.card, starts, ids), x.quote, f"{q} {right} {why}")
        out.append({"q": q[:500], "options": [options[i][:300] for i in order], "format": fmt,
                    "answers": sorted(order.index(a) for a in answers), "src": _src(x.source),
                    "why": why, "card": card, "t": t})
    return out


def schema_for(kind, fmt):
    if kind != "quiz":
        return StudyResult
    return {"single": QuizResult, "order": OrderResult}.get(fmt, MultiQuizResult)


def generate(provider, lesson, model, kind="cards", fmt="single", topic="", n=None, context=""):
    """Ask the model for flash cards (kind cards) or multiple-choice questions (kind quiz). Returns (items, meta)."""
    limit = provider.context_limit(model) if hasattr(provider, "context_limit") else None
    jobs = prompts(lesson, limit, kind, fmt, topic, n, context)
    if len(jobs) > 1:
        info(f"the model's context ({limit:,} tokens) is too small for the whole lecture: working in {len(jobs)} parts")
    starts = {c["id"]: c.get("start") or 0 for c in lesson.get("cards", [])}
    if kind == "quiz":
        schema = json_schema(schema_for(kind, fmt))
        parse = lambda data, lesson, starts, ids: _questions_from(data, lesson, starts, ids, fmt)
    else:
        schema, parse = json_schema(StudyResult), _cards_from
    items, total_in, total_out, usage = [], 0, 0, None
    for k, (system, prompt, ids) in enumerate(jobs, 1):
        if len(jobs) > 1:
            info(f"part {k}/{len(jobs)}…")
        data, usage = provider.run(system, prompt, schema, model)
        total_in += usage.input_tokens
        total_out += usage.output_tokens
        try:
            items += parse(data, lesson, starts, ids)
        except ValidationError:
            continue
    if len(items) < (1 if topic else 3):
        what = "multiple-choice questions" if kind == "quiz" else "study cards"
        raise AfterclassError(f"the model wrote only {len(items)} usable {what}")
    meta = {"provider": provider.name, "model": (usage.model if usage else "") or model,
            "input_tokens": total_in, "output_tokens": total_out, "cost_usd": usage.cost_usd if usage else None}
    return items, meta


def estimate(provider, lesson, model, kind="cards", fmt="single"):
    """Usage with the cost of an online run (or None), for a confirmation before paid calls."""
    system, prompt, _ = prompts(lesson, kind=kind, fmt=fmt)[0]
    return provider.estimate(system, prompt, model)


def _file(kind):
    return QUIZ_FILE if kind == "quiz" else STUDY_FILE


def load(folder, kind="cards"):
    """The cached items of a lesson folder: {"input", "meta", "cards" | "questions"} or None."""
    key = "questions" if kind == "quiz" else "cards"
    try:
        data = json.loads((Path(folder) / "data" / _file(kind)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get(key), list) else None


def card_id(lesson_name, question):
    """An item's id: stable while the lesson folder and the question stay the same (quiz progress sticks)."""
    return hashlib.sha1(f"{lesson_name}\n{question}".encode()).hexdigest()[:12]


def cards_for(folder):
    """The lesson's flash cards as the pages show them: [{id, q, a, t, kind}]."""
    folder = Path(folder)
    return [{"id": card_id(folder.name, c["q"]), "q": c["q"], "a": c["a"], "t": c.get("t") or 0,
             "kind": c.get("kind", "concept"), "src": c.get("src", ""), "topic": c.get("topic", "")}
            for c in (load(folder) or {}).get("cards", [])]


def _answers(x):
    """The correct indexes of a stored question (questions written before the formats have one "correct")."""
    return x["answers"] if isinstance(x.get("answers"), list) else [x["correct"]] if isinstance(x.get("correct"), int) else []


def quiz_for(folder):
    """The lesson's multiple-choice questions: [{id, q, options, answers, format, why, t}]."""
    folder = Path(folder)
    return [{"id": card_id(folder.name, "mc:" + x["q"]), "q": x["q"], "options": x["options"], "answers": _answers(x),
             "format": x.get("format") if x.get("format") in QUIZ_FORMATS else "single",
             "why": x.get("why", ""), "t": x.get("t") or 0, "src": x.get("src", ""), "topic": x.get("topic", "")}
            for x in (load(folder, "quiz") or {}).get("questions", [])]


def stale(folder, lesson, kind="cards"):
    """True when the lesson changed since the items were written."""
    cached = load(folder, kind)
    return bool(cached) and cached.get("input") != digest(lesson)


HISTORY = ("w", "r", "f", "f2", "s", "last")


def clean_progress(data):
    """{item id: {box: 0-5, due: ms, n: reviews, gone: true when removed, w: times wrong, r: times right,
    f: 1 if right the first time, f2: 1 if right by the second, s: right in a row, last: ms}}."""
    if not isinstance(data, dict):
        raise ValueError("progress must be an object")
    out = {}
    for k, v in list(data.items())[:20000]:
        if isinstance(v, dict) and re.fullmatch(r"[0-9a-f]{12}", str(k)):
            box, due, n = v.get("box", 0), v.get("due", 0), v.get("n", 0)
            if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (box, due, n)):
                out[str(k)] = {"box": int(min(max(box, 0), 5)), "due": float(due), "n": int(max(n, 0))}
                if v.get("gone") is True:  # removed from studying on a page (can be brought back there)
                    out[str(k)]["gone"] = True
                for f in HISTORY:  # how it went: times wrong / right, first try, right by the second, streak, last
                    x = v.get(f)
                    if isinstance(x, bool) or not isinstance(x, (int, float)):
                        continue
                    out[str(k)][f] = float(x) if f == "last" else int(min(max(x, 0), 1 if f in ("f", "f2") else 100000))
    return out


def load_progress(folder):
    try:
        return clean_progress(json.loads((Path(folder) / "notes" / PROGRESS_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def item_ids(folder):
    return {c["id"] for c in cards_for(folder)} | {x["id"] for x in quiz_for(folder)}


_progress_lock = threading.Lock()


def merge_progress(old, new, forget=()):
    """Item by item: the entry with more reviews wins (on a tie the new one), so two open pages (the course and a
    lesson) never undo each other's work. forget: ids reset on purpose."""
    out = dict(old)
    for k, v in new.items():
        if k not in out or v["n"] >= out[k]["n"]:
            out[k] = v
    for k in forget:
        out.pop(k, None)
    return out


def progress_body(body):
    """(progress, forget) from a PUT: {"progress": {...}, "forget": [ids]}, or just the progress map."""
    if isinstance(body, dict) and isinstance(body.get("progress"), dict):
        forget = body.get("forget") if isinstance(body.get("forget"), list) else []
        return clean_progress(body["progress"]), [str(x) for x in forget]
    return clean_progress(body), []


def save_progress(folder, progress, forget=()):
    """Merge into the saved progress of this lesson's cards and questions (others are dropped). Writes only when
    it changed. Returns what is saved now."""
    from ..server import atomic_write

    ids = item_ids(folder)
    with _progress_lock:
        old = load_progress(folder)
        merged = merge_progress(old, {k: v for k, v in clean_progress(progress).items() if k in ids}, forget)
        merged = {k: v for k, v in merged.items() if k in ids}
        if merged != old:
            atomic_write(Path(folder) / "notes" / PROGRESS_FILE, json.dumps(merged))
    return merged


def save(folder, lesson, items, meta, kind="cards", append=False):
    """Cache the items (data/study.json or quiz.json). New questions replace the ones of the same format and keep the others, so a lesson can
    have e.g. one-correct and true/false questions. Items added on a topic (append) are kept by every rewrite."""
    from ..server import atomic_write

    key = "questions" if kind == "quiz" else "cards"
    old = load(folder, kind) or {}
    if append:  # more items on a topic: added to what is there (same question text: kept once)
        have = {x["q"].strip().lower() for x in old.get(key, [])}
        new = [x for x in items if x["q"].strip().lower() not in have]
        items = old.get(key, []) + new
        meta = old.get("meta") or meta
    elif kind == "quiz":  # a format's questions are replaced; other formats and the ones added on a topic stay
        formats = {x.get("format", "single") for x in items}
        kept = [x for x in old.get("questions", []) if x.get("topic") or x.get("format", "single") not in formats]
        items = kept + list(items)
    else:  # new cards replace the old ones, except those added on a topic
        items = [x for x in old.get("cards", []) if x.get("topic")] + list(items)
    path = Path(folder) / "data" / _file(kind)
    if load(folder, kind):  # the set it replaces stays one level back (study.prev.json), to undo a bad run by hand
        atomic_write(path.with_suffix(".prev.json"), path.read_text(encoding="utf-8"))
    atomic_write(path, json.dumps({"input": old.get("input") if append and old else digest(lesson), "meta": meta, key: items},
                                  ensure_ascii=False, indent=1))


def course_context(folder):
    """The course's background case (<course>/.afterclass-course/context.md), if the lesson sits in a course."""
    p = Path(folder).parent / ".afterclass-course" / "context.md"
    try:
        return p.read_text(encoding="utf-8") if p.is_file() else ""
    except OSError:
        return ""


def run(folder, provider, model, kind="cards", fmt="single", topic="", n=None):
    """Generate and cache the cards (or questions in a format) of one lesson folder. With a topic: n more items
    about it, added to the set (tagged with the topic). Returns (items, meta)."""
    if fmt not in QUIZ_FORMATS:
        raise AfterclassError(f"unknown question format {fmt!r}: {', '.join(QUIZ_FORMATS)}")
    lesson = json.loads((Path(folder) / "data" / "lesson.json").read_text(encoding="utf-8"))
    topic = (topic or "").strip()
    items, meta = generate(provider, lesson, model, kind, fmt, topic, n, course_context(folder) if topic else "")
    if topic:
        from datetime import date
        for x in items:
            x["topic"], x["added"] = topic[:120], date.today().isoformat()
    save(folder, lesson, items, meta, kind, append=bool(topic))
    return items, meta
