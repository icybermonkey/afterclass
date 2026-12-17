<img src="src/afterclass/assets/afterclass-1024.png" width="96" alt="afterclass icon" align="right">

# afterclass

**Lecture recording in, searchable study page out. Offline first.**

Drop in a lecture video (and the slides), get one page per lesson: chapters with slide pictures, the video, a
clickable transcript, your stars and notes, a summary and a glossary, and an Ask box that answers from the lecture.
Everything runs on your Mac; online AI is optional and only ever gets text.

![The lesson page: chapters on the left, the video with Ask below it, the transcript on the right](docs/screenshots/page.png)

<sub>Screenshots show a made-up demo lecture (`docs/make_demo.py`), not a real class.</sub>

## A quick tour

### Make a lesson

<img src="docs/screenshots/app.png" width="430" alt="The Mac app's New lesson window" align="right">

Open **AfterClass.app**, drop the recording and (optionally) the slides, pick the output folder and press **Run**.
A 2.5 h lecture takes about 10 minutes on an M2 Pro, plus the AI step. Then **Open lesson**. Earlier lessons are listed under **Recent lessons**.

Prefer the Terminal? `afterclass lesson.mp4 lesson-01/ --deck slides.pdf --ai` does the same
(see [Technical details](#technical-details)).

**With the slides** (PDF or PowerPoint) you get sharp slide pictures, exact slide text and chapters from the deck.
**With AI** (a local model or Claude) you also get chapter names, a short title per part, a summary and a glossary.

**Lecture or discussion?** Pick under **Speakers** in the New lesson window (or `--speakers lecture|discussion`):

- **Lecture** (the default): one main speaker. The lecturer's voice is the main text; other voices, such as
  questions from the audience, are indented and shown quieter.
- **Discussion**: team work, a group meeting or a seminar where every voice counts the same. Each person gets their
  own colour and a name (Speaker A, B, C…, rename them on the page), and the AI summary says who said what.
  Optionally give **How many** people talk (`--num-speakers N`) to tell them apart more reliably.
- **Don't tell apart** (`--no-speakers`): no speaker detection at all.

Picked the wrong one? **Regroup…** above the transcript switches a finished lesson between lecture and discussion
in a second, without transcribing again (the voice fingerprints are kept).

<br clear="right">

### Chapters (left)

One slide picture per chapter, with the subchapters (slide titles, long live demos) below it. Click to jump. The
chapter that is playing is highlighted.

### The video and its tools

Under the video: where you are (**chapter › part**), **CC** for subtitles, the **speed** (0.5–2×, remembered) and
**fullscreen** (or double-click the video). Space plays and pauses.

### Ask (under the video)

<img src="docs/screenshots/ask.png" width="430" alt="An Ask answer with a jump button and sources" align="right">

Ask anything about the lecture. A model reads the matching parts and answers in its own words, with a **▶ button to
the main moment** and the other places as **Sources**. A local model (LM Studio or Ollama) is used first and works
offline; one click on **▶ Use LM Studio** (or **▶ Start**) switches to it. Claude only gets text, and by default the page asks before
anything goes online. Pick the model next to the box, **⋯** adds more models, **Clear chat** starts over.

<br clear="right">

### Transcript (right)

<img src="docs/screenshots/transcript.png" width="380" alt="A transcript part with star, note and other speaker" align="right">

One part per slide or screen, with its picture, a short title, the time and the deck page (**PDF p. 9** opens it).
Click any sentence to jump there; the line that is playing is highlighted. Other voices, such as questions from the
audience, are indented and marked.

- **☆** star a part, **✎** write a note under it, **🔗** copy a link to this moment.
- **⇄** on the picture switches between the slide and the real video frame; click the picture to enlarge it.
- **¶ Paragraphs** splits each part at speaker changes and pauses, with a time per paragraph.
  **▤ Blocks** shows each part as one block of text.
- **Speakers** (above the transcript): click a name to rename it (subtitles follow), a dot to show only where
  that person talks. Wrong person? Click the speaker label on a paragraph and pick who said it; similar sentences
  move along. **▾** merges or splits people, **Regroup…** starts over with the right number of people.
- **Known voices** (opt-in, off by default: Settings → "Recognize known voices"): people you name on a page are
  recognized in later lessons. Only a voice fingerprint per person is kept, in `voices.json` next to the settings,
  on this Mac. Turning it off stops using it; **Forget** in the settings deletes it.

<br clear="right">

### Overview (the tab next to Transcript)

<img src="docs/screenshots/overview.png" width="380" alt="The Overview tab: summary, your notes, glossary" align="right">

Easy to miss, worth a look before an exam: the **summary** of the lecture, **all your stars and notes** grouped by
chapter (**Export as Markdown**), and the **glossary** with a jump to where each term comes up.

<br clear="right">

### Top bar

- **Search** (`/`, on top of the Transcript tab) looks through the transcript, the slide text and your notes. `Enter` / `Shift+Enter` or **‹ ›** go
  to the next and previous hit, `Esc` clears it.
- **All · Slides · Demos · ★ Starred** filter the transcript, for example to only the parts you starred.
- **Auto-scroll** keeps the chapters and the transcript on what is playing. Turn it off to read ahead.
- **notes in folder** (green) means your stars and notes are saved in the lesson folder.
- **Export ▾** downloads one Markdown file: tick **Summary**, **My notes**, **Glossary** and/or the full **Transcript**
  (in the layout you picked, ¶ paragraphs or ▤ blocks, with your speaker names).
- **◧ ◨** hide the chapters or the transcript for a bigger video (`[` `]`); drag the edges between the lanes to
  resize them. Then the **theme** (Auto, Light, Dark) and **⚙** for the settings.
- Click the **lesson title** to rename it.

### Settings

<img src="docs/screenshots/settings.png" width="430" alt="The AI part of the settings, with offline and online tags" align="right">

**⚙** opens the settings for all lessons: defaults for new lessons (language, slide sensitivity, speech model, what
happens to the files), which model to use for the study extras and for Ask, **Local AI** (start LM Studio or Ollama, pick a
model) and the **Claude API key** (stored in the macOS Keychain). The AI options are tagged **offline** or **online**, so you
always see what stays on your Mac.

<br clear="right">

### Keyboard shortcuts

| Key | | Key | |
|---|---|---|---|
| `Space` | play / pause | `/` | search |
| `j` / `k` | next / previous part | `a` | ask |
| `s` | star the current part | `n` | note on the current part |
| `c` | subtitles | `f` | fullscreen |
| `<` / `>` | slower / faster | `[` / `]` | hide chapters / transcript |

### The course: all lessons of a module

Keep the lessons of a module in one folder (for example `Module/AfterClass/`) and open that folder:
**File → Open Course…** in the app, or `afterclass course Module/AfterClass`. One window for the whole module: the
bar on top switches between the **Overview** and the lessons (**L1 … L7**, `⌥0`–`⌥9`). Each lesson is its full page,
with video, transcript, notes and Ask. Every ▶ in the overview jumps into the lesson at that moment. A lesson that
belongs to a course (double-clicked, Open Recent, `afterclass open`) opens on its tab in the course;
`afterclass open --alone` opens just the lesson. **＋ Lesson** adds the next recording: in the app it opens the
new-lesson window with the course's folder chosen, and the finished lesson appears as a new tab.

The Overview, for exam prep:

- **Search & Ask** looks through every lesson's transcript, slides, glossary and your notes ("was SOC 2
  mentioned?"). It shows where by lesson and time, or says plainly that something was **not mentioned in any lesson**.
  **Ask** lets a model answer from all lessons, and the answer names the lessons and jumps to the moments.
- **Dictionary**: all glossaries merged A–Z, with how often and where each term comes up (Export as Markdown).
- **Study**: flash cards and multiple-choice questions from all lessons at once, or from the lessons you pick
  (see [Study](#study-flash-cards-and-multiple-choice-questions)).
- **My notes**: the stars and notes of every lesson in one list.
- **▶ plays right here**: every ▶ in the overview (a search hit, a dictionary entry, a note, a chapter, a
  question) opens a panel right under it with the slide, the video from that moment and what was said, so you
  don't lose your place. Collapse ▾ / close × it; only one plays at a time. **Open in lesson ↗** switches to
  the lesson, and **↩ Dictionary** (the tab you came from) brings you back to the same spot. Untick
  "▶ plays right here" to always jump to the lesson instead.

Quiz progress is kept in each lesson's `notes/` folder (the lesson page has the same cards in its **Study** tab), the
course's Ask history in `.afterclass-course/`. An `index.html` written
there opens the course straight from the folder too (search, dictionary and quiz work, Ask doesn't).

### Study: flash cards and multiple-choice questions

A model writes flash cards and multiple-choice questions from each lecture, so you can test yourself before the exam.

**Writing them.** Open a lesson's **Study** tab (next to Transcript and Overview), pick **Flash cards** or
**Multiple choice** and press **Write cards** / **Write questions**. In a course, the Overview's **Study** tab has the
same buttons for each lesson. It takes a few minutes per lesson; you can keep reading meanwhile. From the Terminal:

```bash
afterclass study Module/AfterClass                         # flash cards for every lesson that has none yet
afterclass study Module/AfterClass --quiz                  # multiple-choice questions
afterclass study Module/AfterClass --quiz --cards          # both
afterclass study Module/AfterClass --quiz --format single  # pick the question format (single|multi|kprim|order)
afterclass study "Module/AfterClass/Lesson 3.afterclass" --redo   # write new ones for one lesson
afterclass study "Module/AfterClass/Lesson 3.afterclass" --quiz --format order \
    --topic "the Cyber Kill Chain, with examples from the case company" -n 8   # more on one topic, added
```

- **The slides come first.** Most cards and questions test what is on the slides (tagged 📄), the rest what was
  only said (🎙). Each comes with the lecture's explanation and points at the moment it is said, not just when
  the slide comes up.
- **Question formats**: *mixed* (one or more of 4 options correct, the default), *exactly one correct*,
  *true/false for each of 4 statements* (K-prim), or *put in order* (3–6 steps into numbered places; only for real
  sequences). Pick one under **New questions** before writing, or set the default in Settings. A lesson can have
  all four.
- **More on one topic**: in a course, **＋ More questions on a topic** (or `--topic` in the Terminal) writes n more
  cards or questions about what you type, e.g. "the Cyber Kill Chain, with examples from ACME", and **adds** them
  to the set (nothing is replaced). They are tagged with the topic, so you can practise just them. If the course
  has a case company, put its description in `<course>/.afterclass-course/context.md`; it goes into these prompts.
- **Who writes them**: Settings → the study provider and a model each for cards and questions (by default your
  Claude Code subscription, Sonnet for cards and Opus for questions, because wrong options that sound right need
  the stronger model). Only text is sent, never the video. A local model works too.
- **The lesson changed** (transcribed again, or a new deck that changed the slide text)? The button says **Rewrite (the lesson changed)**;
  `--redo` does the same from the Terminal.

**Choosing what to practise.** Above the cards you set up a round:

- **Practise**: flash cards, or questions with the formats ticked (one answer / one or more / true-false / order).
- **Which**: *Recommended* (what is due, and new ones), *only new*, *wrong at least once / 2+ times / 3+ times*,
  *right the first time*, *right by the second try*, *known well*, or *all*. Optionally just one topic.
- **How**: *Weighted* puts the ones you missed most first; *Unweighted* is a fresh run, as if you started over
  (your progress is still recorded). By lesson or mixed, and a round of 10, 20, 30, 50 or all.
- **Start** opens the **focus view**: one card in the whole window, larger text (A−/A+), a progress bar, a short
  break card every 25, and `Esc` to leave.
- **⤢ Focus view** (under the card) takes the round you are in into the focus view, without starting a new one.
- **↺ Continue last round** (next to Start) goes on with the round you left, where you stopped, also after a
  reload or restart. A new round only replaces it once you answer something in it.
- **Round done**: **Next round ▶** (`Enter`) starts the next one with the same setup, right there in the focus view.

In a course, a table on top shows each lesson × format: answered, right the first time, wrong once, wrong 2+.
Click a cell to practise exactly those, or **Practise my mistakes**.

**Using them.** The Study tab shows how many are **due**, **new** and **known well**, and asks one at a time:

- **Flash cards**: read the question, answer in your head, **Show answer** (`Space`), then **Again** (`1`) or
  **Knew it** (`2`).
- **Multiple choice**: pick the options (click or `1`–`4`), **Check** (`Enter`), **Next** (`Enter`). With exactly one
  correct, the first click answers. True/false: mark each statement, then Check. Put in order: click a step (or press
  its number) to fill the next place, click a place to take it back, or drag. Your score for the round is shown
  on top.
- **After each answer** the moment of the lecture plays right there, with the slide and what was said, so you see
  where it comes from. In a course, **Open in lesson ↗** takes you there.
- **Repetition** (Leitner boxes, the five dots on each card): what you know comes back after 1, 3, 7, 14 and 30
  days; what you don't comes back a few cards later in the same round, and the more often you missed it, the
  sooner. An item missed twice or more comes back on shorter intervals until you get it right twice in a row.
- In a course, tick the lessons to study (just this week's, or all of them before the exam), and pick the order:
  **By lesson** goes through them one after the other, in the order of each lecture; **Mixed** shuffles all
  ticked lessons together. Either way, what is due comes before what is new.
- **All cards / All questions** lists every one with its answer and a ▶ to its moment. **Export for Anki** gives a
  file for Anki's File → Import; the course can also export them as Markdown.

Progress is saved in each lesson's `notes/` folder, shared between the lesson page and the course, and never
touched by a rebuild.

## What runs where

| Step | Where |
|---|---|
| Transcription (Whisper), speakers, slide detection, OCR, deck matching, chapters from slides | **on your Mac**, offline |
| The page, search, notes | **on your Mac**, offline |
| `--ai` and Ask with a **local model** (LM Studio / Ollama) | **on your Mac**, offline |
| `--ai` and Ask with **Claude** (`claude-code` = your subscription, `claude` = API key) | online: only text is sent (transcript + slide text), never the video |

`--ai` and Ask use the local model first when one is running. Ask only goes online after you click (and asks first if that's set in the settings).

## Technical details

### Install (macOS, Apple Silicon)

```bash
brew install ffmpeg tesseract uv
git clone https://github.com/icybermonkey/afterclass.git ~/Projects/afterclass
uv tool install --python 3.14 --editable "$HOME/Projects/afterclass[claude]"
afterclass --help
afterclass install-app   # optional: AfterClass.app in /Applications (remove: afterclass install-app --remove)
```

`--editable` means code changes in the repo apply immediately. After a change to the dependencies, run the same command with `--reinstall`.
For German OCR: `brew install tesseract-lang`. `.pptx` decks need LibreOffice (`brew install --cask libreoffice`), or export them to PDF yourself.

### The Mac app

`afterclass install-app` puts **AfterClass.app** into /Applications. Lessons and the settings open as windows of the
app (File → Open Lesson… for earlier ones), and it shows up as **AfterClass** in the Dock. `afterclass app` opens the
same window from the Terminal. With the app installed, a page you double-clicked (`index.html`) has an **Open in
AfterClass** button that reopens it in the app (notes in the folder, all Ask models). Installing needs clang (Xcode
command line tools: `xcode-select --install`); after a Python upgrade run `afterclass install-app` again.

### The lesson folder

```bash
afterclass lesson.mp4 lesson-01/ --deck slides.pdf --ai   # build the page
afterclass open lesson-01/                                # study: notes saved in the folder, Ask, settings
```

One self-contained folder per lesson, so it syncs well to a cloud drive or file share:

```
lesson-01/
  index.html      ← the page (also works straight from the folder, without `afterclass open`)
  media/          the video (copied by default) and the deck PDF
  slides/         one frame per slide change
  deck/           sharp renders of the deck pages
  data/           transcript, scenes, OCR, speakers, AI results, lesson.json (generated, can be rebuilt)
  notes/          your stars, notes, speaker names and Ask history (never touched by a rebuild)
```

### Usage

```bash
afterclass <video> <output-folder> [options]

  --deck FILE           slide deck (.pdf/.pptx): sharp slides, exact text, chapters
  --title TEXT          page title (default: file name)
  -l LANG               spoken language (default en)
  -t NUM                slide-change sensitivity, higher = fewer cards (default 4)
  -w                    word timestamps + extra hallucination filter (slower)
  --speakers [MODE]     tell speakers apart: lecture (one main speaker, default) or discussion
                        (team work, every voice equal); --no-speakers to skip
  --num-speakers N      discussion: how many people talk (optional, more reliable)
  --ai [PROVIDER]       chapter names + glossary: local, claude-code (subscription), claude (API key); default: local first
  --ai-model MODEL      e.g. claude-sonnet-5-5, sonnet for claude-code, or a local model name
  -y                    don't ask before paid API calls
  --redo STEP           redo one step: transcribe, speakers, scenes, ocr, deck, ai (repeatable)
  -f                    redo everything (your notes/ are kept)
  --copy | --link | --move   how the recording gets into media/ (default: move, see settings)
  --deck-mode MODE      the same for the slides: copy, link or move (default: copy)
  --open                open the page with `afterclass open` when done

afterclass app               a window: drop the video (+ slides), pick the output folder, Run
afterclass install-app       AfterClass.app in /Applications (opens `afterclass app`); --remove deletes it
afterclass enrich <folder> [--ai PROVIDER]   AI extras for a lesson you already built (only the AI step runs)
afterclass open <folder>     the page with notes saved in the folder, Ask and settings (local server, this Mac only)
afterclass course <folder>   the course page for a folder of lessons: search, Ask, dictionary, study cards, notes
afterclass study <folder> [--quiz [--format single|multi|kprim|order]] [--topic T [-n N]] [--ai PROVIDER] [--redo]   study cards (or multiple-choice questions) for a lesson, or every lesson of a course
afterclass settings          global settings in the browser
afterclass setup ai          guided local AI setup
afterclass auth set|status|remove claude    Claude API key in the macOS Keychain
afterclass config show|set|path             settings in the terminal
```

Steps are cached in `data/`, so a rerun only redoes what you ask for, e.g. `afterclass lesson.mp4 out/ -t 2 --redo scenes` for more cards.

Timing for a 2.5 h lecture on an M2 Pro: transcript ~5 min, speakers ~25 s, slides ~3.5 min, OCR ~20 s.

### What `--ai` adds

Without AI you get the transcript, slides, search and notes, plus chapters *if the slides have section pages*.
`--ai` (a local model or Claude) adds **chapter names for every lesson**, a **quick title for every part**, a **summary** and a **glossary**.
Forgot it? `afterclass enrich lesson-01/ --ai claude-code` adds them later without redoing anything else.
Ask always needs a model: local (offline, `afterclass setup ai`) or Claude (online, only text is sent).

**Ask without `afterclass open`** (when you just double-click `index.html`): the page talks to LM Studio or Ollama directly
if they allow browser pages. Allow it once with `afterclass setup ai`, or yourself:
`lms server stop && lms server start --cors` (lets any website use your local model, not your files; to keep it after a
restart: LM Studio → Developer → Server Settings → Enable CORS) or, for Ollama,
`launchctl setenv OLLAMA_ORIGINS null && brew services restart ollama`. Notes then stay in that browser; with
`afterclass open` they are saved in the lesson folder and Claude online is available too.

### Local AI in 5 minutes

```bash
afterclass setup ai
```

The wizard finds LM Studio or Ollama and recommends a model for your Mac's memory (32 GB → a ~14B model). It shows each command and **asks before every download or start**, then tests the model and saves the choice. It works the same from the ⚙ settings page. By hand with LM Studio:

```bash
lms server start
lms get qwen/qwen3-14b                                   # ~9 GB, once
lms load qwen/qwen3-14b --context-length 32768 -y        # enough context for a whole lecture
```

If a model's context is too small for a lecture, afterclass works in parts and merges the result.

### Settings, keys and notes

- **Settings** are global for all lessons, in `~/.config/afterclass/config.toml`. They are edited with `afterclass settings` (browser) or `afterclass config`. They are kept outside the installed tool on purpose, so upgrades and reinstalls don't wipe them. `AFTERCLASS_CONFIG=/path/config.toml` moves them.
- **API keys** live in the macOS Keychain (`afterclass auth set claude`, or the settings page). They are never written to a file, a lesson folder or a log. An `ANTHROPIC_API_KEY` environment variable or an `ant auth login` profile also works.
- **Notes**: with `afterclass open`, they are saved in `<lesson>/notes/notes.json` (atomic writes, cloud-sync friendly) and appear in every window. Opened straight from the folder (`file://`), the page keeps notes in that browser and shows the folder's notes from the last build.

`afterclass open` runs a small server on `127.0.0.1` only. It refuses other hosts and origins, and the API needs a header other websites can't send.

### AI providers

| Provider | Needs | Cost |
|---|---|---|
| `local` | LM Studio or Ollama running with a model (`afterclass setup ai`) | free, offline |
| `claude-code` | the [Claude Code](https://claude.com/claude-code) CLI, logged in | included in your Claude subscription (uses its limits) |
| `claude` | an API key from console.anthropic.com | pay per use, ≈ $0.30–0.40 per 2.5 h lecture (Claude Opus 5.5) |

Lectures on security topics can occasionally trip a model's safety filter. afterclass then reports it and never shows a placeholder answer. The `claude` API provider automatically falls back to another model.

### How it works

1. **ffprobe** checks the input. **ffmpeg silencedetect** finds breaks, and cards are cut around them so breaks fold away.
2. **mlx-whisper** (large-v3-turbo) transcribes on the GPU, with a filter for typical Whisper hallucinations.
3. **SpeechBrain ECAPA** voice fingerprints (on the Apple GPU) separate the lecturer from other voices, or, in
   discussion mode, group equal voices into Speaker A, B, C… (kept in `data/voices.npz`, so switching the mode only regroups).
4. **PySceneDetect** finds slide changes. **tesseract** reads each frame: titles, "Page X of N", section slides, and macOS menu bars (= live demo).
5. With `--deck`, **PyMuPDF** reads the deck, and frames are matched to pages by page number or text similarity.
6. Cards, paragraphs, chapters (picture + subchapters) and speakers go into `data/lesson.json`, which is embedded in `index.html`.
7. Ask uses BM25 search over paragraphs, slides and the glossary, then a model that answers from those passages. For "where does X start" questions, the earliest strong match sets the ▶ moment.

### Project layout

```
src/afterclass/
  cli.py            commands and options
  model.py          source-neutral Lesson model (the page only reads this)
  sources/          input types: video (now); audio, pdf, pptx are registered as planned
  steps/            probe, transcribe, silence, speakers, scenes, ocr, deck, analyze, ai, render
  ai/               provider interface + local, claude (API), claude_code (subscription)
  ask.py            offline search + answers for the Ask tab
  server.py         `afterclass open` / `afterclass settings`
  setup_ai.py       `afterclass setup ai`
  web/              template.html (the page), settings.html
```

**Adding an input type**: write `sources/<type>.py` that builds a `Lesson`, then register it in `sources/registry.py`.
**Adding an AI provider** (OpenAI, Gemini, …): write `ai/<name>.py` implementing `ai/base.py:Provider`, then list it in `ai/registry.py`.

### Rename the tool

The command name is in two places: `[project.scripts]` in `pyproject.toml` and `APP_NAME` in `src/afterclass/__init__.py`. To also rename the package, `git mv src/afterclass src/<new>` and update the imports and `packages` in `pyproject.toml`. Then run `uv tool install --editable . --reinstall`.

### Development

```bash
uv sync
uv run pytest            # no network, no keys; AI providers are tested against fakes
```

If the repo lives in iCloud Drive, keep the virtualenv out of sync: `mkdir .venv.nosync && ln -s .venv.nosync .venv`. Otherwise iCloud hides files inside it and imports break.

### Notes

- mlx-whisper runs on Apple Silicon only. Other platforms would need a different transcriber (e.g. faster-whisper) behind `steps/transcribe.py`.
- Generated lesson folders can contain webcam frames of classmates. Share the tool, not the lessons.

## License

AfterClass is licensed under the [GNU AGPL v3.0 or later](LICENSE). It uses PyMuPDF, which is AGPL as well.
