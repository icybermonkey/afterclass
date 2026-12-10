"""Command line: `afterclass <video> <out-dir> [options]`, plus `afterclass auth …` and `afterclass config …`."""

import argparse
import getpass
import shutil
import signal
import sys
from pathlib import Path

from . import APP_NAME, DISPLAY_NAME, __version__, config, ui
from .ui import AfterclassError

REDO_STEPS = ("transcribe", "speakers", "scenes", "ocr", "deck", "ai")


def build_parser():
    p = argparse.ArgumentParser(
        prog=APP_NAME,
        description="Turn a lecture recording into a searchable study page: index.html + subfolders.",
        epilog=(f"Also: `{APP_NAME} app` (window to start a lesson), `{APP_NAME} install-app` ({DISPLAY_NAME}.app in /Applications), "
                f"`{APP_NAME} open <folder>`, `{APP_NAME} enrich <folder>` (AI extras later), `{APP_NAME} course <folder>` (all lessons of a module), `{APP_NAME} study <folder>` (study cards), `{APP_NAME} convert`, `{APP_NAME} settings`, `{APP_NAME} setup ai`, `{APP_NAME} auth --help`."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("input", type=Path, help="lecture video (.mp4, .mov, …)")
    p.add_argument("out", type=Path, help="output folder (gets index.html, media/, slides/, data/ …)")
    p.add_argument("--deck", type=Path, metavar="FILE", help="the slide deck (.pdf or .pptx) for sharp slides, exact text and chapters")
    p.add_argument("--title", help="page title (default: from the file name)")
    g = p.add_argument_group("transcript and slides")
    g.add_argument("-l", "--language", metavar="LANG", help="spoken language, e.g. en, de (default from config: en)")
    g.add_argument("-t", "--threshold", type=float, metavar="NUM", help="slide change sensitivity, higher = fewer cards (default 4)")
    g.add_argument("-m", "--model", metavar="MODEL", help="mlx-whisper model (default whisper-large-v3-turbo)")
    g.add_argument("-w", "--word-timestamps", action="store_true", help="word timestamps + hallucination filter (slower)")
    g.add_argument("--speakers", nargs="?", const="lecture", choices=("lecture", "discussion", "off"), metavar="MODE",
                   help="tell speakers apart, offline. lecture: one main speaker, others shown quieter; discussion: "
                        "team work, every voice equal (default from config: lecture)")
    g.add_argument("--no-speakers", dest="speakers", action="store_const", const="off", help="don't tell speakers apart")
    g.add_argument("--num-speakers", type=int, metavar="N",
                   help="discussion: how many people talk (optional, makes telling them apart more reliable)")
    g = p.add_argument_group("AI extras")
    g.add_argument("--ai", nargs="?", const="default", metavar="PROVIDER",
                   help="chapters, summaries, tags, glossary, exam questions. PROVIDER: claude (API key) or "
                        "claude-code (your subscription); default: claude with a key, else claude-code")
    g.add_argument("--ai-model", metavar="MODEL", help="model for the AI step (default: provider's best)")
    g.add_argument("-y", "--yes", action="store_true", help="don't ask before paid AI calls")
    g = p.add_argument_group("re-running")
    g.add_argument("-f", "--force", action="store_true", help="redo every step")
    g.add_argument("--redo", action="append", choices=REDO_STEPS, metavar="STEP",
                   help=f"redo one step, repeatable: {', '.join(REDO_STEPS)}")
    g = p.add_argument_group("media")
    m = g.add_mutually_exclusive_group()
    m.add_argument("--copy", action="store_true", help="copy the recording into media/ (default, see `afterclass config set media`)")
    m.add_argument("--link", action="store_true", help="symlink the video into media/ instead of copying")
    m.add_argument("--move", action="store_true", help="move the video into media/ instead of copying")
    g.add_argument("--deck-mode", choices=("copy", "link", "move"), help="what happens to the slides (default from settings: copy)")
    g.add_argument("--notify", action=argparse.BooleanOptionalAction, default=None,
                   help="macOS notification when the lesson is ready or failed (default from settings: on)")
    g.add_argument("--open", action="store_true", help="open the page with notes, Ask and settings (afterclass open) when done")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return p


def _cancel(*_):
    raise KeyboardInterrupt


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # The app's Cancel button sends SIGTERM: treat it like Ctrl+C so cleanup runs
    signal.signal(signal.SIGTERM, _cancel)
    # Keep stdout and stderr in order when piped into a log
    sys.stdout.reconfigure(line_buffering=True)
    try:
        if argv and argv[0] == "auth":
            return auth_main(argv[1:])
        if argv and argv[0] == "config":
            return config_main(argv[1:])
        if argv and argv[0] == "app":
            from .gui import main as app_main
            return app_main(argv[1:])
        if argv and argv[0] == "convert":
            return convert_main(argv[1:])
        if argv and argv[0] == "enrich":
            return enrich_main(argv[1:])
        if argv and argv[0] == "install-app":
            from .macapp import main as install_main
            return install_main(argv[1:])
        if argv[:2] == ["setup", "ai"]:
            from .setup_ai import wizard
            return wizard()
        if argv and argv[0] == "study":
            return study_main(argv[1:])
        if argv and argv[0] in ("open", "course", "settings", "open-url"):
            from .server import serve_main
            return serve_main(argv)
        return run(build_parser().parse_args(argv))
    except AfterclassError as e:
        ui.error(str(e))
        return 1
    except KeyboardInterrupt:
        ui.error("cancelled")
        return 130


def preflight(args):
    missing = []
    for tool, hint in (("ffmpeg", "brew install ffmpeg"), ("ffprobe", "brew install ffmpeg"),
                       ("tesseract", "brew install tesseract")):
        if not shutil.which(tool):
            missing.append(f"{tool} ({hint})")
    if missing:
        raise AfterclassError("missing tools: " + ", ".join(missing))
    if not args.input.exists():
        raise AfterclassError(f"input not found: {args.input}")
    if args.deck and not args.deck.exists():
        raise AfterclassError(f"deck not found: {args.deck}")


def reuse_moved(path, out):
    """With media=move the originals end up in <out>/media/: a rerun with the old path finds them there."""
    if path and not path.exists():
        moved = out.expanduser() / "media" / path.name
        if moved.exists():
            ui.info(f"using {moved} ({path.name} was moved into the lesson folder)")
            return moved
    return path


def run(args):
    from .sources.registry import pick

    args.input = reuse_moved(args.input, args.out)
    args.deck = reuse_moved(args.deck, args.out)
    preflight(args)
    args.input = args.input.expanduser().resolve()
    args.out = args.out.expanduser().resolve()
    if args.deck:
        args.deck = args.deck.expanduser().resolve()
    source = pick(args.input)
    cfg = config.load()

    from .sources.base import Ctx

    if args.out.exists() and any(args.out.iterdir()) and not (args.out / "data").exists():
        raise AfterclassError(f"{args.out} exists and is not a {APP_NAME} folder. Pick an empty or new folder.")
    # A folder this run creates is removed again if the run is cancelled; an existing lesson never is
    fresh = not args.out.exists() or not any(args.out.iterdir())
    ctx = Ctx(input=args.input, out=args.out, args=args, cfg=cfg)
    ui.title(f"{APP_NAME} {__version__}: lecture → study page")
    ui.kv("input", args.input)
    if args.deck:
        ui.kv("deck", args.deck)
    ui.kv("output", args.out)

    notify = cfg["notify"] if args.notify is None else args.notify
    try:
        index, steps = source.run(ctx)
    except KeyboardInterrupt:
        if fresh and args.out.exists():
            shutil.rmtree(args.out, ignore_errors=True)
            ui.info(f"cancelled: removed the unfinished folder {args.out} (your files were not touched)")
        else:
            ui.info("cancelled: your files were not touched")
        raise
    except AfterclassError as e:
        if notify:
            ui.notify(f"{DISPLAY_NAME}: lesson failed", f"{args.input.name}: {str(e)[:120]}", sound="Basso")
        raise
    if notify:
        ui.notify(f"{DISPLAY_NAME}: lesson ready", f"{args.title or args.input.stem} is ready to study ({steps.elapsed()})")

    print(f"\n{ui.GREEN}{ui.BOLD}Done{ui.RESET} in {steps.elapsed()}: {index}")
    for w in ctx.warnings:
        ui.warn(w)
    refresh_course(index.parent.parent)
    ui.info(f"open it with notes, settings and Ask: {APP_NAME} open '{index.parent}'")
    ui.info(f"or just the page: open '{index}'")
    if args.open:
        from .server import serve
        return serve(index.parent)
    return 0


# --- auth ------------------------------------------------------------------


def auth_main(argv):
    from .ai.registry import PROVIDERS

    keyed = [n for n, p in PROVIDERS.items() if p.needs_key]
    p = argparse.ArgumentParser(prog=f"{APP_NAME} auth",
                                description="Store AI API keys in the macOS Keychain (never in files).")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set", help="store a key (asked for hidden, not echoed)")
    s.add_argument("provider", choices=keyed)
    sub.add_parser("status", help="show which providers can be used")
    r = sub.add_parser("remove", help="delete a stored key")
    r.add_argument("provider", choices=keyed)
    a = p.parse_args(argv)

    if a.cmd == "set":
        key = getpass.getpass(f"Paste your {a.provider} API key (input hidden): ").strip()
        if not key:
            raise AfterclassError("no key entered")
        config.set_secret(a.provider, key)
        ui.ok(f"stored in the macOS Keychain ({APP_NAME}/{a.provider}): {config.mask(key)}")
    elif a.cmd == "remove":
        if config.delete_secret(a.provider):
            ui.ok(f"removed the {a.provider} key from the Keychain")
        else:
            ui.info(f"no {a.provider} key in the Keychain")
    else:
        for name, prov in PROVIDERS.items():
            ok, why = prov.available()
            if prov.needs_key:
                key, src = config.get_secret(name)
                detail = f"{config.mask(key)} from {src}" if key else ("via `ant` login" if ok else why)
            else:
                detail = "no key needed" if ok else why
            mark = f"{ui.GREEN}✔{ui.RESET}" if ok else f"{ui.YELLOW}✗{ui.RESET}"
            ui.info(f"{mark} {name:<12} {detail}")
    return 0


# --- config ----------------------------------------------------------------


def convert_main(argv):
    p = argparse.ArgumentParser(prog=f"{APP_NAME} convert",
                                description=f"Make lesson folders {DISPLAY_NAME} documents: <name>.afterclass, one icon in "
                                            f"Finder that opens in {DISPLAY_NAME} (run `{APP_NAME} install-app` once).")
    p.add_argument("folders", nargs="*", type=Path, help="lesson folders (default: the app's recent lessons)")
    a = p.parse_args(argv)
    from .gui import LESSON_EXT, convert_lesson, recent_lessons
    from .server import running_url

    folders = a.folders or [Path(r["path"]) for r in recent_lessons()]
    if not folders:
        ui.info("no recent lessons: name the folders to convert")
        return 0
    failed = 0
    for folder in folders:
        if folder.suffix == LESSON_EXT:
            ui.info(f"already a document: {folder}")
            continue
        try:
            if running_url(folder.expanduser().resolve()):
                raise AfterclassError("it is open: close its window first")
            ui.ok(f"{folder.name} → {convert_lesson(folder).name}")
        except (AfterclassError, OSError) as e:
            ui.warn(f"{folder}: {e}")
            failed += 1
    return 1 if failed else 0


def enrich_args(folder, a):
    """The build arguments of an existing lesson (from data/lesson.json) with the AI step switched on."""
    import json

    folder = folder.expanduser()
    lesson_json = folder / "data" / "lesson.json"
    if not lesson_json.exists():
        raise AfterclassError(f"{folder} is not a {APP_NAME} lesson folder (no data/lesson.json)")
    lesson = json.loads(lesson_json.read_text(encoding="utf-8"))
    argv = [str(folder / lesson["media"]), str(folder), "--title", lesson["title"], "-l", lesson["language"],
            "--ai", a.ai]
    if lesson.get("deck"):
        argv += ["--deck", str(folder / lesson["deck"])]
    sp_json = folder / "data" / "speakers.json"
    if not sp_json.exists():
        argv.append("--no-speakers")  # built without speakers: don't start telling them apart now
    else:  # keep the lesson's speaker mode (older lessons have none: lecture)
        sp = json.loads(sp_json.read_text())
        sp = sp if isinstance(sp, dict) else {}
        argv += ["--speakers", sp.get("mode", "lecture")]
        if sp.get("n"):
            argv += ["--num-speakers", str(sp["n"])]
    if a.ai_model:
        argv += ["--ai-model", a.ai_model]
    if a.yes:
        argv.append("-y")
    if a.redo:
        argv += ["--redo", "ai"]
    if a.open:
        argv.append("--open")
    return build_parser().parse_args(argv)


def enrich_main(argv):
    p = argparse.ArgumentParser(prog=f"{APP_NAME} enrich",
                                description="Add the AI extras (chapter names, part titles, summary, glossary) to lessons "
                                            "you already built. Only the AI step runs; your notes/ are kept.")
    p.add_argument("folders", nargs="+", type=Path, help="lesson folders")
    p.add_argument("--ai", nargs="?", const="default", default="default", metavar="PROVIDER",
                   help="local, claude-code (subscription) or claude (API key); default: local first")
    p.add_argument("--ai-model", metavar="MODEL", help="model for the AI step (default: provider's best)")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask before paid AI calls")
    p.add_argument("--redo", action="store_true", help="ask the AI again even if data/ai.json exists")
    p.add_argument("--open", action="store_true", help="open the page with notes, Ask and settings when done")
    a = p.parse_args(argv)

    failed = 0
    for folder in a.folders:
        try:
            run(enrich_args(folder, a))
        except AfterclassError as e:
            if len(a.folders) == 1:
                raise
            ui.warn(f"{folder}: {e}")
            failed += 1
    return 1 if failed else 0


def refresh_course(folder):
    """A course page already in the lessons' folder shows the new or changed lesson (best effort)."""
    from .course import PAGE_MARK, Course, is_course

    page = folder / "index.html"
    try:
        if page.exists() and PAGE_MARK in page.read_text(encoding="utf-8")[:2000] and is_course(folder):
            Course(folder).write_page()
    except (OSError, UnicodeDecodeError, AfterclassError) as e:
        ui.warn(f"couldn't update the course page: {e}")


def study_main(argv):
    p = argparse.ArgumentParser(prog=f"{APP_NAME} study",
                                description="Write study cards (exam-style questions with answers) or, with --quiz, multiple-"
                                            "choice questions for lessons, each linked to its moment in the lecture, "
                                            "cached in data/study.json and data/quiz.json. A folder of lessons (the "
                                            "course) does every lesson that has none yet.")
    p.add_argument("folders", nargs="+", type=Path, help="lesson folders, or a folder of lessons")
    p.add_argument("--ai", nargs="?", const="default", default="default", metavar="PROVIDER",
                   help="local, claude-code (subscription) or claude (API key); default: from the settings, local first")
    p.add_argument("--ai-model", metavar="MODEL", help="model (default: provider's best)")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask before paid AI calls")
    p.add_argument("--redo", action="store_true", help="write new ones even if a lesson has some")
    p.add_argument("--quiz", action="store_true", help="multiple-choice questions (4 options; see --format)")
    p.add_argument("--cards", action="store_true", help="flash cards (the default; with --quiz: both)")
    p.add_argument("--format", choices=("single", "multi", "kprim"), metavar="FORMAT",
                   help="--quiz: multi (mixed: one or more of 4 correct), single (exactly one correct), kprim "
                        "(true/false for each of 4 statements); default from the settings: multi")
    a = p.parse_args(argv)
    from .ai import registry
    from .course import Course, is_course, lessons_in
    from .steps import render, study

    cfg = config.load()
    own = a.ai in (None, "default") and cfg["study_provider"]  # the study setting, unless --ai says otherwise
    provider = registry.pick(cfg["study_provider"] if own else a.ai if a.ai != "default" else cfg["ai_provider"])
    ok, why = provider.available()
    if not ok:
        raise AfterclassError(why)
    def model_for(kind):  # --ai-model, else the setting for flash cards or for questions
        m = a.ai_model or ((cfg["quiz_model"] if kind == "quiz" else cfg["study_model"]) if own else cfg["ai_model"])
        m = m or provider.default_model
        return provider.pick_model(m) if provider.name == "local" else m

    kinds = [k for k, on in (("cards", a.cards or not a.quiz), ("quiz", a.quiz)) if on]
    label = {"cards": "study cards", "quiz": "multiple-choice questions"}
    jobs, courses = [], []  # (lesson folder, kind)
    for f in (x.expanduser().resolve() for x in a.folders):
        if is_course(f):
            courses.append(f)
            jobs += [(x, k) for x in lessons_in(f) for k in kinds if a.redo or study.load(x, k) is None]
        elif (f / "data" / "lesson.json").exists():
            jobs += [(f, k) for k in kinds]
        else:
            raise AfterclassError(f"{f} is not a lesson folder or a folder of lessons")
    if not jobs:
        ui.info(f"every lesson has {' and '.join(label[k] for k in kinds)} already (--redo writes new ones)")
        return 0
    where = "offline, on this Mac" if not registry.is_online(provider) else "online: only text is sent"
    ui.title(f"{' and '.join(label[k] for k in kinds)} for {len({f for f, _ in jobs})} lesson(s): "
             f"{provider.label} ({', '.join(f'{label[k]}: {model_for(k)}' for k in kinds)}), {where}")
    import json

    failed = 0
    for f, kind in jobs:
        ui.info(f"{f.name}: {label[kind]}")
        lesson = json.loads((f / "data" / "lesson.json").read_text(encoding="utf-8"))
        fmt = a.format or cfg["quiz_format"]
        model = model_for(kind)
        est = study.estimate(provider, lesson, model, kind, fmt)
        if est and est.cost_usd is not None and not a.yes:
            ui.kv("estimate", f"{est.input_tokens:,} input tokens → about ${est.cost_usd:.2f} (API, pay per use)")
            if not sys.stdin.isatty() or input(f"{ui.INDENT}Continue? [y/N] ").strip().lower() not in ("y", "yes"):
                ui.info("skipped")
                continue
        try:
            items, meta = study.run(f, provider, model, kind, fmt)
            ui.ok(f"{len(items)} {label[kind]} ({meta['input_tokens']:,} in / {meta['output_tokens']:,} out)")
            try:
                render.refresh(f)  # the page embeds them (works from Finder too)
            except (OSError, ValueError) as e:
                ui.warn(f"{f.name}: page not refreshed: {e}")
        except AfterclassError as e:
            ui.warn(f"{f.name}: {e}")
            failed += 1
    lessons = [f for f, _ in jobs]
    for c in {*courses, *(f.parent for f in lessons)}:
        if is_course(c):
            if c in courses:
                Course(c).write_page()
            else:
                refresh_course(c)
    return 1 if failed else 0


def config_main(argv):
    p = argparse.ArgumentParser(prog=f"{APP_NAME} config", description="Non-secret defaults.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", help="print the current defaults")
    sub.add_parser("path", help="print the config file path")
    s = sub.add_parser("set", help="change a default")
    s.add_argument("key", choices=list(config.DEFAULTS))
    s.add_argument("value")
    a = p.parse_args(argv)
    if a.cmd == "path":
        print(config.config_path())
    elif a.cmd == "set":
        config.set_value(a.key, a.value)
        ui.ok(f"{a.key} = {a.value}  ({config.config_path()})")
    else:
        for k, v in config.load().items():
            print(f"{k} = {v!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
