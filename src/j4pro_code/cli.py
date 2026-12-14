"""`j4pro` command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import warnings
from pathlib import Path

from j4pro_code import __version__


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="j4pro",
        description="j4pro code — a terminal coding agent for any LLM.",
    )
    parser.add_argument("prompt", nargs="*", help="Optional first message")
    parser.add_argument("-m", "--model", help="provider:model, e.g. openai:gpt-5.5")
    parser.add_argument("-p", "--print", dest="print_mode", action="store_true",
                        help="Non-interactive: run the prompt, print the answer, exit")
    parser.add_argument("--plan", action="store_true", help="Start in plan mode")
    parser.add_argument("--yolo", action="store_true", help="Never ask before running tools")
    parser.add_argument("-c", "--continue", dest="cont", action="store_true",
                        help="Continue the most recent session in this directory")
    parser.add_argument("-r", "--resume", metavar="ID", help="Resume a session by id")
    parser.add_argument("-C", "--cwd", type=Path, help="Working directory")
    parser.add_argument("--classic", action="store_true", help="Use the classic scrolling REPL instead of the full-screen UI")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    parser.add_argument("--version", action="version", version=f"j4pro code {__version__}")
    return parser.parse_args(argv)


def _stdin_has_data() -> bool:
    """True only when stdin is a pipe or file (e.g. `cat x | j4pro -p ...`)."""
    import stat

    try:
        mode = os.fstat(sys.stdin.fileno()).st_mode
    except (OSError, ValueError):
        return False
    return stat.S_ISFIFO(mode) or stat.S_ISREG(mode)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.cwd:
        os.chdir(args.cwd)

    # Quiet library noise in the terminal UI.
    if not args.verbose:
        warnings.filterwarnings("ignore")
        logging.disable(logging.WARNING)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

    try:
        from dotenv import load_dotenv

        from j4pro_code.config import HOME_DIR

        load_dotenv(HOME_DIR / ".env")
        load_dotenv(Path.cwd() / ".env", override=False)
    except ImportError:  # pragma: no cover
        pass

    from j4pro_code.config import ConfigError, ensure_home, load_settings
    from j4pro_code.session import SessionState, list_sessions

    ensure_home()
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"j4pro: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    from j4pro_code.catalog import recent_models

    model = args.model or os.environ.get("J4PRO_MODEL")
    if not model:
        recent = recent_models(1)  # the model you used last wins over the settings default
        model = recent[0] if recent else settings.model
    state = SessionState(model=model, cwd=settings.cwd)
    state.mode = "plan" if args.plan else "build"
    state.yolo = args.yolo
    prompt = " ".join(args.prompt).strip() or None
    if args.print_mode and _stdin_has_data():
        piped = sys.stdin.read()
        prompt = f"{prompt}\n\n{piped}" if prompt else piped

    resume_id = args.resume
    if args.cont and not resume_id:
        recent = list_sessions(settings.cwd, limit=1)
        resume_id = recent[0]["id"] if recent else None

    if args.print_mode:
        if not prompt:
            print("j4pro: -p needs a prompt", file=sys.stderr)
            raise SystemExit(2)
        from j4pro_code.headless import run_headless
        from j4pro_code.models import ModelError, missing_api_key

        if resume_id:
            state.thread_id = resume_id
        if key := missing_api_key(state.model, settings):
            print(f"j4pro: {key} is not set (needed for {state.model}).", file=sys.stderr)
            raise SystemExit(1)
        try:
            code = asyncio.run(run_headless(settings, state, prompt, verbose=args.verbose))
        except ModelError as exc:
            print(f"j4pro: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        except KeyboardInterrupt:
            raise SystemExit(130) from None
        except Exception as exc:  # noqa: BLE001
            if args.verbose:
                raise
            print(f"j4pro: error: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        raise SystemExit(code)

    if not args.classic and sys.stdout.isatty() and os.environ.get("J4PRO_UI") != "classic":
        from j4pro_code.engine import Engine
        from j4pro_code.tui.app import run_tui

        engine = Engine(settings, state)
        if resume_id:
            state.thread_id = resume_id
        try:
            asyncio.run(run_tui(engine, prompt, resume=bool(resume_id)))
        except KeyboardInterrupt:
            pass
        print(f"Resume this session with: j4pro --resume {state.thread_id}")
        return

    from j4pro_code.ui.app import App

    app = App(settings, state)

    async def start() -> None:
        if resume_id:
            app.state.thread_id = resume_id
            app.first_message_recorded = True
        await app.run(prompt, resume=bool(resume_id))

    try:
        asyncio.run(start())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
