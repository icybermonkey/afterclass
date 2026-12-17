"""Provider-neutral AI results. Every provider returns these; the page reads them from data/lesson.json."""

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AiChapter(_Strict):
    start_card: int = Field(description="id of the card where the chapter begins")
    title: str = Field(description="short chapter title, 2-6 words")


class AiTerm(_Strict):
    term: str
    definition: str = Field(description="one or two sentences, as explained in the lecture")
    card: int = Field(description="id of the card where it is explained")


class AiCardTitle(_Strict):
    card: int
    title: str = Field(description="3-8 words: what is said or shown on this card")


class AiResult(_Strict):
    lesson_title: str
    lesson_summary: str = Field(description="4-6 sentences: what the lesson covers and its main points")
    chapters: list[AiChapter]
    glossary: list[AiTerm]
    card_titles: list[AiCardTitle] = Field(description="one quick title for every card")


class AiSummary(_Strict):
    lesson_summary: str = Field(description="4-6 sentences: what the lesson covers and its main points")


class AskAnswer(_Strict):
    answer: str = Field(description="your answer in your own words, 2-6 sentences, plain text")
    main_time: float = Field(description="start time (seconds) of the single most relevant passage, -1 if none")
    sources: list[float] = Field(description="start times (seconds) of other passages the answer uses")
    in_lesson: bool = Field(description="false if the lesson material does not answer the question")


class ExplainAnswer(_Strict):
    answer: str = Field(description="your explanation, plain text: short paragraphs, '- ' lines for lists, at most "
                                    "about 200 words")
    main_time: float = Field(description="start time (seconds) of the passage that explains it best, -1 if none")
    sources: list[float] = Field(description="start times (seconds) of other passages you used")
    in_lesson: bool = Field(description="false if the lecture material does not cover it and you used general knowledge")


class CourseMoment(_Strict):
    lesson: int = Field(description="number of the lesson (the L in [L…])")
    time: float = Field(description="start time (seconds) of the passage in that lesson")


class CourseAnswer(_Strict):
    answer: str = Field(description="your answer in your own words, 2-8 sentences, plain text; name the lessons")
    main: CourseMoment = Field(description="the single most relevant passage; lesson -1 if none")
    sources: list[CourseMoment] = Field(description="other passages the answer uses, from any lesson")
    in_course: bool = Field(description="false if the course material does not answer the question")


class StudyCard(_Strict):
    question: str = Field(description="one clear exam-style question")
    answer: str = Field(description="1-4 sentences, as the lecture explains it")
    card: int = Field(description="id of the card where the lecture covers it")
    kind: str = Field(description="definition | concept | compare | apply")
    source: str = Field("slide", description="slide: tests something on a slide | lecture: only said, not on a slide")
    quote: str = Field("", description="3-12 words copied exactly from that card's SLIDE or SPEECH, where it is covered")


class StudyResult(_Strict):
    cards: list[StudyCard]


class QuizQuestion(_Strict):
    question: str
    options: list[str] = Field(description="exactly 4 options, plain text without letters")
    correct: int = Field(description="index 0-3 of the one correct option")
    explanation: str = Field(description="1-3 sentences why it is correct, as the lecture says it")
    card: int = Field(description="id of the card where the lecture covers it")
    source: str = Field("slide", description="slide: tests something on a slide | lecture: only said, not on a slide")
    quote: str = Field("", description="3-12 words copied exactly from that card's SLIDE or SPEECH, where it is covered")


class QuizResult(_Strict):
    questions: list[QuizQuestion]


class MultiQuizQuestion(_Strict):
    question: str
    options: list[str] = Field(description="exactly 4 options (or statements), plain text without letters")
    correct: list[int] = Field(description="indexes 0-3 of ALL correct options (true statements)")
    explanation: str = Field(description="1-3 sentences why, as the lecture says it")
    card: int = Field(description="id of the card where the lecture covers it")
    source: str = Field("slide", description="slide: tests something on a slide | lecture: only said, not on a slide")
    quote: str = Field("", description="3-12 words copied exactly from that card's SLIDE or SPEECH, where it is covered")


class MultiQuizResult(_Strict):
    questions: list[MultiQuizQuestion]


class OrderQuestion(_Strict):
    question: str = Field(description="what to put in order, e.g. 'Put the stages of X in order'")
    steps: list[str] = Field(description="3-6 steps IN THE CORRECT ORDER, plain text without numbers")
    explanation: str = Field(description="1-3 sentences why this is the order, as the lecture says it")
    card: int = Field(description="id of the card where the lecture covers it")
    source: str = Field("slide", description="slide: tests something on a slide | lecture: only said, not on a slide")
    quote: str = Field("", description="3-12 words copied exactly from that card's SLIDE or SPEECH, where it is covered")


class OrderResult(_Strict):
    questions: list[OrderQuestion]


def json_schema(model=None):
    """A model (default AiResult) as a self-contained JSON schema ($refs inlined, no titles)."""
    schema = (model or AiResult).model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(dict(defs[node["$ref"].split("/")[-1]]))
            # Drop pydantic's "title" annotations (strings), not properties that are named "title"
            return {k: walk(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)
